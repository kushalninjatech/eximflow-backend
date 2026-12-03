"""Required documents of a shipment (ADR 0041) and creating a shipment from a sales order."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, Field

from app.core.constants import Channel
from app.core.rules_constants import (
    FactStatus,
    Provider,
    RequirementKind,
    RequirementLevel,
    RequirementStage,
)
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
    # --- #128 destination requirements (ADR 0285). `document_type_code` of the other kinds is
    # derived (REF_<LABEL>, REG_<TYPE>, STMT_<RULE_KEY>) and keys the row in the routes.
    requirement_kind: RequirementKind = RequirementKind.DOCUMENT
    # A reference: what to record, its expected format, and what was recorded when.
    reference_label: str | None = None
    reference_pattern: str | None = None
    reference_value: str | None = None
    reference_recorded_at: datetime | None = None
    # A registration the provider must hold (a registration type code).
    registration_type: str | None = None
    # A statement printed on the listed document types.
    statement_text: str | None = None
    statement_documents: list[str] = []
    # The checkpoint the shipment can't pass while this is open, and whether it holds it now.
    blocks_stage: RequirementStage | None = None
    holds_shipment: bool = False
    # Whether the rule's facts were checked against the source, and what is left to verify.
    fact_status: FactStatus | None = None
    fact_verify: str | None = None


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


# --- #128 destination requirements (ADR 0285)
class ReferenceRequest(StrictModel):
    """The reference a destination requirement asks for (EG ACID number, EUDR statement no.)."""

    value: Annotated[str, Field(min_length=1, max_length=120)]


# --- end #128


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
