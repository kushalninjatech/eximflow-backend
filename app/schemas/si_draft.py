"""Editable shipping instructions (SHP-13, ADR 0353): master data plus a person's corrections."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from app.core.execution_constants import BlForm, FreightTerms, TransportDocumentType
from app.schemas.common import Decimal4, StrictModel


class SiStatus(StrEnum):
    """`draft`: edited since the last SI document; `drafted`: the current SI document was drafted
    from this version; `sent`: that document was sent."""

    DRAFT = "draft"
    DRAFTED = "drafted"
    SENT = "sent"


# The exact keys of `ShippingInstructionsWrite`, `edited_fields` and `master_values`.
EDITABLE_FIELDS: tuple[str, ...] = (
    "shipper",
    "consignee",
    "notify",
    "also_notify",
    "transport_document_type",
    "bl_form",
    "originals_count",
    "copies_count",
    "freight_terms",
    "freight_payable_at",
    "place_of_receipt",
    "place_of_delivery",
    "shipping_marks",
    "lc_clauses",
    "special_instructions",
)

type SiValue = str | int | None


class ShippingInstructionsWrite(StrictModel):
    """Any subset of the editable fields. A value equal to master data removes the edit; `null`
    clears an optional field. Party texts are the multi-line blocks as printed on the bill of
    lading (name, then address). Content rules (lengths, 0-9 originals) answer
    `422 si_field_invalid {field}`."""

    shipper: str | None = None
    consignee: str | None = None
    notify: str | None = None
    also_notify: str | None = None
    transport_document_type: TransportDocumentType | None = None
    bl_form: BlForm | None = None
    originals_count: int | None = None
    copies_count: int | None = None
    freight_terms: FreightTerms | None = None
    freight_payable_at: str | None = None
    place_of_receipt: str | None = None
    place_of_delivery: str | None = None
    shipping_marks: str | None = None
    lc_clauses: str | None = None
    special_instructions: str | None = None


class SiCargoRow(BaseModel):
    line_id: uuid.UUID
    line_no: int
    description: str
    hs_code: str | None
    marks: str | None
    packages_count: int | None
    package_type: str | None
    net_weight: Decimal4 | None
    gross_weight: Decimal4 | None
    weight_unit: str | None
    volume: Decimal4 | None
    volume_unit: str | None


class SiContainerRow(BaseModel):
    container_id: uuid.UUID
    container_number: str | None
    size_type: str | None
    seal_numbers: list[str]
    packages: int
    gross_weight: Decimal4 | None
    vgm_weight: Decimal4 | None
    weight_unit: str | None


class ShippingInstructionsRead(BaseModel):
    shipment_id: uuid.UUID
    version: int
    status: Literal["draft", "drafted", "sent"]
    shipper: str
    consignee: str
    notify: str | None
    also_notify: str | None
    transport_document_type: TransportDocumentType
    bl_form: BlForm | None
    originals_count: int | None
    copies_count: int | None
    freight_terms: FreightTerms | None
    freight_payable_at: str | None
    booking_number: str | None
    vessel_name: str | None
    voyage_no: str | None
    port_of_loading: str | None
    port_of_discharge: str | None
    place_of_receipt: str | None
    place_of_delivery: str | None
    cargo: list[SiCargoRow]
    containers: list[SiContainerRow]
    shipping_marks: str | None
    lc_number: str | None
    lc_clauses: str | None
    special_instructions: str | None
    # The fields a person corrected, and what master data says for each of them ("reset").
    edited_fields: list[str]
    master_values: dict[str, SiValue]
    document_id: uuid.UUID | None
    drafted_version: int | None
    generated_document_id: uuid.UUID | None
    doc_number: str | None
    sent_message_id: uuid.UUID | None
    sent_at: datetime | None
    updated_at: datetime
