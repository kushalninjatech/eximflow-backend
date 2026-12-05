"""Finalise checks: may this invoice be issued under its tax treatment? (ADR 0281, amendment)

`problems` is pure: it takes the treatment, the seller's registrations, the buyer's tax ids, the
e-invoice scope flag and the reference recorded on the invoice, and lists every condition that
isn't met, in a fixed order (treatment → registrations → buyer ids → e-invoice reference). Only
pack data decides; the core never branches on a country (hard rule 9). Buyer ids are checked by
the buyer's own country pack (`assess_tax_id`).

`snapshot` is the treatment as it stood when the invoice was issued (`invoices.tax_treatment`),
so a later pack change never rewrites an issued invoice.

`InvoiceTaxGate` is the one impure part: it loads those inputs for an invoice, raises one 422
`invoice_tax_requirements_unmet` with every problem, or stores the snapshot.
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
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.company import CompanyRegistration
from app.models.payments import Invoice
from app.packs.facts import TaxTreatment
from app.packs.registry import get_pack
from app.packs.tax_id_check import assess_tax_id
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import CompanyRegistrationRepository
from app.repositories.e_invoicing import EntityEInvoiceScopeRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.party import PartyRepository
from app.services.e_invoicing_service import EInvoicingService
from app.services.invoice_tax.selection import known_treatment, tax_treatments_in_force

PROBLEM_CODE: Final = "invoice_tax_requirements_unmet"

# One problem as the API returns it (`details.problems[]`): `kind` plus the kind's own keys.
Problem = dict[str, str | None]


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
    # The seller entity is in scope of the treatment's e-invoice scheme on the issue date (#57).
    e_invoice_in_scope: bool = False
    # The reference recorded on the invoice and its scheme (both or neither, a DB CHECK).
    e_invoice_scheme: str | None = None
    e_invoice_reference: str | None = None


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """The treatment to issue under (None: none needed or none resolvable) and what's unmet."""

    treatment: TaxTreatment | None
    problems: list[Problem] = field(default_factory=list)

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


def problems(
    treatment: TaxTreatment | None, facts: InvoiceTaxFacts, *, required: bool
) -> list[Problem]:
    """Every unmet condition, in order: treatment, registrations, buyer ids, e-invoice reference.
    `required`: the seller pack states treatments in force for the invoice's direction and date
    (`Selection.treatment_required`); a pack with none asks for nothing."""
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
    scheme = treatment.e_invoice
    if scheme is not None and facts.e_invoice_in_scope:
        recorded = bool((facts.e_invoice_reference or "").strip()) and (
            _upper(facts.e_invoice_scheme) == _upper(scheme)
        )
        if not recorded:
            out.append(
                {"kind": ProblemKind.E_INVOICE_REFERENCE_MISSING.value, "scheme": scheme, **fact}
            )
    return out


def snapshot(treatment: TaxTreatment, taken_on: date) -> dict[str, object]:
    """`invoices.tax_treatment`: the treatment as issued (ADR 0281 §1, plus `taken_on`)."""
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
        """The treatment the invoice would be issued under and every unmet condition."""
        entity = await self._entities.get(invoice.entity_id) if invoice.entity_id else None
        if entity is None:
            entity = await self._entities.default()
        pack = get_pack(entity.country.strip().upper())
        direction = TradeDirection(invoice.trade_direction)
        on = invoice.issue_date
        required = bool(tax_treatments_in_force(pack, direction, on))
        code = invoice.tax_treatment_code
        treatment = (
            known_treatment(pack, code, direction=direction, on=on) if code is not None else None
        )
        if treatment is None:
            return CheckOutcome(None, problems(None, InvoiceTaxFacts(on), required=required))
        buyer = await self._parties.get(invoice.customer_id)
        scheme = treatment.e_invoice
        facts = InvoiceTaxFacts(
            issue_date=on,
            registrations=await self._held(entity.id, treatment.required_registrations),
            buyer_country=buyer.country if buyer is not None else None,
            buyer_tax_ids=list(buyer.tax_ids or []) if buyer is not None else [],
            e_invoice_in_scope=(
                scheme is not None and await self._scopes.in_scope(entity.id, scheme, on)
            ),
            e_invoice_scheme=invoice.e_invoice_scheme,
            e_invoice_reference=invoice.e_invoice_reference,
        )
        return CheckOutcome(treatment, problems(treatment, facts, required=required))

    async def issue(self, invoice: Invoice, *, taken_on: date) -> None:
        """Refuse with every unmet condition (422), else snapshot the treatment onto the invoice
        (the caller flushes it with the rest of the issue)."""
        outcome = await self.check(invoice)
        if not outcome.ok:
            raise unmet(outcome.problems)
        if outcome.treatment is not None:
            invoice.tax_treatment = snapshot(outcome.treatment, taken_on)


def _held(row: CompanyRegistration) -> HeldRegistration:
    return HeldRegistration(row.type_code, row.valid_from, row.valid_to)
