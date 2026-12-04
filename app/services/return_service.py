"""Returns and re-imports (RET-01, RET-02; BM-158; ADR 0413).

A buyer rejects goods: a person opens a return against the original export shipment (and invoice),
names the shipment lines and quantities that come back and why, and what was agreed:

- `credit_note`: agreeing books ONE credit note through the existing invoice-note flow
  (`InvoiceLifecycleService.create_note`, ADR 0102: its numbering, balance checks, audit and
  events) for the returned lines' value, and links it. Needs `finance:write`.
- `replacement` / `repair`: nothing is created; the read says what to do next.
- `discount_kept` / `write_off`: recorded only.

When the goods physically come back, `create_reimport_shipment` creates an *import* shipment
through `ShipmentCoordinator.create` (ADR 0002) with the goods and a `reimport_of` block (original
shipment, export declaration number and date, invoice number) so the import declaration can claim
relief. The importing country's pack decides the relief (`CountryPack.reimport_relief`); the core
never invents one (hard rule 9): `_global` states none.

Quantities: a line is counted in the shipment line's quantity unit or its package type (2 DR of
10 drums). What comes back is bounded by what was shipped minus earlier returns that aren't
cancelled, compared as exact fractions of the line. Writes that check the bound take the original
shipment's row lock first, so two of them on one shipment run one after the other. When a shipment
line's units change after a return named it, nothing guesses the conversion: the write that needs
it answers 409 `line_unit_changed`. Agreeing freezes each line's value (what a credit note books).

Order of answers in a write (lessons from review): 404, then permission (403), then status (409),
then `If-Match` (412). Every write records an audit entry and a domain event.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Any, Protocol

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.order_constants import (
    RETURN_REIMPORT_STATUSES,
    RETURN_SERIES,
    RETURN_SUBJECT,
    RETURN_TRANSITIONS,
    ReturnReason,
    ReturnResolution,
    ReturnStatus,
)
from app.core.payment_constants import InvoiceNoteKind
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.shipment import Shipment, ShipmentLine
from app.models.trade_return import TradeReturn, TradeReturnLine
from app.packs.base import CountryPack, ReimportFacts, ReimportRelief
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.trade_return import ReturnedQuantity, TradeReturnRepository
from app.schemas.pagination import Page
from app.schemas.payments import InvoiceNoteCreate, InvoiceNoteRead
from app.schemas.shipment import ShipmentCreate, ShipmentLineCreate, ShipmentRead
from app.schemas.trade_return import (
    ReimportShipmentRead,
    ReturnCreate,
    ReturnLineIn,
    ReturnLineRead,
    ReturnRead,
    ReturnTotals,
    ReturnTransition,
    ReturnUpdate,
)
from app.services.numbering_service import NumberingService
from app.services.payments.money import round_money
from app.services.shipments.coordinator import ApplyResult
from app.services.shipments.proposals import LineAdded, ShipmentProposal

SUBJECT = RETURN_SUBJECT
IMPORT_SERIES = "import_shipment"
UNKNOWN_COUNTRY = "ZZ"
_QTY = Decimal("0.0001")
_AUDITED = ("invoice_id", "resolution", "physical_return", "lines", "status", "status_reason")


# ================================================================ collaborators


class CreditNotes(Protocol):
    """The invoice-note flow (`InvoiceLifecycleService`, ADR 0102)."""

    async def create_note(
        self, invoice_id: uuid.UUID, data: InvoiceNoteCreate
    ) -> InvoiceNoteRead: ...


class ShipmentWriter(Protocol):
    """The one writer of shipments (`ShipmentCoordinator`, ADR 0002)."""

    async def create(self, data: ShipmentCreate, *, ref: str | None = None) -> ShipmentRead: ...

    async def apply(
        self,
        shipment_id: uuid.UUID,
        proposal: ShipmentProposal,
        *,
        expected_version: int | None = None,
    ) -> ApplyResult: ...


@dataclass(frozen=True)
class ReturnRepositories:
    returns: TradeReturnRepository
    audit: AuditRepository
    events: EventRepository


class ReimportShipmentCreate(ShipmentCreate):
    """The create of a re-import shipment: the return's entity (its numbering and visibility,
    ADR 0130) and the `reimport_of` block, written by the coordinator with the row. Never a
    request body: `POST /shipments` keeps `ShipmentCreate`."""

    entity_id: uuid.UUID
    reimport_of: dict[str, Any]


# ================================================================ pure rules


def measure_of(line: ShipmentLine, unit: str) -> Decimal | None:
    """How much of `unit` the shipment line holds: its quantity in its quantity unit, or its
    package count in its package type. None when the line isn't counted in that unit."""
    if unit == line.quantity_unit:
        return line.quantity
    if unit == line.package_type and line.packages_count:
        return Decimal(line.packages_count)
    return None


