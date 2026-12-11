"""Export proceeds countdown per shipping bill (#865, RLS-01). Read-only: no audit, events or
outbox. A row is one live export customs declaration of the workspace's own country; its
invoices are the live export commercial invoices of the declaration's shipment.

The list reads the candidate bills and their records in a fixed number of statements, builds the
rows in Python (`export_proceeds_rules`), filters, totals, sorts and pages them with an offset
cursor. The detail returns one row, open or closed, with the records behind each step."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.constants import TradeDirection
from app.core.copy.export_proceeds import EXPORT_PROCEEDS
from app.core.copy.logistics_desk import DESK_LOGISTICS_MONTHS
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.export_proceeds_constants import EXPORT_PROCEEDS_SCAN, ProceedsBand
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.core.payment_constants import RealisationStatus
from app.core.tenancy import TenantContext
from app.models.tenant import Tenant
from app.packs.base import CountryPack, RealisationRequestKind, RealisationScheme
from app.packs.registry import get_pack
from app.repositories.export_proceeds import (
    AllocationFact,
    BankConfirmationFact,
    DeclarationFact,
    ExportProceedsRepository,
    InvoiceFact,
    RecordFact,
    RequestFact,
    SiblingFact,
)
from app.repositories.identity import TenantRepository
from app.schemas.export_proceeds import (
    BandOutstanding,
    BandTotal,
    CautionRuleRead,
    ChainStep,
    ExportProceedsDetail,
    ExportProceedsPage,
    ExportProceedsRow,
    OpenRequestRef,
    ProceedsAmount,
    ProceedsInvoice,
    ProceedsRealisation,
    ProceedsRemittanceAllocation,
    RequestDraft,
)
from app.schemas.realisation_request import RealisationRequestStatus
from app.services import export_proceeds_rules as rules
from app.services.payments_support import pack_for, tenant_today

_ZERO = Decimal(0)
_BAND_ORDER = list(ProceedsBand)
_REASON_KEYS = {
    RealisationRequestKind.EXTENSION: "reason_extension",
    RealisationRequestKind.WRITE_OFF: "reason_write_off",
}
_MAX_REASON = 2000


@dataclass(frozen=True, slots=True)
class _Loaded:
    siblings: builtins.list[SiblingFact]
    invoices: builtins.list[InvoiceFact]
    records: builtins.list[RecordFact]
    allocations: builtins.list[AllocationFact]
    requests: builtins.list[RequestFact]
    # --- #884 bank confirmation
    bank: dict[uuid.UUID, BankConfirmationFact] = field(default_factory=dict)
    # --- end #884


@dataclass(frozen=True, slots=True)
class _Built:
    row: ExportProceedsRow
    # (invoice id, currency, outstanding) of the row's invoices: totals count each invoice once,
    # so a shared shipment's money is counted once whichever of its bills a filter keeps.
    money: tuple[tuple[uuid.UUID, str, Decimal], ...]
    sort_date: date | None


class ExportProceedsService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: ExportProceedsRepository,
        tenants: TenantRepository,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._tenants = tenants

    async def _context(self) -> tuple[Tenant | None, CountryPack, RealisationScheme | None]:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        pack = pack_for(tenant)
        return tenant, pack, pack.realisation_for(TradeDirection.EXPORT)

    # ------------------------------------------------------------------------- reads

    async def list(
        self,
        *,
        bands: Sequence[ProceedsBand] | None = None,
        customer_id: uuid.UUID | None = None,
        bank_code: str | None = None,
        shipment_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        differs: bool | None = None,
    ) -> ExportProceedsPage:
        size = clamp_limit(limit)
        start = _offset(cursor)
        tenant, pack, scheme = await self._context()
        today = tenant_today(tenant)
        if scheme is None or tenant is None:
            return ExportProceedsPage(
                items=[],
                next_cursor=None,
                as_of=today,
                tracked=False,
                truncated=False,
                totals=[],
                caution_rule=None,
                step_labels={},
            )
        country = tenant.country.strip().upper()
        found = await self._repo.candidates(
            country=country,
            bank_field=scheme.declaration_bank_field,
            bank_code=bank_code,
            shipment_id=shipment_id,
            limit=EXPORT_PROCEEDS_SCAN + 1,
        )
        truncated = len(found) > EXPORT_PROCEEDS_SCAN
        declarations = found[:EXPORT_PROCEEDS_SCAN]
        loaded = await self._load(declarations, country)
        built = [self._build(d, loaded, pack, scheme, today) for d in declarations]
        # #884: a bill our records close but the bank still shows open stays listed.
        rows = [b for b in built if b.row.open or b.row.differs_from_records]
        if customer_id is not None:
            rows = [b for b in rows if b.row.customer_id == customer_id]
        # --- #884 bank confirmation
        if differs is not None:
            rows = [b for b in rows if b.row.differs_from_records is differs]
        # --- end #884
        totals = _totals(rows)
        if bands:
            wanted = set(bands)
            rows = [b for b in rows if b.row.band in wanted]
        rows.sort(key=_order)
        page = rows[start : start + size]
        more = start + size < len(rows)
        return ExportProceedsPage(
            items=[b.row for b in page],
            next_cursor=encode_cursor((start + size,)) if more else None,
            as_of=today,
            tracked=True,
            truncated=truncated,
            totals=totals,
            caution_rule=_caution(scheme),
            step_labels=_step_labels(scheme),
        )

    async def get(self, declaration_id: uuid.UUID) -> ExportProceedsDetail:
        tenant, pack, scheme = await self._context()
        if scheme is None or tenant is None:
            raise _not_found()
        country = tenant.country.strip().upper()
        declaration = await self._repo.declaration(
            declaration_id, country=country, bank_field=scheme.declaration_bank_field
        )
        if declaration is None:
            raise _not_found()
        today = tenant_today(tenant)
        loaded = await self._load([declaration], country)
        built = self._build(declaration, loaded, pack, scheme, today)
        invoices = _invoices_of(declaration, loaded)
        invoice_ids = {i.id for i in invoices}
        records = [r for r in loaded.records if r.invoice_id in invoice_ids]
        _due, per_invoice = rules.row_due_date(
            scheme, invoices, records, loaded.requests, closed=not built.row.open
        )
        return ExportProceedsDetail(
            **built.row.model_dump(),
            invoices=[
                ProceedsInvoice(
                    id=i.id,
                    ref=i.ref,
                    issue_date=i.issue_date,
                    currency=i.currency,
                    total_amount=i.total_amount,
                    outstanding_amount=i.outstanding_amount,
                    status=i.status,
                    due_date=d.on if (d := per_invoice.get(i.id)) is not None else None,
                    due_date_basis=d.basis if d is not None else None,
                )
                for i in invoices
            ],
            realisations=[
                ProceedsRealisation(
                    id=r.id,
                    invoice_id=r.invoice_id,
                    payment_id=r.payment_id,
                    currency=r.currency,
                    amount=r.amount,
                    realised_on=r.realised_on,
                    current_stage=r.current_stage,
                    status=r.status,
                    deadline=r.deadline,
                    certificate_id=r.certificate_id,
                )
                for r in records
            ],
            remittance_allocations=[
                ProceedsRemittanceAllocation(
                    remittance_id=a.remittance_id,
                    reference=a.reference,
                    invoice_id=a.invoice_id,
                    currency=a.currency,
                    amount=a.amount,
                    remittance_date=a.remittance_date,
                )
                for a in _allocations_of(declaration, invoice_ids, loaded)
            ],
            requests=[_request_ref(r) for r in _requests_of(invoice_ids, loaded)],
        )

    # --- #885 caution alert
    async def all_open_rows(self) -> builtins.list[ExportProceedsRow]:
        """Every open row (the first half of `list`: candidates up to `EXPORT_PROCEEDS_SCAN`,
        built, open ones kept), unsorted and not paged; empty when the pack tracks none."""
        tenant, pack, scheme = await self._context()
        if scheme is None or tenant is None:
            return []
        today = tenant_today(tenant)
        country = tenant.country.strip().upper()
        declarations = await self._repo.candidates(
            country=country,
            bank_field=scheme.declaration_bank_field,
            bank_code=None,
            shipment_id=None,
            limit=EXPORT_PROCEEDS_SCAN,
        )
        loaded = await self._load(declarations, country)
        built = [self._build(d, loaded, pack, scheme, today) for d in declarations]
        return [b.row for b in built if b.row.open]

    # --- end #885

    # ------------------------------------------------------------------------ building

    async def _load(self, declarations: Sequence[DeclarationFact], country: str) -> _Loaded:
        shipment_ids = sorted({d.shipment_id for d in declarations})
        siblings = await self._repo.siblings(shipment_ids, country=country)
        invoices = await self._repo.invoices(shipment_ids)
        invoice_ids = [i.id for i in invoices]
        return _Loaded(
            siblings=siblings,
            invoices=invoices,
            records=await self._repo.records(invoice_ids),
            allocations=await self._repo.allocations(invoice_ids, [d.id for d in declarations]),
            requests=await self._repo.requests(invoice_ids),
            # --- #884 bank confirmation
            bank=await self._repo.bank_confirmations([d.id for d in declarations]),
            # --- end #884
        )

    def _build(
        self,
        declaration: DeclarationFact,
        loaded: _Loaded,
        pack: CountryPack,
        scheme: RealisationScheme,
        today: date,
    ) -> _Built:
        invoices = _invoices_of(declaration, loaded)
        invoice_ids = {i.id for i in invoices}
        records = [r for r in loaded.records if r.invoice_id in invoice_ids]
        requests = _requests_of(invoice_ids, loaded)
        allocations = _allocations_of(declaration, invoice_ids, loaded)
        has_remittance = pack.remittance is not None
        irm_rule = rules.irm_rule_applies(scheme, has_remittance)
        proved_invoices = {a.invoice_id for a in allocations if a.invoice_id is not None}
        bill_proved = any(a.customs_declaration_id == declaration.id for a in allocations)
        reach = {
            r.id: rules.record_reach(
                r,
                _scheme_of(r.pack_code),
                irm_mapped=irm_rule and (bill_proved or r.invoice_id in proved_invoices),
            )
            for r in records
        }
        closed = rules.is_closed(invoices, records)
        steps = rules.steps_for(scheme, invoices, records, reach)
        due, per_invoice = rules.row_due_date(scheme, invoices, records, requests, closed=closed)
        days_left = (due.on - today).days if due is not None else None
        band = rules.row_band(days_left, scheme.caution, invoices, closed=closed)
        live = rules.live_requests(requests, sorted(invoice_ids))
        action, next_stage = rules.next_action(
            scheme,
            steps,
            closed=closed,
            band=band,
            extension_live=any(r.kind == RealisationRequestKind.EXTENSION.value for r in live),
            has_remittance_scheme=has_remittance,
        )
        drafts = rules.drafts_for(
            scheme,
            shipping_bill_number=declaration.number,
            shipping_bill_date=declaration.declaration_date,
            invoices=invoices,
            records=records,
            requests=requests,
            due_dates=per_invoice,
            band=band,
            closed=closed,
            today=today,
            reason=_reason,
        )
        siblings = sorted(
            (s for s in loaded.siblings if s.shipment_id == declaration.shipment_id),
            key=lambda s: (s.declaration_date or date.max, s.id),
        )
        shared = len(siblings) > 1
        labels = _step_labels(scheme)
        customer = invoices[0] if invoices else None
        bank = loaded.bank.get(declaration.id)  # #884 bank confirmation
        row = ExportProceedsRow(
            declaration_id=declaration.id,
            shipping_bill_number=declaration.number,
            shipping_bill_date=declaration.declaration_date,
            port_code=declaration.port_code,
            shipment_id=declaration.shipment_id,
            customer_id=customer.customer_id if customer else None,
            customer_name=customer.customer_name if customer else None,
            bank_code=declaration.bank_code,
            shared_shipment=shared,
            open=not closed,
            amounts=_amounts(invoices, records),
            due_date=due.on if due is not None else None,
            due_date_basis=due.basis if due is not None else None,
            days_left=days_left,
            band=band,
            steps=[ChainStep(step=s.step, label=labels[s.step], status=s.status) for s in steps],
            missing_step=rules.missing_step(steps, closed=closed),
            next_action=action,
            next_stage=next_stage,
            open_requests=[_request_ref(r) for r in live],
            request_drafts=[
                RequestDraft(kind=d.kind, currency=d.currency, body=d.body) for d in drafts
            ],
            # --- #884 bank confirmation
            bank_confirmation=_bank_read(bank) if bank is not None else None,
            differs_from_records=bank is not None
            and (bank.bank_status == BankProceedsStatus.OPEN.value) != (not closed),
            # --- end #884
        )
        return _Built(
            row,
            money=tuple((i.id, i.currency, i.outstanding_amount) for i in invoices),
            sort_date=declaration.declaration_date,
        )


# ----------------------------------------------------------------------------- helpers


def _scheme_of(pack_code: str) -> RealisationScheme | None:
    return get_pack(pack_code).realisation


def _invoices_of(declaration: DeclarationFact, loaded: _Loaded) -> builtins.list[InvoiceFact]:
    """The shipment's invoices, oldest issue date first (the repository's order)."""
    return [i for i in loaded.invoices if i.shipment_id == declaration.shipment_id]


def _requests_of(invoice_ids: set[uuid.UUID], loaded: _Loaded) -> builtins.list[RequestFact]:
    return [r for r in loaded.requests if invoice_ids.intersection(r.invoice_ids)]


def _allocations_of(
    declaration: DeclarationFact, invoice_ids: set[uuid.UUID], loaded: _Loaded
) -> builtins.list[AllocationFact]:
    return [
        a
        for a in loaded.allocations
        if a.customs_declaration_id == declaration.id
        or (a.invoice_id is not None and a.invoice_id in invoice_ids)
    ]


def _amounts(
    invoices: Sequence[InvoiceFact], records: Sequence[RecordFact]
) -> builtins.list[ProceedsAmount]:
    invoiced: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    outstanding: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    received: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    awaiting: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    for i in invoices:
        invoiced[i.currency] += i.total_amount
        outstanding[i.currency] += i.outstanding_amount
    for r in records:
        received[r.currency] += r.amount
        if r.status == RealisationStatus.OPEN.value:
            awaiting[r.currency] += r.amount
    currencies = sorted(set(invoiced) | set(received))
    return [
        ProceedsAmount(
            currency=c,
            invoiced=invoiced[c],
            received=received[c],
            outstanding=outstanding[c],
            awaiting_proof=awaiting[c],
        )
        for c in currencies
    ]


def _totals(rows: Sequence[_Built]) -> builtins.list[BandTotal]:
    counts: dict[ProceedsBand, int] = defaultdict(int)
    money: dict[ProceedsBand, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: _ZERO))
    seen: set[uuid.UUID] = set()
    for b in sorted(rows, key=_order):
        counts[b.row.band] += 1
        for invoice_id, currency, outstanding in b.money:
            if invoice_id in seen:
                continue
            seen.add(invoice_id)
            money[b.row.band][currency] += outstanding
    return [
        BandTotal(
            band=band,
            count=counts[band],
            outstanding=[
                BandOutstanding(currency=c, amount=v) for c, v in sorted(money[band].items())
            ],
        )
        for band in _BAND_ORDER
        if counts.get(band)
    ]


def _order(b: _Built) -> tuple[bool, int, bool, date, str, str]:
    """`days_left` ascending, nulls last; then the bill's date, number and id."""
    row = b.row
    return (
        row.days_left is None,
        row.days_left or 0,
        row.shipping_bill_date is None,
        row.shipping_bill_date or date.min,
        row.shipping_bill_number,
        str(row.declaration_id),
    )


