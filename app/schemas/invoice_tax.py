"""Invoice tax treatments and e-invoice references (ADR 0281).

`InvoiceTaxTreatments` answers "which treatments apply to this invoice?" from the seller's country
pack; `EInvoiceRecord` records a reference the tenant obtained elsewhere (EximFlow never issues,
clears or reports an e-invoice).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from app.packs.facts import DayCount, Destination, FactStatus, TaxEffect
from app.schemas.common import StrictModel

# Codes are checked against the seller pack by the service (422 with the ticket's codes), so the
# schema only normalises them.
TreatmentCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True)]
SchemeCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True)]
EInvoiceReference = Annotated[str, StringConstraints(strip_whitespace=True)]
QrPayload = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]


class TreatmentEvidence(BaseModel):
    """What proves the treatment, and by when. `due` is an ISO 8601 period from `rule`'s start;
    `day_count="working"` counts its days as working days, `end_of_month` moves the deadline
    to the last day of the month the period ends in, and `day_of_month` moves it to that day of
    the month the period ends in (clamped to the month's last day), so `due` alone never
    misstates `rule`."""

    documents: list[str]
    # Alternatives: every code of at least one of these sets is needed too (empty: no choice).
    any_of: list[list[str]] = []
    rule: str | None
    due: str | None
    day_count: DayCount | None = None
    end_of_month: bool = False
    day_of_month: int | None = None


class TaxTreatmentOption(BaseModel):
    code: str
    name: str
    effect: TaxEffect
    legal_basis: str
    legend: str | None
    required_registrations: list[str]
    buyer_ids: list[str]
    e_invoice: str | None
    evidence: TreatmentEvidence | None
    status: FactStatus
    verify: str | None
    applicable: bool
    why_not: Literal["destination", "buyer_registration"] | None


class InvoiceTaxTreatments(BaseModel):
    # The seller's pack: the entity's country (`_global` when no deep pack covers it).
    seller_pack: str
    destination: Destination
    buyer_registered: bool
    # False: the pack states no treatments yet (not "no rule"); the invoice needs none.
    pack_states_treatments: bool
    treatment_required: bool
    default_code: str | None
    options: list[TaxTreatmentOption]


class TaxTreatmentSnapshot(BaseModel):
    """The treatment as it stood when the invoice was finalised (`invoices.tax_treatment`)."""

    code: str
    name: str
    effect: TaxEffect | None = None
    legal_basis: str | None = None
    legend: str | None = None
    legend_verbatim: bool = False
    status: FactStatus | None = None
    sources: list[str] = []


class EInvoiceRecord(StrictModel):
    """An e-invoice reference obtained from the scheme's portal or provider."""

    scheme: SchemeCode
    reference: EInvoiceReference
    qr: QrPayload | None = None
