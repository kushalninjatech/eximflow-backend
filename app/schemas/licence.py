"""Duty-relief licences (ADR 0376, LIC-01 to LIC-03): an authorisation under a pack's relief programme,
its import entitlements (items) and the declaration lines linked to it.

Field names follow the frontend's `Licence` types, adapted to packs: `programme_code` and
`programme_name` (from the pack) replace the India-only `scheme`; `eo_due_on` is the obligation
due date; `eodc_ref` is the closing reference. Values are strings with 4 decimals in the
authorisation's currency; people without `finance:read` get `amounts_visible: false` and null
values (quantities stay visible). Currency, units and pack programme are checked by the service
(422 `licence_currency`, `unit_unknown`, `programme_not_relief`).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.models.relief import ReliefLinkKind, ReliefLinkSource, ReliefStatus
from app.schemas.common import Decimal4, DecimalIn, StrictModel
from app.schemas.money import Notes

__all__ = [
    "LicenceCreate",
    "LicenceDeclarationLink",
    "LicenceDue",
    "LicenceDueKind",
    "LicenceItemIn",
    "LicenceItemRead",
    "LicenceLinkCreate",
    "LicenceLinkRead",
    "LicenceRead",
    "LicenceTransition",
    "LicenceTransitionTo",
    "LicenceUpdate",
    "ReliefLinkKind",
    "ReliefLinkSource",
    "ReliefStatus",
]

Value = Annotated[DecimalIn, Field(ge=0, max_digits=18, decimal_places=4)]
Quantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]
Number = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
DocumentRef = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Code = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=48)
]
PackCode = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=2, max_length=8)
]
# Upper-cased here; whether it is an ISO 4217 code / a UN/ECE Rec 20 unit is the service's 422.
CurrencyIn = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=8)
]
UnitIn = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=8)
]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
HsCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=16)]


class LicenceItemIn(StrictModel):
    """An import entitlement: what may come in under the authorisation."""

    description: Description
    # The HS code (or the national tariff code, up to 16 characters).
    hs_code: HsCode | None = None
    unit: UnitIn
    # Null for value-only entitlements.
    allowed_quantity: Quantity | None = None
    allowed_value: Value


class LicenceCreate(StrictModel):
    number: Number
    # Defaults to the workspace's home pack.
    pack_code: PackCode | None = None
    # A programme of the pack with `kind=relief` (IN: ADVANCE_AUTHORISATION, EPCG; EU:
    # INWARD_PROCESSING; MX: IMMEX ...).
    programme_code: Code
    issued_on: date
    import_valid_until: date
    eo_due_on: date
    currency: CurrencyIn
    duty_saved: Value
    eo_required_value: Value
    items: list[LicenceItemIn] = Field(min_length=1, max_length=200)
    notes: Notes | None = None


class LicenceUpdate(StrictModel):
    """PATCH: only the fields sent change. `items` replaces the list, only while no link names an
    item (409 `licence_items_in_use`)."""

    issued_on: date | None = None
    import_valid_until: date | None = None
    eo_due_on: date | None = None
    duty_saved: Value | None = None
    eo_required_value: Value | None = None
    notes: Notes | None = None
    items: list[LicenceItemIn] | None = Field(default=None, min_length=1, max_length=200)


class LicenceLinkCreate(StrictModel):
    """A bill of entry / import declaration line (`import`, debits `item_id`) or an export
    declaration line (`export`, discharges the obligation)."""

    kind: ReliefLinkKind
    document_ref: DocumentRef
    document_date: date
    line_no: int = Field(ge=1, le=99999)
    item_id: uuid.UUID | None = None
    quantity: Quantity | None = None
    # Defaults to the item's unit; converted to it (422 `unit_not_convertible`).
    unit: UnitIn | None = None
    # In the authorisation's currency.
    value: Value
    customs_declaration_id: uuid.UUID | None = None


class LicenceTransitionTo(StrEnum):
    CLOSURE_APPLIED = "closure_applied"
    CLOSED = "closed"


class LicenceTransition(StrictModel):
    """Record the closing application, then the authority's closing (a person files; we record).
    `reference` is the authority's (India: the EODC application / EODC number)."""

    to: LicenceTransitionTo
    reference: Number
    on: date


class LicenceDeclarationLink(StrictModel):
    """Link lines of a final customs declaration recorded in EximFlow. An export declaration's
    lines discharge the obligation; an import declaration's lines debit `item_id` (required then).
    `line_nos` null links every line."""

    customs_declaration_id: uuid.UUID
    line_nos: list[Annotated[int, Field(ge=1, le=99999)]] | None = Field(
        default=None, min_length=1, max_length=500
    )
    item_id: uuid.UUID | None = None


class LicenceDueKind(StrEnum):
    IMPORT_VALIDITY = "import_validity"
    OBLIGATION_DUE = "obligation_due"
    CLOSING_DUE = "closing_due"


class LicenceDue(BaseModel):
    """The nearest date still open, for the compliance calendar."""

    kind: LicenceDueKind
    on: date


class LicenceItemRead(BaseModel):
    id: uuid.UUID
    line_no: int
    description: str
    hs_code: str | None
    unit: str
    allowed_quantity: Decimal4 | None
    allowed_value: Decimal4 | None
    # Derived from the import links (in the item's unit / the authorisation's currency).
    used_quantity: Decimal4
    used_value: Decimal4 | None
    # `over_entitlement` when the imports went past the allowed quantity or value.
    warnings: list[str]


class LicenceLinkRead(BaseModel):
    id: uuid.UUID
    kind: ReliefLinkKind
    source: ReliefLinkSource
    claim_id: uuid.UUID | None
    customs_declaration_id: uuid.UUID | None
    document_ref: str
    document_date: date
    # 0 for a claim link: it covers the whole declaration.
    line_no: int
    item_id: uuid.UUID | None
    quantity: Decimal4 | None
    unit: str | None
    value: Decimal4 | None
    created_at: datetime


class LicenceRead(BaseModel):
    id: uuid.UUID
    number: str
    pack_code: str
    programme_code: str
    programme_name: str
    # What the pack calls the authorisation ("Advance Authorisation number").
    authorisation_label: str | None
    issued_on: date
    import_valid_until: date
    eo_due_on: date
    # The date the closing application is due, when the pack states one as a parameter.
    closing_due_on: date | None
    # The nearest open date and its kind (null when nothing is open).
    next_due: LicenceDue | None
    currency: str
    duty_saved: Decimal4 | None
    eo_required_value: Decimal4 | None
    # Σ export links.
    eo_fulfilled_value: Decimal4 | None
    items: list[LicenceItemRead]
    links: list[LicenceLinkRead]
    status: ReliefStatus
    status_label: str
    # The closing reference (India: the EODC number) and its date. While `closure_applied`, they
    # are the application's reference and date; `closed` replaces them with the authority's.
    eodc_ref: str | None
    closed_on: date | None
    notes: str | None
    # Codes: `over_entitlement`, `claim_value_missing`, `link_item_missing`.
    warnings: list[str]
    amounts_visible: bool
    version: int
    created_at: datetime
    updated_at: datetime