def _offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    (value,) = decode_cursor(cursor, arity=1)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise BadRequestError("This page link is no longer valid. Reload the list.")
    return value


def _caution(scheme: RealisationScheme) -> CautionRuleRead | None:
    rule = scheme.caution
    if rule is None:
        return None
    return CautionRuleRead(
        label=rule.label,
        after_days_overdue=rule.after_days_overdue,
        sources=list(rule.sources),
        accessed_on=rule.accessed_on,
        verified=rule.verified,
        verify=rule.verify,
    )


def _step_labels(scheme: RealisationScheme) -> dict[str, str]:
    labels = {
        rules.SHIPPING_BILL_STEP: EXPORT_PROCEEDS["step_shipping_bill"],
        rules.INVOICE_STEP: EXPORT_PROCEEDS["step_invoice"],
    }
    labels.update({s.code: s.name for s in scheme.stages})
    return labels


def _request_ref(r: RequestFact) -> OpenRequestRef:
    return OpenRequestRef(
        id=r.id,
        ref=r.ref,
        kind=RealisationRequestKind(r.kind),
        status=RealisationRequestStatus(r.status),
        extended_deadline=r.extended_deadline,
    )


def _day(d: date | None) -> str:
    """ "12 Jun 2025", with the copy's month names (never the server's locale)."""
    if d is None:
        return EXPORT_PROCEEDS["no_date"]
    return f"{d.day} {DESK_LOGISTICS_MONTHS[d.month - 1]} {d.year}"