def share_of(line: ShipmentLine, quantity: Decimal, unit: str) -> Fraction | None:
    """The exact fraction of the line `quantity` `unit` is (None: not counted in that unit)."""
    measure = measure_of(line, unit)
    if not measure:
        return None
    return Fraction(quantity) / Fraction(measure)


def units_of(line: ShipmentLine) -> str:
    """The units a line can be counted in, for messages ("KGM or DR")."""
    units = (line.quantity_unit, line.package_type if line.packages_count else None)
    return " or ".join(u for u in units if u)


def unit_changed(line: ShipmentLine, unit: str, return_ref: str) -> ConflictError:
    """A return counts the line in a unit the line no longer has (its unit or package type was
    edited afterwards): no conversion is guessed (409)."""
    return _conflict(
        "line_unit_changed",
        line_no=line.line_no,
        units=units_of(line),
        unit=unit,
        return_ref=return_ref,
    )


def checked_share(line: ShipmentLine, quantity: Decimal, unit: str, return_ref: str) -> Fraction:
    """`share_of` for a return already saved: its unit must still be one of the line's."""
    share = share_of(line, quantity, unit)
    if share is None:
        raise unit_changed(line, unit, return_ref)
    return share


def returned_share(line: ShipmentLine, earlier: Iterable[ReturnedQuantity]) -> Fraction:
    """What earlier returns took off the line, as a fraction of it. An earlier return in a unit
    the line no longer has can't be converted: 409 `line_unit_changed`, never left out (leaving
    it out would let more come back than was shipped)."""
    total = Fraction(0)
    for r in earlier:
        if r.shipment_line_id != line.id:
            continue
        total += checked_share(line, r.quantity, r.unit, r.return_ref)
    return total


def available_in(line: ShipmentLine, unit: str, used: Fraction) -> Decimal:
    """What can still come back, in `unit`, rounded down to 4 decimals."""
    measure = measure_of(line, unit) or Decimal(0)
    left = max(Fraction(measure) * (1 - used), Fraction(0))
    return (Decimal(left.numerator) / Decimal(left.denominator)).quantize(_QTY, ROUND_DOWN)


def line_value(line: ShipmentLine, quantity: Decimal, unit: str) -> Decimal | None:
    """The returned share of the line's value, rounded once to the currency's minor unit."""
    measure = measure_of(line, unit)
    if line.value_amount is None or line.value_currency is None or not measure:
        return None
    return round_money(line.value_amount * quantity / measure, line.value_currency)


def totals_of(values: Sequence[tuple[Decimal | None, str | None]]) -> ReturnTotals:
    """The sum of the valued lines (a shipment's lines share one currency)."""
    valued = [(v, c) for v, c in values if v is not None and c is not None]
    if not valued:
        return ReturnTotals(value=None, currency=None)
    return ReturnTotals(value=sum((v for v, _ in valued), Decimal(0)), currency=valued[0][1])


def transition_allowed(status: str, to: str) -> bool:
    return ReturnStatus(to) in RETURN_TRANSITIONS[ReturnStatus(status)]


def needed_permission(resolution: str) -> Permission:
    """Agreeing a credit note moves money: `finance:write`; any other agreement `trade:write`."""
    if resolution == ReturnResolution.CREDIT_NOTE:
        return Permission.FINANCE_WRITE
    return Permission.TRADE_WRITE


def next_step(resolution: str, status: str, *, physical_return: bool = False) -> str | None:
    """What a person does next that the system doesn't: no replacement order is created here,
    and goods received back aren't booked into stock yet (ADR 0413 §7)."""
    if status not in (ReturnStatus.AGREED, ReturnStatus.IN_TRANSIT, ReturnStatus.RECEIVED):
        return None
    steps = []
    if resolution == ReturnResolution.REPLACEMENT:
        steps.append(copy.RETURNS["next_replacement"])
    elif resolution == ReturnResolution.REPAIR:
        steps.append(copy.RETURNS["next_repair"])
    if physical_return and status == ReturnStatus.RECEIVED:
        steps.append(copy.RETURNS["stock_not_tracked"])
    return " ".join(steps) or None


