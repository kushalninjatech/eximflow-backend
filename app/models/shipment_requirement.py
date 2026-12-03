"""Required documents of a shipment, materialised from the rule-pack engine (ADR 0041).

Part of the shipment aggregate: only `ShipmentCoordinator` writes it. Rows are recomputed
deterministically whenever the shipment facts the rules read change (destination, payment,
Incoterm, mode, cargo). A document that is no longer required is kept with `is_required = false`
(its waiver and history stay), and comes back as it was if the facts flip back.

A person can add a document the rules don't ask for (`added_manually`, ADR 0093): it stays required
whatever the rules say. Every row can carry an owner, a due date and a note (DOC-12), and the
buyer's instructions (originals/copies, wording, legalisation, labelling) when a per-buyer rule
asked for it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.rules_constants import (
    FactStatus,
    Provider,
    RequirementKind,
    RequirementLevel,
    RequirementStage,
)
from app.core.shipment_constants import RequiredDocStatus
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class ShipmentDocRequirement(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "shipment_doc_requirements"
    __table_args__ = (
        UniqueConstraint("tenant_id", "shipment_id", "document_type_code"),
        enum_check("status", RequiredDocStatus),
        enum_check("level", RequirementLevel),
        enum_check("needed_by_stage", RequirementStage),
        enum_check("provider", Provider),
        CheckConstraint(
            "rules_source IN ('tenant', 'starter', 'manual')", name="rules_source_valid"
        ),
        CheckConstraint(
            "(status = 'waived') = (waived_reason IS NOT NULL)", name="waived_has_reason"
        ),
        Index("ix_shipment_doc_requirements_shipment", "shipment_id", "is_required"),
        # --- #128 destination requirements (ADR 0285)
        enum_check("requirement_kind", RequirementKind),
        enum_check("blocks_stage", RequirementStage, nullable=True),
        enum_check("fact_status", FactStatus, nullable=True),
        CheckConstraint(
            "jsonb_typeof(statement_documents) = 'array'", name="statement_documents_array"
        ),
    )

    # RESTRICT: requirements are part of the shipment's history (never cascaded away).
    shipment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"))
    # No foreign key to `document_types`: rule packs name pack-specific types (ENS, ISF...)
    # beyond the global registry (ADR 0041).
    document_type_code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(24))
    needed_by_stage: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(16))
    lead_time_days: Mapped[int | None] = mapped_column(default=None)
    # Why: the rules that fired ([{pack, version_no, rule_key, rule_name, conditions[]}]).
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    notes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    sources: Mapped[list[str]] = mapped_column(JSONB, default=list)
    depends_on: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    rules_source: Mapped[str] = mapped_column(String(16))
    # False when the facts changed and the rules no longer ask for it (kept for history).
    is_required: Mapped[bool] = mapped_column(default=True)
    status: Mapped[str] = mapped_column(String(16), default=RequiredDocStatus.MISSING)
    # The document whose status this row reflects (the best current one of that type).
    current_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    waived_reason: Mapped[str | None] = mapped_column(Text, default=None)
    waived_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), default=None
    )
    waived_at: Mapped[datetime | None] = mapped_column(default=None)
    computed_at: Mapped[datetime]
    # A person asked for it (DOC-12): required even when no rule asks for it.
    added_manually: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    # From the customer's document rules (ADR 0093): originals, copies, legalisation, wording,
    # labelling, the rule's id.
    buyer_instructions: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # --- #128 destination requirements (ADR 0285). The row key (`document_type_code`) of the other
    # kinds is derived: REF_<LABEL>, REG_<REGISTRATION_TYPE>, STMT_<RULE_KEY>. Copied from the rule
    # that leads, like the columns above; `reference_value` is what a person recorded.
    requirement_kind: Mapped[str] = mapped_column(
        String(16), default=RequirementKind.DOCUMENT, server_default=text("'document'")
    )
    reference_label: Mapped[str | None] = mapped_column(Text, default=None)
    reference_pattern: Mapped[str | None] = mapped_column(Text, default=None)
    reference_value: Mapped[str | None] = mapped_column(Text, default=None)
    reference_recorded_at: Mapped[datetime | None] = mapped_column(default=None)
    registration_type: Mapped[str | None] = mapped_column(Text, default=None)
    statement_text: Mapped[str | None] = mapped_column(Text, default=None)
    statement_documents: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    blocks_stage: Mapped[str | None] = mapped_column(String(16), default=None)
    fact_status: Mapped[str | None] = mapped_column(String(16), default=None)
    fact_verify: Mapped[str | None] = mapped_column(Text, default=None)
