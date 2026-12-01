"""Required documents of a shipment (ADR 0041) and creating a shipment from a sales order."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, Field

from app.core.constants import Channel
from app.core.rules_constants import Provider, RequirementLevel, RequirementStage
from app.core.shipment_constants import (
    PackingMaterial,
    RequiredDocStatus,
    TransportMode,
)
from app.schemas.common import CountryCode, StrictModel
from app.schemas.shipment import Unlocode


class RequiredDocumentRead(BaseModel):
    document_type_code: str
    name: str
    provider: Provider
    needed_by_stage: RequirementStage
    level: RequirementLevel
    lead_time_days: int | None
    status: RequiredDocStatus
    status_label: str
    current_document_id: uuid.UUID | None
    # Mandatory and needed before customs: must be approved or waived to file the declaration.
    blocks_customs: bool
    waived_reason: str | None
    waived_by: uuid.UUID | None
    waived_at: datetime | None
    # The rules that asked for it, with the conditions that matched (why).
    reasons: list[dict[str, Any]]
    notes: list[str]
    sources: list[str]
    depends_on: list[dict[str, Any]]
    # DOC-12 (ADR 0093): a person added it; who owns it and by when; their note.
    added_manually: bool = False
    owner_user_id: uuid.UUID | None = None
    due_at: datetime | None = None
    # Due and not approved or waived yet.
    overdue: bool = False
    note: str | None = None
    # From the customer's document rules: originals, copies, legalisation, wording, labelling.
    buyer_instructions: dict[str, Any] | None = None


class ShipmentRequirements(BaseModel):
    shipment_id: uuid.UUID
    # "tenant": the workspace's published rule packs; "starter": the starter packs as shipped.
    rules_source: str | None
    computed_at: datetime | None
    documents: list[RequiredDocumentRead]
    counts: dict[RequiredDocStatus, int]
    # Document type codes still holding the shipment in docs (guard docs -> customs).
    outstanding_for_customs: list[str]


class WaiveRequest(StrictModel):
    reason: Annotated[str, Field(min_length=1, max_length=1000)]


class ShipmentFromOrder(StrictModel):
    """What a sales order doesn't say; everything else is copied from it."""

    # Default: the customer's country.
    destination_country: CountryCode | None = None
    origin_country: CountryCode | None = None
    mode: TransportMode = TransportMode.SEA
    pol: Unlocode | None = None
    pod: Unlocode | None = None
    packing_material: PackingMaterial | None = None
    etd: AwareDatetime | None = None
    eta: AwareDatetime | None = None
    owner_user_id: uuid.UUID | None = None
    # Copy the order's lines as cargo lines (quantity, unit, HS code, value).
    copy_lines: bool = True


class CorrectionRequestCreate(StrictModel):
    """Who receives the correction request: a party and its contacts from master data."""

    recipient_party_id: uuid.UUID
    recipient_contact_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=10)]
    channel: Channel = Channel.EMAIL
    # A short note a person adds to the drafted text.
    note: Annotated[str, Field(max_length=1000)] | None = None