def _reason(
    kind: RealisationRequestKind,
    number: str,
    on: date | None,
    invoice_refs: builtins.list[str],
    due: date | None,
) -> str:
    text = EXPORT_PROCEEDS[_REASON_KEYS[kind]].format(
        number=number,
        date=_day(on),
        invoice_label=EXPORT_PROCEEDS["invoice_one" if len(invoice_refs) == 1 else "invoice_many"],
        invoices=", ".join(invoice_refs),
        due=_day(due),
    )
    return text[:_MAX_REASON]


def _not_found() -> NotFoundError:
    return NotFoundError(
        EXPORT_PROCEEDS["shipping_bill_not_found"], details={"code": "shipping_bill_not_found"}
    )


# --- #884 bank confirmation
from app.core.export_proceeds_constants import BankProceedsStatus  # noqa: E402
from app.schemas.export_proceeds import ProceedsBankConfirmationRead  # noqa: E402


def _bank_read(fact: BankConfirmationFact) -> ProceedsBankConfirmationRead:
    return ProceedsBankConfirmationRead(
        declaration_id=fact.declaration_id,
        bank_status=BankProceedsStatus(fact.bank_status),
        confirmed_on=fact.confirmed_on,
        note=fact.note,
        version=fact.version,
        updated_at=fact.updated_at,
        updated_by=fact.updated_by,
    )


# --- end #884
