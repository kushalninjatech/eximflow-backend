"""Finalise checks: may this invoice be issued under its tax treatment? (ADR 0281, amendment)

`problems` is pure: it takes the treatment, the seller's registrations and the buyer's tax ids,
and lists every condition that isn't met, in a fixed order (treatment → registrations → buyer
ids). Only pack data decides; the core never branches on a country (hard rule 9). Buyer ids are
checked by the buyer's own country pack (`assess_tax_id`).

The e-invoice reference never refuses an issue: the scheme builds its id from the number the
invoice gets when it is issued (ADR 0281 amendment §2). `e_invoice_requirement` states, in the
snapshot, that the reference is required; `e_invoice_reference_problem` is the pure check the
later send/share gate uses.

`snapshot` is the treatment as it stood when the invoice was issued (`invoices.tax_treatment`),
so a later pack change never rewrites an issued invoice.

`InvoiceTaxGate` is the one impure part: it loads those inputs for an invoice, raises one 422
`invoice_tax_requirements_unmet` with every problem, or stores the snapshot. A proforma isn't a
tax invoice: it is never refused, but still gets the snapshot.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final

from app.core import copy
from app.core.constants import TradeDirection
from app.core.exceptions import UnprocessableError
from app.core.payment_constants import InvoiceKind, InvoiceStatus
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.company import CompanyRegistration
from app.models.payments import Invoice
from app.packs.facts import EInvoiceScheme, TaxTreatment
from app.packs.tax_id_check import assess_tax_id
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import CompanyRegistrationRepository
from app.repositories.e_invoicing import EntityEInvoiceScopeRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.party import PartyRepository
from app.services.e_invoicing_service import EInvoicingService
from app.services.invoice_tax.selection import (
    Selection,
    destination,
    known_treatment,
    select,
)
from app.services.invoice_tax.service import InvoiceTaxService

PROBLEM_CODE: Final = "invoice_tax_requirements_unmet"

# One problem as the API returns it (`details.problems[]`): `kind` plus the kind's own keys.
Problem = dict[str, str | None]
# The snapshot's `e_invoice`: `{"scheme", "label", "required"}` (None: no reference required).
EInvoiceRequirement = dict[str, str | bool]


class ProblemKind(StrEnum):
    TREATMENT_MISSING = "treatment_missing"
    REGISTRATION_MISSING = "registration_missing"
    REGISTRATION_EXPIRED = "registration_expired"
    BUYER_ID_MISSING = "buyer_id_missing"
    BUYER_ID_INVALID = "buyer_id_invalid"
    E_INVOICE_REFERENCE_MISSING = "e_invoice_reference_missing"


@dataclass(frozen=True, slots=True)
class HeldRegistration:
    """A live (not archived) registration the seller's legal entity holds."""

    type_code: str
    valid_from: date | None = None
    valid_to: date | None = None

    def live_on(self, on: date) -> bool:
        """In force on `on`; open-ended where a date is missing."""
        if self.valid_from is not None and on < self.valid_from:
            return False
        return self.valid_to is None or on <= self.valid_to


@dataclass(frozen=True, slots=True)
class InvoiceTaxFacts:
    """What the checks look at, besides the treatment."""

    issue_date: date
    registrations: Sequence[HeldRegistration] = ()
    buyer_country: str | None = None
    # The buyer party's stored ids: `[{"type": "VAT", "value": "..."}]`.
    buyer_tax_ids: Sequence[Mapping[str, object]] = ()


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """The treatment to issue under (None: none needed or none resolvable), what's unmet, and
    the e-invoice reference the snapshot states as required (None: none)."""

    treatment: TaxTreatment | None
    problems: list[Problem] = field(default_factory=list)
    e_invoice: EInvoiceRequirement | None = None

    @property
    def ok(self) -> bool:
        return not self.problems


def _upper(value: object) -> str:
    return str(value or "").strip().upper()


def _fact(treatment: TaxTreatment) -> Problem:
    """How sure the rule is (ADR 0230 §6): a `to_verify` rule still refuses, and says so."""
    return {"fact_status": treatment.status.value, "verify": treatment.provenance.verify}


def registration_problem(
    code: str, held: Iterable[HeldRegistration], on: date
) -> tuple[ProblemKind, date | None] | None:
    """None when a registration of type `code` is live on `on`. Otherwise `registration_expired`
    with the latest end date when one of that type ended before `on`, else
    `registration_missing` (none held, or none started yet)."""
    of_type = [r for r in held if _upper(r.type_code) == code]
    if any(r.live_on(on) for r in of_type):
        return None
    ended = [r.valid_to for r in of_type if r.valid_to is not None and r.valid_to < on]
    if ended:
        return ProblemKind.REGISTRATION_EXPIRED, max(ended)
    return ProblemKind.REGISTRATION_MISSING, None


