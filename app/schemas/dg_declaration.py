"""The dangerous goods declaration of a shipment (SHP-20, ADR 0352): the products' current DG data
with what a person adds for the declaration (IMDG Code 5.4.1) and the container packing
certificate (5.4.2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.schemas.common import Decimal4, DecimalIn, StrictModel


class DgDeclarationStatus(StrEnum):
    """`draft`: being filled in, or changed since the last DGD; `final`: the current DGD was
    generated from it. Mirrors the CHECK on `dg_declarations.status`."""

    DRAFT = "draft"
    FINAL = "final"


# One printed line: no control characters (a tab or new line breaks the form's boxes).
_ONE_LINE = r"^[^\x00-\x1f\x7f]*$"
Line120 = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=120, pattern=_ONE_LINE)
]
Line200 = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=200, pattern=_ONE_LINE)
]
# A telephone number as people write it: digits with an optional +, spaces, dashes, brackets.
Phone = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9][0-9 ()\-]{4,30}$")
]
MultiLine = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
NetQuantity = Annotated[DecimalIn, Field(gt=0, max_digits=18, decimal_places=4)]

# The header fields a person writes, in the order `missing` and the audit list them.
HEADER_FIELDS: tuple[str, ...] = (
    "emergency_contact_name",
    "emergency_contact_phone",
    "signatory_name",
    "signatory_position",
    "place_of_signing",
    "packing_certificate_name",
    "additional_information",
)
# The per-line fields a person writes.
LINE_FIELDS: tuple[str, ...] = (
    "technical_name",
    "limited_quantity",
    "net_quantity",
    "net_quantity_unit",
)


class DgDeclarationLineWrite(StrictModel):
    """What a person sets for one DG line; a field left out keeps its value, `null` clears it."""

    line_id: uuid.UUID
    technical_name: Line200 | None = None
    limited_quantity: bool | None = None
    net_quantity: NetQuantity | None = None
    # A UN/ECE Rec 20 code (or a common alias) of a mass or volume.
    net_quantity_unit: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None
    ) = None


class DgDeclarationWrite(StrictModel):
    """Any subset of the header fields and line details. A field left out keeps its value; `null`
    (or a blank text) clears it. A final declaration needs `revision_reason` (at least 5
    characters) and returns to `draft`."""

    emergency_contact_name: Line120 | None = None
    emergency_contact_phone: Phone | None = None
    signatory_name: Line120 | None = None
    signatory_position: Line120 | None = None
    place_of_signing: Line120 | None = None
    packing_certificate_name: Line120 | None = None
    additional_information: MultiLine | None = None
    lines: Annotated[list[DgDeclarationLineWrite], Field(max_length=500)] | None = None
    revision_reason: Annotated[str, StringConstraints(max_length=500)] | None = None

    @field_validator("lines")
    @classmethod
    def _one_entry_per_line(
        cls, value: list[DgDeclarationLineWrite] | None
    ) -> list[DgDeclarationLineWrite] | None:
        if value is not None and len({line.line_id for line in value}) != len(value):
            raise ValueError("Name each line once.")
        return value


class DgDeclarationLine(BaseModel):
    """One DG line: the product's current DG data (read fresh), the shipment line's packages and
    weight, the containers holding it, and what a person added."""

    line_id: uuid.UUID
    line_no: int
    product_id: uuid.UUID
    un_number: str
    proper_shipping_name: str
    technical_name: str | None
    imdg_class: str
    subsidiary_risks: list[str]
    packing_group: str | None
    flash_point_c: Decimal4 | None
    ems: str | None
    marine_pollutant: bool
    limited_quantity: bool
    packages_count: int | None
    package_type: str | None
    net_quantity: Decimal4 | None
    net_quantity_unit: str | None
    gross_weight_kg: Decimal4 | None
    container_ids: list[uuid.UUID]


class DgDeclarationRead(BaseModel):
    shipment_id: uuid.UUID
    version: int
    status: DgDeclarationStatus
    lines: list[DgDeclarationLine]
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    signatory_name: str | None
    signatory_position: str | None
    place_of_signing: str | None
    signed_at: datetime | None
    packing_certificate_name: str | None
    additional_information: str | None
    document_id: uuid.UUID | None
    generated_document_id: uuid.UUID | None
    doc_number: str | None
    # Reserved for the approval of a signed declaration (digital signing is a later ticket).
    approval_id: uuid.UUID | None = None
    finalized_at: datetime | None
    updated_at: datetime
    # What must still be filled in before a DGD can be generated: header field names, and
    # `lines.<line_no>.technical_name` for an n.o.s. line without its technical name.
    missing: list[str]


def plain_decimal(value: Decimal) -> str:
    """How a net quantity is stored in `line_details` (exact, no exponent)."""
    return format(value.normalize(), "f")