def reimport_line(
    line: ShipmentLine, quantity: Decimal, unit: str, *, return_ref: str = ""
) -> ShipmentLineCreate:
    """The re-import shipment's line for `quantity` `unit` of `line`: in the line's quantity unit,
    with the package count when it is whole, and the returned share of the value. 409
    `line_unit_changed` when the line is no longer counted in `unit`."""
    share = checked_share(line, quantity, unit, return_ref)
    qty = (Decimal(share.numerator) * line.quantity / Decimal(share.denominator)).quantize(
        _QTY, ROUND_HALF_UP
    )
    packages: int | None = None
    if line.packages_count:
        count = Fraction(line.packages_count) * share
        if count.denominator == 1:
            packages = int(count)
    value = line_value(line, quantity, unit)
    return ShipmentLineCreate(
        product_id=line.product_id,
        description=line.description,
        hs_code=line.hs_code,
        quantity=max(qty, _QTY),
        quantity_unit=line.quantity_unit,
        packages_count=packages,
        package_type=line.package_type if packages else None,
        value_amount=value if value else None,
        value_currency=line.value_currency if value else None,
        origin_country=line.origin_country,
        marks_and_numbers=line.marks_and_numbers,
    )


def relief_block(relief: ReimportRelief | None) -> dict[str, Any] | None:
    if relief is None:
        return None
    return {
        "code": relief.code,
        "name": relief.name,
        "declaration_type": relief.declaration_type,
        "within_months": relief.within_months,
        "conditions": list(relief.conditions),
        "sources": list(relief.sources),
    }