def buyer_id_problem(
    code: str, country: str | None, tax_ids: Iterable[Mapping[str, object]]
) -> tuple[ProblemKind, str | None] | None:
    """None when the buyer holds an id of type `code` that the buyer's country pack accepts.
    Otherwise `buyer_id_invalid` with the first such id as stored, else `buyer_id_missing`."""
    of_type = [e for e in tax_ids if _upper(e.get("type")) == code]
    if not of_type:
        return ProblemKind.BUYER_ID_MISSING, None
    for entry in of_type:
        if assess_tax_id(country, code, str(entry.get("value") or "")).ok:
            return None
    return ProblemKind.BUYER_ID_INVALID, str(of_type[0].get("value") or "").strip()


def treatment_required(selection: Selection, stored_code: str | None) -> bool:
    """Whether an invoice with no resolvable treatment is `treatment_missing`. Only when the
    seller pack states treatments in force for the direction and date, and either a code was
    stored (it is no longer one of them: the person picks again) or one of them applies to this
    buyer and destination. A supply none of them covers (a domestic sale, a sale to an
    unregistered buyer in another member state) is one the pack states nothing for: it asks for
    nothing, as a pack with no treatments (ADR 0281 amendment §4)."""
    if not selection.options:
        return False
    return stored_code is not None or any(o.applicable for o in selection.options)


def problems(
    treatment: TaxTreatment | None, facts: InvoiceTaxFacts, *, required: bool
) -> list[Problem]:
    """Every unmet condition, in order: treatment, registrations, buyer ids. `required`: see
    `treatment_required`. The e-invoice reference is never one of them (module docstring)."""
    if treatment is None:
        return [{"kind": ProblemKind.TREATMENT_MISSING.value}] if required else []
    fact = _fact(treatment)
    out: list[Problem] = []
    for code in treatment.required_registrations:
        found = registration_problem(_upper(code), facts.registrations, facts.issue_date)
        if found is None:
            continue
        kind, valid_to = found
        item: Problem = {"kind": kind.value, "registration": code}
        if valid_to is not None:
            item["valid_to"] = valid_to.isoformat()
        out.append({**item, **fact})
    for code in treatment.buyer_ids:
        bad = buyer_id_problem(_upper(code), facts.buyer_country, facts.buyer_tax_ids)
        if bad is None:
            continue
        kind, value = bad
        item = {"kind": kind.value, "buyer_id": code}
        if kind is ProblemKind.BUYER_ID_INVALID:
            item["value"] = value
        out.append({**item, **fact})
    return out


def e_invoice_requirement(
    treatment: TaxTreatment, *, in_scope: bool, scheme: EInvoiceScheme | None = None
) -> EInvoiceRequirement | None:
    """The snapshot's `e_invoice`: required when the treatment names a scheme and the seller
    entity is in scope of it on the issue date, else None. `scheme` is the seller pack's scheme
    of that code (for its `reference_label`); the label falls back to the scheme code."""
    code = treatment.e_invoice
    if code is None or not in_scope:
        return None
    label = scheme.reference_label if scheme is not None else None
    return {"scheme": code, "label": label or code, "required": True}


def e_invoice_reference_problem(
    treatment: TaxTreatment,
    *,
    in_scope: bool,
    recorded_scheme: str | None,
    reference: str | None,
) -> Problem | None:
    """`e_invoice_reference_missing` when the entity is in scope of the treatment's scheme and
    no reference of that scheme is recorded, else None. Not a finalise check: the gate that
    refuses to send or share an invoice without its reference uses it (a follow-up ticket)."""
    code = treatment.e_invoice
    if code is None or not in_scope:
        return None
    if (reference or "").strip() and _upper(recorded_scheme) == _upper(code):
        return None
    return {
        "kind": ProblemKind.E_INVOICE_REFERENCE_MISSING.value,
        "scheme": code,
        **_fact(treatment),
    }


def send_reference_problem(
    *,
    kind: str,
    status: str,
    snapshot: Mapping[str, object] | None,
    recorded_scheme: str | None,
    reference: str | None,
) -> Problem | None:
    """`{"kind": "e_invoice_reference_missing", "scheme", "label"}` when this issued commercial
    invoice's snapshot requires a reference and none of that scheme is recorded, else None.

    The snapshot (`invoices.tax_treatment`) is the fact, not the live scope: a scope answer
    changed after issue doesn't change an issued invoice (#496, ADR 0453). A proforma, a draft,
    a cancelled invoice and a pre-#60 invoice with no snapshot are never gated."""
    if kind != InvoiceKind.COMMERCIAL.value:
        return None
    if status in (InvoiceStatus.DRAFT.value, InvoiceStatus.CANCELLED.value):
        return None
    if snapshot is None:
        return None
    e_invoice = snapshot.get("e_invoice")
    if not isinstance(e_invoice, Mapping) or e_invoice.get("required") is not True:
        return None
    code = str(e_invoice.get("scheme") or "").strip()
    if not code:
        return None
    if (reference or "").strip() and _upper(recorded_scheme) == _upper(code):
        return None
    label = str(e_invoice.get("label") or "").strip() or code
    return {"kind": ProblemKind.E_INVOICE_REFERENCE_MISSING.value, "scheme": code, "label": label}


