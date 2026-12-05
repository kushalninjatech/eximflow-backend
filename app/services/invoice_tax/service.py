"""Invoice tax treatments and e-invoice references (ADR 0281).

The seller's pack is the invoice's legal entity's country (ADR 0130; EU member states get the EU
pack narrowed to them by `get_pack`). This service reads the invoice, its entity and its buyer,
asks `selection` (pure) what applies, stores the default on create, checks a person's choice on a
draft, and records the e-invoice reference a tenant obtained elsewhere. It never computes tax
amounts and never issues, clears or reports an e-invoice.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.payment_constants import InvoiceStatus
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.payments import Invoice
from app.packs.base import CountryPack
from app.packs.facts import Deadline, EvidenceRule, TaxTreatment
from app.packs.registry import GLOBAL_CODE, get_pack
from app.packs.tax_id_check import assess_tax_id
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.party import PartyRepository
from app.repositories.payments import InvoiceRepository
from app.schemas.invoice_tax import (
    EInvoiceRecord,
    InvoiceTaxTreatments,
    TaxTreatmentOption,
    TreatmentEvidence,
)
from app.schemas.payments import InvoiceDetail
from app.services.invoice_tax.selection import (
    Option,
    Selection,
    destination,
    e_invoice_problem,
    known_treatment,
    select,
)
from app.services.payments_support import INVOICE
from app.services.record_support import jsonable

TREATMENT_CHANGED = "invoice.tax_treatment_changed"
E_INVOICE_RECORDED = "invoice.e_invoice_recorded"
# A reference is recorded around issue: on drafts and on open (issued, unpaid) invoices.
_E_INVOICE_STATUSES = frozenset({InvoiceStatus.DRAFT.value, InvoiceStatus.OPEN.value})
# --- #496 an invoice paid before anyone recorded its reference can still get one, once
# (otherwise the send gate would hold it forever; ADR 0453).
_E_INVOICE_ONCE_STATUSES = frozenset({InvoiceStatus.PARTIALLY_PAID.value, InvoiceStatus.PAID.value})


class InvoiceReader(Protocol):
    async def get(self, invoice_id: uuid.UUID) -> InvoiceDetail: ...


@dataclass(frozen=True)
class InvoiceTaxRepositories:
    invoices: InvoiceRepository
    entities: LegalEntityRepository
    parties: PartyRepository
    audit: AuditRepository
    events: EventRepository

    @classmethod
    def on(cls, db: DbSession) -> InvoiceTaxRepositories:
        return cls(
            invoices=InvoiceRepository(db),
            entities=LegalEntityRepository(db),
            parties=PartyRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        )


@dataclass(frozen=True, slots=True)
class Seller:
    pack: CountryPack
    country: str


def _unprocessable(key: str, **params: str) -> UnprocessableError:
    return UnprocessableError(copy.PAYMENTS[key].format(**params), details={"code": key})


def _period(deadline: Deadline) -> str:
    return f"P{deadline.days}D" if deadline.days is not None else f"P{deadline.months}M"


def _evidence(evidence: EvidenceRule) -> TreatmentEvidence:
    deadline = evidence.deadline
    any_of = [list(option) for option in evidence.any_of]
    if deadline is None:
        return TreatmentEvidence(
            documents=list(evidence.documents), any_of=any_of, rule=None, due=None
        )
    return TreatmentEvidence(
        documents=list(evidence.documents),
        any_of=any_of,
        rule=deadline.rule,
        due=_period(deadline),
        day_count=deadline.day_count,
        end_of_month=deadline.end_of_month,
        day_of_month=deadline.day_of_month,
    )


def option_read(option: Option) -> TaxTreatmentOption:
    t = option.treatment
    assert t.effect is not None  # tax-kind treatments carry their effect
    evidence = t.evidence
    return TaxTreatmentOption(
        code=t.code,
        name=t.name,
        effect=t.effect,
        legal_basis=t.legal_basis,
        legend=t.legend,
        required_registrations=list(t.required_registrations),
        buyer_ids=list(t.buyer_ids),
        e_invoice=t.e_invoice,
        evidence=_evidence(evidence) if evidence is not None else None,
        status=t.status,
        verify=t.provenance.verify,
        applicable=option.applicable,
        why_not=option.why_not.value if option.why_not is not None else None,
    )


def selection_read(seller: Seller, selection: Selection) -> InvoiceTaxTreatments:
    return InvoiceTaxTreatments(
        seller_pack=seller.pack.country or GLOBAL_CODE,
        destination=selection.destination,
        buyer_registered=selection.buyer_registered,
        pack_states_treatments=selection.pack_states_treatments,
        treatment_required=selection.treatment_required,
        default_code=selection.default_code,
        options=[option_read(o) for o in selection.options],
    )


class InvoiceTaxService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: InvoiceTaxRepositories,
        reader: InvoiceReader | None = None,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._reader = reader

    @classmethod
    def on(
        cls, ctx: TenantContext, db: DbSession, reader: InvoiceReader | None = None
    ) -> InvoiceTaxService:
        """On a caller's session (the invoice create and draft edit use it in their write)."""
        return cls(ctx, InvoiceTaxRepositories.on(db), reader)

    # ================================================================ reads

    async def _invoice(self, invoice_id: uuid.UUID, *, lock: bool = False) -> Invoice:
        invoice = await self._r.invoices.get_one(invoice_id, lock=lock)
        if invoice is None:
            raise NotFoundError(copy.PAYMENTS["invoice_not_found"])
        return invoice

    async def seller(self, invoice: Invoice) -> Seller:
        """The invoice's legal entity's pack (the workspace's default entity if unresolved)."""
        entity = await self._r.entities.get(invoice.entity_id) if invoice.entity_id else None
        if entity is None:
            entity = await self._r.entities.default()
        country = entity.country.strip().upper()
        return Seller(get_pack(country), country)

    async def _selection(self, invoice: Invoice, seller: Seller) -> Selection:
        buyer = await self._r.parties.get(invoice.customer_id)
        buyer_country = buyer.country if buyer is not None else None
        ids: list[str] = []
        for entry in buyer.tax_ids if buyer is not None else []:
            assessed = assess_tax_id(
                buyer_country, str(entry.get("type", "")), str(entry.get("value", ""))
            )
            if assessed.ok:
                ids.append(assessed.type)
        return select(
            seller.pack,
            direction=TradeDirection(invoice.trade_direction),
            on=invoice.issue_date,
            dest=destination(seller.country, buyer_country),
            buyer_id_types=ids,
        )

    async def treatments(self, invoice_id: uuid.UUID) -> InvoiceTaxTreatments:
        """Which treatments apply to the invoice, and the default (`GET …/tax-treatments`)."""
        invoice = await self._invoice(invoice_id)
        seller = await self.seller(invoice)
        return selection_read(seller, await self._selection(invoice, seller))

    # ================================================================ choosing

    async def checked_code(self, invoice: Invoice, code: str | None) -> str | None:
        """A person's choice: a tax treatment of the seller pack in force on the issue date for
        the invoice's direction (else 422 `tax_treatment_unknown`), or None."""
        if code is None:
            return None
        seller = await self.seller(invoice)
        treatment: TaxTreatment | None = known_treatment(
            seller.pack,
            code,
            direction=TradeDirection(invoice.trade_direction),
            on=invoice.issue_date,
        )
        if treatment is None:
            raise _unprocessable("tax_treatment_unknown", code=code.strip().upper())
        return treatment.code

    async def stamp_on_create(self, invoice: Invoice, code: str | None, *, given: bool) -> None:
        """On create: the code given (checked), else the default for the invoice."""
        if given:
            chosen = await self.checked_code(invoice, code)
        else:
            seller = await self.seller(invoice)
            chosen = (await self._selection(invoice, seller)).default_code
        if chosen != invoice.tax_treatment_code:
            invoice.tax_treatment_code = chosen
            await self._r.invoices.flush()

    async def change_event(self, invoice: Invoice, before: str | None) -> None:
        await self._r.events.append(
            self._ctx,
            type=TREATMENT_CHANGED,
            subject_type=INVOICE,
            subject_id=invoice.id,
            payload={
                "ref": invoice.ref,
                "label": copy.PAYMENT_EVENTS[TREATMENT_CHANGED],
                "from": before,
                "to": invoice.tax_treatment_code,
            },
        )

    # ================================================================ e-invoice reference

    async def record_e_invoice(
        self, invoice_id: uuid.UUID, data: EInvoiceRecord, *, expected_version: int
    ) -> InvoiceDetail:
        """Record the reference a tenant obtained from the scheme: on draft or open invoices, or
        once on a paid or part-paid invoice that has none yet (#496)."""
        invoice = await self._invoice(invoice_id, lock=True)
        # Status before version: repeating on a locked invoice still says why.
        recordable = invoice.status in _E_INVOICE_STATUSES or (
            invoice.status in _E_INVOICE_ONCE_STATUSES and invoice.e_invoice_reference is None
        )
        if not recordable:
            raise ConflictError(
                copy.PAYMENTS["e_invoice_locked"], details={"code": "e_invoice_locked"}
            )
        ensure_version(expected_version, invoice.version)
        seller = await self.seller(invoice)
        scheme, problem = e_invoice_problem(
            seller.pack, data.scheme, data.reference, on=invoice.issue_date
        )
        if problem is not None:
            raise _unprocessable(problem.value, scheme=data.scheme)
        assert scheme is not None
        values: dict[str, Any] = {
            "e_invoice_scheme": scheme.code,
            "e_invoice_reference": data.reference.strip(),
            "e_invoice_qr": data.qr,
        }
        changes = {
            field: {"from": jsonable(getattr(invoice, field)), "to": jsonable(value)}
            for field, value in values.items()
            if getattr(invoice, field) != value
        }
        if changes:
            for field, value in values.items():
                setattr(invoice, field, value)
            invoice.e_invoice_recorded_at = clock.now()
            invoice.version += 1
            invoice.updated_by = self._ctx.actor_id
            await self._r.invoices.flush()
            label = scheme.reference_label or scheme.name
            await self._r.audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=INVOICE,
                subject_id=invoice.id,
                summary=copy.PAYMENTS["e_invoice_recorded"].format(label=label),
                changes=changes,
            )
            await self._r.events.append(
                self._ctx,
                type=E_INVOICE_RECORDED,
                subject_type=INVOICE,
                subject_id=invoice.id,
                payload={
                    "ref": invoice.ref,
                    "label": copy.PAYMENT_EVENTS[E_INVOICE_RECORDED],
                    "scheme": scheme.code,
                },
            )
        assert self._reader is not None, "built with the invoice reader for writes"
        return await self._reader.get(invoice.id)