def _fmt_qty(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _unprocessable(code: str, **params: object) -> UnprocessableError:
    return UnprocessableError(copy.RETURNS[code].format(**params), details={"code": code})


def _not_found(code: str) -> NotFoundError:
    return NotFoundError(copy.RETURNS[code], details={"code": code})


def _conflict(code: str, key: str | None = None, **params: object) -> ConflictError:
    return ConflictError(
        copy.RETURNS[key or code].format(**params),
        details={"code": code, **{k: str(v) for k, v in params.items()}},
    )


def _source(line: TradeReturnLine, sources: dict[uuid.UUID, ShipmentLine]) -> ShipmentLine | None:
    """The shipment line a return line names; None when it was removed (FK SET NULL)."""
    return sources.get(line.shipment_line_id) if line.shipment_line_id else None


def _lines_snapshot(lines: Sequence[TradeReturnLine]) -> list[dict[str, Any]]:
    return [
        {
            "shipment_line_id": str(x.shipment_line_id) if x.shipment_line_id else None,
            "quantity": _fmt_qty(x.quantity),
            "unit": x.unit,
            "reason": x.reason,
        }
        for x in lines
    ]


def _snapshot(ret: TradeReturn, lines: Sequence[TradeReturnLine]) -> dict[str, Any]:
    return {
        "invoice_id": str(ret.invoice_id) if ret.invoice_id else None,
        "resolution": ret.resolution,
        "physical_return": ret.physical_return,
        "lines": _lines_snapshot(lines),
        "status": ret.status,
        "status_reason": ret.status_reason,
    }


# ================================================================ the service


class ReturnService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: ReturnRepositories,
        numbering: NumberingService,
        credit_notes: CreditNotes,
        shipments: ShipmentWriter,
        *,
        permissions: frozenset[Permission],
        packs: Callable[[str], CountryPack] = get_pack,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering
        self._notes = credit_notes
        self._shipments = shipments
        self._permissions = permissions
        self._packs = packs

    # ================================================================ reads

    async def list(
        self,
        *,
        status: ReturnStatus | None,
        buyer_id: uuid.UUID | None,
        shipment_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[ReturnRead]:
        rows, next_cursor = await self._r.returns.search(
            status=status.value if status else None,
            buyer_id=buyer_id,
            shipment_id=shipment_id,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, return_id: uuid.UUID) -> ReturnRead:
        ret = await self._r.returns.get_one(return_id)
        if ret is None:
            raise _not_found("return_not_found")
        return (await self._reads([ret]))[0]

    async def _reads(self, rows: Sequence[TradeReturn]) -> builtins.list[ReturnRead]:
        if not rows:
            return []
        repo = self._r.returns
        lines = await repo.lines_for(r.id for r in rows)
        all_lines = [x for ls in lines.values() for x in ls]
        shipment_lines = await repo.shipment_lines(
            x.shipment_line_id for x in all_lines if x.shipment_line_id
        )
        products = await repo.product_names(x.product_id for x in all_lines)
        buyers = await repo.party_names(r.buyer_id for r in rows)
        shipments = await repo.shipment_refs(
            [r.shipment_id for r in rows] + [r.reimport_shipment_id for r in rows]
        )
        invoices = await repo.invoice_refs(r.invoice_id for r in rows)
        notes = await repo.note_refs(r.invoice_note_id for r in rows)
        out = []
        for r in rows:
            line_reads = []
            for x in lines[r.id]:
                source = shipment_lines.get(x.shipment_line_id) if x.shipment_line_id else None
                # Frozen when agreed; live from the shipment line while open.
                value, currency = x.value_amount, x.value_currency
                if value is None and source is not None:
                    value = line_value(source, x.quantity, x.unit)
                    currency = source.value_currency if value is not None else None
                line_reads.append(
                    ReturnLineRead(
                        id=x.id,
                        shipment_line_id=x.shipment_line_id,
                        invoice_line_id=x.invoice_line_id,
                        line_no=source.line_no if source else None,
                        product_id=x.product_id,
                        product_name=products.get(x.product_id),
                        description=source.description if source else None,
                        quantity=x.quantity,
                        unit=x.unit,
                        reason=ReturnReason(x.reason),
                        reason_label=copy.RETURN_REASON_LABELS[x.reason],
                        note=x.note,
                        value=value,
                        currency=currency,
                    )
                )
            out.append(
                ReturnRead(
                    id=r.id,
                    ref=r.ref,
                    buyer_id=r.buyer_id,
                    buyer_name=buyers.get(r.buyer_id),
                    shipment_id=r.shipment_id,
                    shipment_ref=shipments.get(r.shipment_id),
                    invoice_id=r.invoice_id,
                    invoice_number=invoices.get(r.invoice_id) if r.invoice_id else None,
                    lines=line_reads,
                    resolution=ReturnResolution(r.resolution),
                    resolution_label=copy.RETURN_RESOLUTION_LABELS[r.resolution],
                    physical_return=r.physical_return,
                    status=ReturnStatus(r.status),
                    status_reason=r.status_reason,
                    invoice_note_id=r.invoice_note_id,
                    credit_note_number=notes.get(r.invoice_note_id) if r.invoice_note_id else None,
                    reimport_shipment_id=r.reimport_shipment_id,
                    reimport_shipment_ref=(
                        shipments.get(r.reimport_shipment_id) if r.reimport_shipment_id else None
                    ),
                    totals=totals_of([(x.value, x.currency) for x in line_reads]),
                    next_step=next_step(r.resolution, r.status, physical_return=r.physical_return),
                    entity_id=r.entity_id,
                    created_at=r.created_at,
                    version=r.version,
                )
            )
        return out

    async def _fresh(self, ret: TradeReturn) -> ReturnRead:
        await self._r.returns.flush()
        await self._r.returns.refresh(ret)
        return (await self._reads([ret]))[0]

    # ================================================================ create, edit

    async def create(self, data: ReturnCreate) -> ReturnRead:
        # The shipment's row lock serialises the writes that bound its returns (ADR 0413 §2).
        shipment = await self._r.returns.shipment(data.shipment_id, lock=True)
        if shipment is None:
            raise _not_found("shipment_not_found")
        if shipment.trade_direction != TradeDirection.EXPORT:
            raise _unprocessable("shipment_not_export", ref=shipment.ref)
        if await self._r.returns.party(data.buyer_id) is None:
            raise _not_found("buyer_not_found")
        if data.buyer_id != shipment.customer_id:
            raise _unprocessable("buyer_not_on_shipment", ref=shipment.ref)
        if data.invoice_id is not None:
            await self._check_invoice(data.invoice_id, shipment)
        return_id = new_id()
        lines = await self._checked_lines(return_id, shipment, data.lines, exclude=None)
        ret = await self._r.returns.add(
            TradeReturn(
                id=return_id,
                tenant_id=self._ctx.tenant_id,
                ref=await self._numbering.next(RETURN_SERIES, entity_id=shipment.entity_id),
                buyer_id=data.buyer_id,
                shipment_id=shipment.id,
                invoice_id=data.invoice_id,
                resolution=data.resolution.value,
                physical_return=data.physical_return,
                status=ReturnStatus.OPEN.value,
                entity_id=shipment.entity_id,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.returns.replace_lines(ret.id, lines)
        await self._audit(
            ret,
            AuditAction.CREATE,
            copy.RETURNS["created"].format(ref=ret.ref, shipment=shipment.ref),
            changes_between({}, _snapshot(ret, lines), _AUDITED),
        )
        await self._event(ret, "return.created", shipment_id=str(shipment.id), lines=len(lines))
        return await self._fresh(ret)

    async def update(
        self, return_id: uuid.UUID, data: ReturnUpdate, *, expected_version: int
    ) -> ReturnRead:
        ret = await self._locked(return_id)
        if ret.status != ReturnStatus.OPEN:
            raise _conflict("not_editable", status=ret.status)
        ensure_version(expected_version, ret.version)
        current = (await self._r.returns.lines_for([ret.id]))[ret.id]
        before = _snapshot(ret, current)
        sent = data.model_fields_set
        # The shipment lock `create` takes, after the return's (`create` holds no return lock,
        # so the two can't deadlock): the bound is checked one write at a time per shipment.
        shipment = await self._r.returns.shipment(ret.shipment_id, lock=True)
        if shipment is None:
            raise _not_found("shipment_not_found")
        if "invoice_id" in sent:
            if data.invoice_id is not None:
                await self._check_invoice(data.invoice_id, shipment)
            ret.invoice_id = data.invoice_id
        if "resolution" in sent and data.resolution is not None:
            ret.resolution = data.resolution.value
        if "physical_return" in sent and data.physical_return is not None:
            ret.physical_return = data.physical_return
        lines = current
        if "lines" in sent and data.lines is not None:
            lines = await self._checked_lines(ret.id, shipment, data.lines, exclude=ret.id)
        changes = changes_between(before, _snapshot(ret, lines), _AUDITED)
        if changes:
            if lines is not current:
                await self._r.returns.replace_lines(ret.id, lines)
            ret.version += 1
            ret.updated_by = self._ctx.actor_id
            await self._r.returns.flush()
            await self._audit(
                ret, AuditAction.UPDATE, copy.RETURNS["updated"].format(ref=ret.ref), changes
            )
            await self._event(ret, "return.updated")
        return await self._fresh(ret)

    # ================================================================ agree

    async def agree(self, return_id: uuid.UUID, *, expected_version: int) -> ReturnRead:
        """Agree the resolution. A credit-note return books its credit note here, through the
        invoice-note flow, for the returned lines' value."""
        ret = await self._locked(return_id)
        if needed_permission(ret.resolution) not in self._permissions:
            key = (
                "finance_required"
                if ret.resolution == ReturnResolution.CREDIT_NOTE
                else "trade_required"
            )
            raise PermissionDeniedError(copy.RETURNS[key], details={"code": "permission_denied"})
        if ret.status != ReturnStatus.OPEN:
            raise _conflict(
                "transition_not_allowed", status=ret.status, to=ReturnStatus.AGREED.value
            )
        ensure_version(expected_version, ret.version)
        lines = (await self._r.returns.lines_for([ret.id]))[ret.id]
        before = _snapshot(ret, lines)
        summary = copy.RETURNS["agreed"].format(
            ref=ret.ref, resolution=copy.RETURN_RESOLUTION_LABELS[ret.resolution]
        )
        credit_note = ret.resolution == ReturnResolution.CREDIT_NOTE
        await self._freeze_values(ret, lines, strict=credit_note)
        note: InvoiceNoteRead | None = None
        if credit_note:
            note = await self._credit_note(ret, lines)
            ret.invoice_note_id = note.id
            summary = copy.RETURNS["agreed_credit_note"].format(
                ref=ret.ref, note=note.ref, amount=f"{note.currency} {note.amount:f}"
            )
        ret.status = ReturnStatus.AGREED.value
        ret.version += 1
        ret.updated_by = self._ctx.actor_id
        await self._r.returns.flush()
        changes = changes_between(before, _snapshot(ret, lines), _AUDITED)
        if note is not None:
            changes["invoice_note_id"] = {"from": None, "to": str(note.id)}
        await self._audit(ret, AuditAction.UPDATE, summary, changes)
        await self._event(
            ret,
            "return.agreed",
            resolution=ret.resolution,
            invoice_note_id=str(note.id) if note else None,
        )
        return await self._fresh(ret)

    async def _freeze_values(
        self, ret: TradeReturn, lines: Sequence[TradeReturnLine], *, strict: bool
    ) -> None:
        """Store each line's value as agreed, so the return keeps showing what the credit note
        booked when the shipment line is edited later. `strict` (a credit note): a line whose
        shipment line was removed (409 `line_removed`) or whose unit changed (409
        `line_unit_changed`) can't be valued, so nothing is booked for less than was returned."""
        sources = await self._r.returns.shipment_lines(
            x.shipment_line_id for x in lines if x.shipment_line_id
        )
        removed = [x for x in lines if _source(x, sources) is None]
        if removed and strict:
            raise _conflict("line_removed", "line_removed_agree", count=len(removed), ref=ret.ref)
        for x in lines:
            source = _source(x, sources)
            if source is None:
                continue
            if share_of(source, x.quantity, x.unit) is None:
                if strict:
                    raise unit_changed(source, x.unit, ret.ref)
                continue
            value = line_value(source, x.quantity, x.unit)
            x.value_amount = value
            x.value_currency = source.value_currency if value is not None else None

    async def _credit_note(
        self, ret: TradeReturn, lines: Sequence[TradeReturnLine]
    ) -> InvoiceNoteRead:
        if ret.invoice_id is None:
            raise _conflict("credit_note_not_possible", "credit_note_needs_invoice")
        invoice = await self._r.returns.invoice(ret.invoice_id)
        if invoice is None:
            raise _not_found("invoice_not_found")
        totals = totals_of([(x.value_amount, x.value_currency) for x in lines])
        if totals.value is None or totals.currency is None or totals.value <= 0:
            raise _conflict("credit_note_not_possible", "credit_note_needs_value")
        if totals.currency != invoice.currency:
            raise _conflict(
                "credit_note_not_possible",
                "credit_note_currency",
                currency=totals.currency,
                number=invoice.ref or "",
                invoice_currency=invoice.currency,
            )
        reasons = ", ".join(
            dict.fromkeys(copy.RETURN_REASON_LABELS[x.reason].lower() for x in lines)
        )
        reason = copy.RETURNS["note_reason"].format(ref=ret.ref, count=len(lines), reasons=reasons)
        return await self._notes.create_note(
            invoice.id,
            InvoiceNoteCreate(
                kind=InvoiceNoteKind.CREDIT, amount=totals.value, reason=reason[:500]
            ),
        )

    # ================================================================ re-import

    async def create_reimport_shipment(
        self, return_id: uuid.UUID, *, expected_version: int
    ) -> tuple[ReimportShipmentRead, int]:
        """The import shipment that brings the goods back, with the export it reverses, and the
        return's new version (its ETag). Every line is checked before anything is created: a line
        whose shipment line was removed (409 `line_removed`) or whose unit changed (409
        `line_unit_changed`) can't be carried, and the shipment never goes out short."""
        ret = await self._locked(return_id)
        if not ret.physical_return:
            raise _conflict("reimport_not_applicable")
        if ret.reimport_shipment_id is not None:
            refs = await self._r.returns.shipment_refs([ret.reimport_shipment_id])
            raise _conflict("reimport_exists", ref=refs.get(ret.reimport_shipment_id, ""))
        if ret.status == ReturnStatus.OPEN:
            raise _conflict("reimport_not_agreed")
        if ReturnStatus(ret.status) not in RETURN_REIMPORT_STATUSES:
            raise _conflict("not_editable", status=ret.status)
        ensure_version(expected_version, ret.version)
        original = await self._r.returns.shipment(ret.shipment_id)
        if original is None:
            raise _not_found("shipment_not_found")
        lines = (await self._r.returns.lines_for([ret.id]))[ret.id]
        sources = await self._r.returns.shipment_lines(
            x.shipment_line_id for x in lines if x.shipment_line_id
        )
        goods = []
        removed = 0
        for x in lines:
            source = _source(x, sources)
            if source is None:
                removed += 1
                continue
            made = reimport_line(source, x.quantity, x.unit, return_ref=ret.ref)
            if x.value_amount is not None:
                # The value agreed (what a credit note booked), not today's line value.
                frozen = x.value_amount if x.value_amount > 0 else None
                made = made.model_copy(
                    update={
                        "value_amount": frozen,
                        "value_currency": x.value_currency if frozen is not None else None,
                    }
                )
            goods.append(made)
        if removed:
            raise _conflict(
                "line_removed",
                "line_removed_reimport",
                count=removed,
                ref=ret.ref,
                shipment=original.ref,
            )
        home = (
            await self._r.returns.home_country(ret.entity_id, self._ctx.tenant_id)
            or original.origin_country
            or UNKNOWN_COUNTRY
        )
        reimport_of = await self._reimport_of(ret, original, lines, home)
        ref = await self._numbering.next(IMPORT_SERIES, entity_id=ret.entity_id)
        created = await self._shipments.create(
            ReimportShipmentCreate(
                trade_direction=TradeDirection.IMPORT,
                customer_id=ret.buyer_id,
                shipper_id=ret.buyer_id,
                mode=original.mode,
                origin_country=original.destination_country,
                destination_country=home,
                pol=original.pod,
                pod=original.pol,
                incoterm=original.incoterm,
                payment_method=original.payment_method,
                is_fcl=original.is_fcl,
                notes=copy.RETURNS["reimport_created"].format(shipment=original.ref, ref=ret.ref),
                entity_id=ret.entity_id,
                reimport_of=reimport_of,
            ),
            ref=ref,
        )
        for made in goods:
            await self._shipments.apply(created.id, LineAdded(line=made))
        ret.reimport_shipment_id = created.id
        ret.version += 1
        ret.updated_by = self._ctx.actor_id
        await self._r.returns.flush()
        await self._audit(
            ret,
            AuditAction.UPDATE,
            copy.RETURNS["reimport_created"].format(shipment=created.ref, ref=ret.ref),
            {"reimport_shipment_id": {"from": None, "to": str(created.id)}},
        )
        await self._event(
            ret,
            "return.reimport_created",
            shipment_id=str(created.id),
            shipment_ref=created.ref,
            relief=reimport_of["relief"]["code"] if reimport_of["relief"] else None,
        )
        return ReimportShipmentRead(shipment_id=created.id, ref=created.ref), ret.version

    async def _reimport_of(
        self,
        ret: TradeReturn,
        original: Shipment,
        lines: Sequence[TradeReturnLine],
        home: str,
    ) -> dict[str, Any]:
        declaration = await self._r.returns.export_declaration(original.id)
        invoice_number = None
        if ret.invoice_id is not None:
            invoice_number = (await self._r.returns.invoice_refs([ret.invoice_id])).get(
                ret.invoice_id
            )
        facts = ReimportFacts(
            importing_country=home,
            exported_to=original.destination_country,
            export_declaration_number=declaration.number if declaration else None,
            export_declaration_date=declaration.declaration_date if declaration else None,
            reimported_on=clock.now().date(),
            resolution=ret.resolution,
            reasons=tuple(dict.fromkeys(x.reason for x in lines)),
        )
        relief = self._packs(home).reimport_relief(facts)
        return {
            "return_id": str(ret.id),
            "return_ref": ret.ref,
            "shipment_id": str(original.id),
            "shipment_ref": original.ref,
            "export_country": original.origin_country,
            "export_declaration_id": str(declaration.id) if declaration else None,
            "export_declaration_number": facts.export_declaration_number,
            "export_declaration_date": (
                facts.export_declaration_date.isoformat() if facts.export_declaration_date else None
            ),
            "invoice_id": str(ret.invoice_id) if ret.invoice_id else None,
            "invoice_number": invoice_number,
            "relief": relief_block(relief),
        }

    # ================================================================ transitions

    async def transition(
        self, return_id: uuid.UUID, data: ReturnTransition, *, expected_version: int
    ) -> ReturnRead:
        ret = await self._locked(return_id)
        to = ReturnStatus(data.to)
        if not transition_allowed(ret.status, to.value):
            raise _conflict("transition_not_allowed", status=ret.status, to=to.value)
        if to is ReturnStatus.IN_TRANSIT and not ret.physical_return:
            raise _conflict("transition_not_allowed", "transition_not_physical", to=to.value)
        if to is ReturnStatus.CLOSED and ret.status == ReturnStatus.AGREED and ret.physical_return:
            raise _conflict("transition_not_allowed", "transition_physical")
        if to is ReturnStatus.CANCELLED and (
            ret.invoice_note_id is not None or ret.reimport_shipment_id is not None
        ):
            raise _conflict("transition_not_allowed", "cancel_has_records")
        reason = (data.reason or "").strip() or None
        if to is ReturnStatus.CANCELLED and reason is None:
            raise _unprocessable("reason_required")
        ensure_version(expected_version, ret.version)
        lines = (await self._r.returns.lines_for([ret.id]))[ret.id]
        before = _snapshot(ret, lines)
        previous = ret.status
        ret.status = to.value
        if reason is not None:
            ret.status_reason = reason
        ret.version += 1
        ret.updated_by = self._ctx.actor_id
        await self._r.returns.flush()
        await self._audit(
            ret,
            AuditAction.UPDATE,
            copy.RETURNS["status_changed"].format(ref=ret.ref, status=previous, to=ret.status),
            changes_between(before, _snapshot(ret, lines), _AUDITED),
        )
        extra: dict[str, Any] = {"from": previous}
        if to is ReturnStatus.RECEIVED:
            # No stock lot is booked from a return yet (ADR 0413 §7): say so on the event; the
            # read's `next_step` tells the person to record the lot by hand.
            extra["stock"] = "not_tracked"
        await self._event(ret, f"return.{ret.status}", **extra)
        return await self._fresh(ret)

    # ================================================================ guards and helpers

    async def _locked(self, return_id: uuid.UUID) -> TradeReturn:
        ret = await self._r.returns.get_one(return_id, lock=True)
        if ret is None:
            raise _not_found("return_not_found")
        return ret

    async def _check_invoice(self, invoice_id: uuid.UUID, shipment: Shipment) -> None:
        invoice = await self._r.returns.invoice(invoice_id)
        if invoice is None:
            raise _not_found("invoice_not_found")
        if invoice.shipment_id != shipment.id or invoice.customer_id != shipment.customer_id:
            raise _unprocessable(
                "invoice_not_for_shipment", number=invoice.ref or "(draft)", ref=shipment.ref
            )

    async def _checked_lines(
        self,
        return_id: uuid.UUID,
        shipment: Shipment,
        lines: Sequence[ReturnLineIn],
        *,
        exclude: uuid.UUID | None,
    ) -> builtins.list[TradeReturnLine]:
        """The return's lines, each on the shipment, in a unit of its line, and within what was
        shipped minus what earlier returns took (422 with the ticket's codes)."""
        for x in lines:
            if x.shipment_line_id is None:
                # Invoices carry no lines of their own yet (ADR 0413 §3).
                raise UnprocessableError(
                    copy.RETURNS["invoice_line_unsupported"],
                    details={"code": "line_not_on_shipment"},
                )
        ids = [x.shipment_line_id for x in lines if x.shipment_line_id is not None]
        if len(set(ids)) != len(ids):
            raise _unprocessable("duplicate_line")
        sources = await self._r.returns.shipment_lines(ids)
        earlier = await self._r.returns.returned(ids, exclude=exclude)
        out = []
        for x in lines:
            assert x.shipment_line_id is not None
            source = sources.get(x.shipment_line_id)
            if source is None or source.shipment_id != shipment.id:
                raise _unprocessable("line_not_on_shipment", ref=shipment.ref)
            if source.product_id is None:
                raise _unprocessable(
                    "line_without_product", line_no=source.line_no, ref=shipment.ref
                )
            share = share_of(source, x.quantity, x.unit)
            if share is None:
                raise _unprocessable(
                    "unit_not_on_line", line_no=source.line_no, units=units_of(source), unit=x.unit
                )
            used = returned_share(source, earlier)
            if used + share > 1:
                measure = measure_of(source, x.unit) or Decimal(0)
                available = available_in(source, x.unit, used)
                raise UnprocessableError(
                    copy.RETURNS["quantity_exceeds_shipped"].format(
                        available=_fmt_qty(available),
                        unit=x.unit,
                        line_no=source.line_no,
                        shipped=_fmt_qty(measure),
                        returned=_fmt_qty(measure - available),
                    ),
                    details={
                        "code": "quantity_exceeds_shipped",
                        "shipment_line_id": str(source.id),
                        "available": f"{available:f}",
                        "unit": x.unit,
                    },
                )
            out.append(
                TradeReturnLine(
                    id=new_id(),
                    tenant_id=self._ctx.tenant_id,
                    return_id=return_id,
                    shipment_line_id=source.id,
                    product_id=source.product_id,
                    quantity=x.quantity,
                    unit=x.unit,
                    reason=x.reason.value,
                    note=x.note,
                )
            )
        return out

    async def _audit(
        self,
        ret: TradeReturn,
        action: AuditAction,
        summary: str,
        changes: dict[str, dict[str, Any]],
    ) -> None:
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=ret.id,
            summary=summary[:500],
            changes=changes,
        )

    async def _event(self, ret: TradeReturn, type_: str, **extra: Any) -> None:
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=ret.id,
            payload={
                "label": copy.RETURN_EVENTS[type_],
                "ref": ret.ref,
                "status": ret.status,
                **extra,
            },
        )
