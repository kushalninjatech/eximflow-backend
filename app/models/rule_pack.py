"""Rule packs: versioned document-requirement rules and dependencies, plus suggested rules.

A pack's published versions are immutable (a trigger in migration 0014 refuses changes to them and
to their rules); edits go into the pack's single draft version, which publishing freezes.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.rules_constants import (
    DependencyKind,
    FactStatus,
    RequirementKind,
    RequirementLevel,
    RequirementStage,
    RuleOrigin,
    RulePackStatus,
    RulePackVersionStatus,
    RuleProvider,
    RuleSide,
    RuleSuggestionSource,
    RuleSuggestionStatus,
)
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


class RulePack(
    UUIDPrimaryKeyMixin,
    TenantMixin,
    TimestampMixin,
    AuditMixin,
    ArchiveMixin,
    VersionMixin,
    Base,
):
    __tablename__ = "rule_packs"
    __table_args__ = (
        enum_check("status", RulePackStatus),
        enum_check("origin", RuleOrigin),
        CheckConstraint("code ~ '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,39}$'", name="code_format"),
        Index(
            "uq_rule_packs_tenant_code_live",
            "tenant_id",
            "code",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    # `_global`, a country (KR) or a region (EU, GCC): which lanes the pack speaks for.
    jurisdiction: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(16), default=RulePackStatus.ACTIVE)
    origin: Mapped[str] = mapped_column(String(16), default=RuleOrigin.CUSTOM)
    published_version_no: Mapped[int | None] = mapped_column(default=None)


class RulePackVersion(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, Base):
    __tablename__ = "rule_pack_versions"
    __table_args__ = (
        enum_check("status", RulePackVersionStatus),
        UniqueConstraint("rule_pack_id", "version_no", name="uq_rule_pack_versions_pack_no"),
        # At most one draft per pack.
        Index(
            "uq_rule_pack_versions_one_draft",
            "rule_pack_id",
            unique=True,
            postgresql_where=text("status = 'draft'"),
        ),
        CheckConstraint(
            "(status = 'published') = (published_at IS NOT NULL)", name="published_has_time"
        ),
    )

    rule_pack_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rule_packs.id", ondelete="RESTRICT"), index=True
    )
    version_no: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default=RulePackVersionStatus.DRAFT)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    published_at: Mapped[datetime | None] = mapped_column(default=None)
    published_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class DocRequirementRule(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "doc_requirement_rules"
    __table_args__ = (
        enum_check("side", RuleSide),
        enum_check("provider", RuleProvider),
        enum_check("needed_by_stage", RequirementStage),
        enum_check("level", RequirementLevel),
        UniqueConstraint(
            "rule_pack_version_id", "rule_key", name="uq_doc_requirement_rules_version_key"
        ),
        CheckConstraint("jsonb_typeof(conditions) = 'object'", name="conditions_object"),
        CheckConstraint(
            "lead_time_days IS NULL OR lead_time_days BETWEEN 0 AND 365", name="lead_time_range"
        ),
        # --- #128 destination requirements (ADR 0285)
        enum_check("requirement_kind", RequirementKind),
        enum_check("blocks_stage", RequirementStage, nullable=True),
        enum_check("fact_status", FactStatus, nullable=True),
        CheckConstraint(
            "requirement_kind <> 'document' OR document_type_code IS NOT NULL",
            name="document_has_type",
        ),
        CheckConstraint(
            "jsonb_typeof(statement_documents) = 'array'", name="statement_documents_array"
        ),
    )

    rule_pack_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rule_pack_versions.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(default=0)
    rule_key: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    # NULL for the kinds that aren't documents (#128).
    document_type_code: Mapped[str | None] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(16), default=RuleSide.ANY)
    # RuleConditions (app/rules/requirements.py), validated by the service before every write.
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    provider: Mapped[str] = mapped_column(String(24))
    needed_by_stage: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(16), default=RequirementLevel.MANDATORY)
    lead_time_days: Mapped[int | None] = mapped_column(default=None)
    priority: Mapped[int] = mapped_column(default=100)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    source_citation: Mapped[str | None] = mapped_column(Text, default=None)
    is_active: Mapped[bool] = mapped_column(default=True)
    # --- #128 destination requirements (ADR 0285): references, registrations and statements.
    requirement_kind: Mapped[str] = mapped_column(
        String(16), default=RequirementKind.DOCUMENT, server_default=text("'document'")
    )
    reference_label: Mapped[str | None] = mapped_column(Text, default=None)
    reference_pattern: Mapped[str | None] = mapped_column(Text, default=None)
    registration_type: Mapped[str | None] = mapped_column(Text, default=None)
    statement_text: Mapped[str | None] = mapped_column(Text, default=None)
    statement_documents: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    blocks_stage: Mapped[str | None] = mapped_column(String(16), default=None)
    effective_from: Mapped[date | None] = mapped_column(Date, default=None)
    effective_to: Mapped[date | None] = mapped_column(Date, default=None)
    # The rule's `status` (verified / to_verify) and `verify` note.
    fact_status: Mapped[str | None] = mapped_column(String(16), default=None)
    fact_verify: Mapped[str | None] = mapped_column(Text, default=None)


class DocumentDependency(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "document_dependencies"
    __table_args__ = (
        enum_check("kind", DependencyKind),
        UniqueConstraint(
            "rule_pack_version_id",
            "document_type_code",
            "depends_on_type_code",
            name="uq_document_dependencies_edge",
        ),
        CheckConstraint("document_type_code <> depends_on_type_code", name="not_self"),
    )

    rule_pack_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("rule_pack_versions.id", ondelete="CASCADE"), index=True
    )
    document_type_code: Mapped[str] = mapped_column(String(32))
    depends_on_type_code: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(24), default=DependencyKind.NEEDS_DATA)


class RuleSuggestion(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """A proposed rule with its evidence. Never used until a person accepts it (§11.3)."""

    __tablename__ = "rule_suggestions"
    __table_args__ = (
        enum_check("status", RuleSuggestionStatus),
        enum_check("source", RuleSuggestionSource),
        CheckConstraint("jsonb_typeof(evidence) = 'array'", name="evidence_array"),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1", name="confidence_range"
        ),
        CheckConstraint(
            "(status = 'proposed') = (decided_at IS NULL)", name="decided_when_not_proposed"
        ),
        Index("ix_rule_suggestions_status", "status", "created_at"),
    )

    rule_pack_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("rule_packs.id", ondelete="SET NULL"), default=None
    )
    title: Mapped[str] = mapped_column(String(300))
    # RuleSpec (app/rules/requirements.py).
    proposed_rule: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # [{kind, ref, summary}]: the corrections, documents or messages it was learned from.
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(String(16), default=RuleSuggestionSource.MANUAL)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    status: Mapped[str] = mapped_column(String(16), default=RuleSuggestionStatus.PROPOSED)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_note: Mapped[str | None] = mapped_column(Text, default=None)
    accepted_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("rule_pack_versions.id", ondelete="SET NULL"), default=None
    )
