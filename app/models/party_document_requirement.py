"""Per-buyer document rules (PTY-03f, PTY-08; ADR 0093): which documents a customer wants, how many
originals and copies, the wording, legalisation and labelling. They feed the rule-pack engine as a
`buyer` pack for that customer's shipments. Archived, never deleted (ADR 0074)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.execution_constants import Legalisation
from app.core.rules_constants import RequirementLevel, RequirementStage, RuleProvider
from app.db.base import (
    ArchiveMixin,
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class PartyDocumentRequirement(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "party_document_requirements"
    __table_args__ = (
        enum_check("level", RequirementLevel),
        enum_check("needed_by_stage", RequirementStage),
        enum_check("provider", RuleProvider),
        enum_check("legalisation", Legalisation, nullable=True),
        CheckConstraint(
            "document_type_code ~ '^[A-Z][A-Z0-9_]{1,31}$'", name="document_type_code_format"
        ),
        CheckConstraint("originals IS NULL OR originals >= 0", name="originals_not_negative"),
        CheckConstraint("copies IS NULL OR copies >= 0", name="copies_not_negative"),
        CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days BETWEEN 0 AND 365", name="lead_time_range"
        ),
        # One live rule per document type and buyer.
        Index(
            "uq_party_document_requirements_live",
            "party_id",
            "document_type_code",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), index=True
    )
    document_type_code: Mapped[str] = mapped_column(String(32))
    # Display name when it isn't in the document type registry (else the registry's name).
    name: Mapped[str | None] = mapped_column(String(200), default=None)
    level: Mapped[str] = mapped_column(String(16), default=RequirementLevel.MANDATORY)
    needed_by_stage: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(24), default=RuleProvider.SELLER)
    lead_time_days: Mapped[int | None] = mapped_column(default=None)
    originals: Mapped[int | None] = mapped_column(default=None)
    copies: Mapped[int | None] = mapped_column(default=None)
    legalisation: Mapped[str | None] = mapped_column(String(24), default=None)
    # Exact clauses the buyer wants printed (e.g. "Freight prepaid", the LC number).
    wording: Mapped[str | None] = mapped_column(Text, default=None)
    labelling: Mapped[str | None] = mapped_column(Text, default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # Rule-pack conditions (`RuleConditions`, ADR 0032): empty means every shipment of the buyer.
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    is_active: Mapped[bool] = mapped_column(default=True)