def snapshot(
    treatment: TaxTreatment, taken_on: date, *, e_invoice: EInvoiceRequirement | None = None
) -> dict[str, object]:
    """`invoices.tax_treatment`: the treatment as issued (ADR 0281 §1, plus `taken_on` and
    `e_invoice`, see `e_invoice_requirement`)."""
    return {
        "code": treatment.code,
        "name": treatment.name,
        "effect": treatment.effect.value if treatment.effect is not None else None,
        "legal_basis": treatment.legal_basis,
        "legend": treatment.legend,
        "legend_verbatim": treatment.legend_verbatim,
        "status": treatment.status.value,
        "sources": list(treatment.provenance.sources),
        "taken_on": taken_on.isoformat(),
        "e_invoice": dict(e_invoice) if e_invoice is not None else None,
    }


def unmet(found: list[Problem]) -> UnprocessableError:
    return UnprocessableError(
        copy.PAYMENTS[PROBLEM_CODE], details={"code": PROBLEM_CODE, "problems": found}
    )


# ================================================================ loading the inputs


class InvoiceTaxGate:
    """Runs the checks on an invoice about to be issued (finalise, or created as issued)."""

    def __init__(self, ctx: TenantContext, db: DbSession) -> None:
        self._ctx = ctx
        # The seller pack comes from the same place as the treatment stamped on the invoice.
        self._taxes = InvoiceTaxService.on(ctx, db)
        self._entities = LegalEntityRepository(db)
        self._parties = PartyRepository(db)
        self._registrations = CompanyRegistrationRepository(db)
        self._scopes = EInvoicingService(
            ctx,
            entities=self._entities,
            scopes=EntityEInvoiceScopeRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        )

    async def _held(
        self, entity_id: uuid.UUID, codes: Iterable[str]
    ) -> builtins.list[HeldRegistration]:
        held: list[HeldRegistration] = []
        for code in dict.fromkeys(_upper(c) for c in codes):
            cursor: str | None = None
            while True:
                rows, cursor = await self._registrations.search(
                    type_code=code,
                    country=None,
                    expiring_before=None,
                    include_archived=False,
                    cursor=cursor,
                    limit=200,
                    entity_id=entity_id,
                )
                held.extend(_held(r) for r in rows)
                if cursor is None:
                    break
        return held

    async def check(self, invoice: Invoice) -> CheckOutcome:
        """The treatment the invoice would be issued under, every unmet condition, and the
        e-invoice reference it requires. A proforma isn't the supply's tax invoice (the
        registrations, buyer ids and e-invoice reference attach to the commercial invoice): no
        refusal and no reference, only the treatment for its snapshot."""
        seller = await self._taxes.seller(invoice)
        direction = TradeDirection(invoice.trade_direction)
        on = invoice.issue_date
        code = invoice.tax_treatment_code
        treatment = (
            known_treatment(seller.pack, code, direction=direction, on=on)
            if code is not None
            else None
        )
        if invoice.kind != InvoiceKind.COMMERCIAL.value:
            return CheckOutcome(treatment)
        buyer = await self._parties.get(invoice.customer_id)
        buyer_country = buyer.country if buyer is not None else None
        buyer_ids = list(buyer.tax_ids or []) if buyer is not None else []
        if treatment is None:
            selection = select(
                seller.pack,
                direction=direction,
                on=on,
                dest=destination(seller.country, buyer_country),
                buyer_id_types=_accepted(buyer_country, buyer_ids),
            )
            required = treatment_required(selection, code)
            return CheckOutcome(None, problems(None, InvoiceTaxFacts(on), required=required))
        entity = await self._entities.get(invoice.entity_id) if invoice.entity_id else None
        if entity is None:
            entity = await self._entities.default()
        facts = InvoiceTaxFacts(
            issue_date=on,
            registrations=await self._held(entity.id, treatment.required_registrations),
            buyer_country=buyer_country,
            buyer_tax_ids=buyer_ids,
        )
        scheme = treatment.e_invoice
        in_scope = scheme is not None and await self._scopes.in_scope(entity.id, scheme, on)
        return CheckOutcome(
            treatment,
            problems(treatment, facts, required=True),
            e_invoice_requirement(
                treatment,
                in_scope=in_scope,
                scheme=seller.pack.e_invoice_scheme(scheme, on) if scheme is not None else None,
            ),
        )

    async def issue(self, invoice: Invoice, *, taken_on: date) -> None:
        """Refuse with every unmet condition (422), else snapshot the treatment onto the invoice
        (the caller flushes it with the rest of the issue)."""
        outcome = await self.check(invoice)
        if not outcome.ok:
            raise unmet(outcome.problems)
        if outcome.treatment is not None:
            invoice.tax_treatment = snapshot(
                outcome.treatment, taken_on, e_invoice=outcome.e_invoice
            )


def _accepted(country: str | None, tax_ids: Iterable[Mapping[str, object]]) -> list[str]:
    """The buyer's id types its own pack accepts (what the treatment selection looks at)."""
    out: list[str] = []
    for entry in tax_ids:
        assessed = assess_tax_id(country, str(entry.get("type", "")), str(entry.get("value", "")))
        if assessed.ok:
            out.append(assessed.type)
    return out


def _held(row: CompanyRegistration) -> HeldRegistration:
    return HeldRegistration(row.type_code, row.valid_from, row.valid_to)
