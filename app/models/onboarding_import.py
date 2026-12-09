"""AI onboarding import (ADR 0724): a batch of a new customer's old documents and exports, its
files, and the records proposed from them. Nothing is created until a person accepts a proposal.

Bank proposals (`kind = 'company_bank_account'`) keep `values`, `edits` and `evidence` encrypted at
rest (ADR 0067, `app.db.field_encryption`); never query those columns by value.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.onboarding_constants import (
    FileStatus,
    OnboardingImportStatus,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
    SourceKind,
)
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)

# Costs of model calls are tracked to the micro-dollar (as `ai_runs`).
_COST = Numeric(18, 6)


def _tenant_fk() -> Mapped[uuid.UUID]:
    """`tenant_id` with a key to `tenants` (the rows go with their workspace)."""
    return mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)


class OnboardingImport(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base
):
    """One batch: workspace-level (not entity-scoped), with its own AI budget."""

    __tablename__ = "onboarding_imports"
    __table_args__ = (
        enum_check("status", OnboardingImportStatus),
        CheckConstraint("budget_usd >= 0", name="budget_usd_non_negative"),
        CheckConstraint("cost_usd >= 0", name="cost_usd_non_negative"),
        Index("ix_onboarding_imports_tenant_created", "tenant_id", "created_at"),
    )

    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    name: Mapped[str | None] = mapped_column(String(200), default=None)
    status: Mapped[str] = mapped_column(
        String(16), default=OnboardingImportStatus.OPEN, server_default="open"
    )
    # The workspace's country when the batch was created (packs validate tax ids by it).
    home_country: Mapped[str] = mapped_column(String(2))
    # Copied from `Settings.onboarding_batch_budget_usd` at creation.
    budget_usd: Mapped[Decimal]
    cost_usd: Mapped[Decimal] = mapped_column(_COST, default=Decimal(0), server_default="0")
    # Filled by consolidation (#689): ports, Incoterms, currencies seen.
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    closed_at: Mapped[datetime | None] = mapped_column(default=None)
    last_consolidated_at: Mapped[datetime | None] = mapped_column(default=None)


class OnboardingImportFile(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "onboarding_import_files"
    __table_args__ = (
        UniqueConstraint("onboarding_import_id", "file_sha256"),
        enum_check("source_kind", SourceKind),
        enum_check("status", FileStatus),
        CheckConstraint("size_bytes > 0", name="size_bytes_positive"),
        Index("ix_onboarding_import_files_batch_status", "onboarding_import_id", "status"),
    )

    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    onboarding_import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("onboarding_imports.id", ondelete="CASCADE")
    )
    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    file_sha256: Mapped[str] = mapped_column(String(64))
    file_key: Mapped[str] = mapped_column(String(400))
    source_kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(
        String(16), default=FileStatus.QUEUED, server_default="queued"
    )
    # A `FileReason` value when the file needs a person or failed.
    reason: Mapped[str | None] = mapped_column(String(48), default=None)
    doc_type: Mapped[str | None] = mapped_column(String(32), default=None)
    # `FileFacts.as_json()`: what the document says about itself.
    facts: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict, server_default="{}")
    page_count: Mapped[int | None] = mapped_column(default=None)
    proposals_count: Mapped[int] = mapped_column(default=0, server_default="0")
    # Spreadsheets become a normal import (IMX-02, ADR 0106).
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("imports.id", ondelete="SET NULL"), default=None
    )
    ai_run_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(Uuid()), default=list, server_default="{}"
    )
    cost_usd: Mapped[Decimal] = mapped_column(_COST, default=Decimal(0), server_default="0")
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    read_at: Mapped[datetime | None] = mapped_column(default=None)
    created_by: Mapped[uuid.UUID | None] = mapped_column(default=None)


class OnboardingProposal(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """A record proposed from the batch's files. `values` keys come from
    `PROPOSAL_FIELDS[kind]`; a person's changes go to `edits` (`""` clears a value)."""

    __tablename__ = "onboarding_proposals"
    __table_args__ = (
        enum_check("kind", ProposalKind),
        enum_check("status", ProposalStatus),
        enum_check("source", ProposalSource),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_range",
        ),
        CheckConstraint("occurrences >= 1", name="occurrences_positive"),
        Index(
            "ix_onboarding_proposals_batch_status_kind", "onboarding_import_id", "status", "kind"
        ),
        Index(
            "ix_onboarding_proposals_batch_kind_group", "onboarding_import_id", "kind", "group_key"
        ),
    )

    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    onboarding_import_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("onboarding_imports.id", ondelete="CASCADE")
    )
    # Raw rows: the file they were read from.
    file_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("onboarding_import_files.id", ondelete="SET NULL"), default=None
    )
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(
        String(16), default=ProposalStatus.RAW, server_default="raw"
    )
    source: Mapped[str] = mapped_column(String(16))
    # Encrypted (one JSON string) for bank rows.
    values: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict, server_default="{}")
    edits: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict, server_default="{}")
    # [{"file_id", "page", "field", "quote"}]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    field_confidence: Mapped[dict[str, float]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    # The lowest of `field_confidence`; null when there is none (Tally and rules rows).
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), default=None)
    # [{"field", "code", "message"}]
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    group_key: Mapped[str | None] = mapped_column(String(300), default=None)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("onboarding_proposals.id", ondelete="SET NULL"), default=None
    )
    occurrences: Mapped[int] = mapped_column(default=1, server_default="1")
    duplicate_of_type: Mapped[str | None] = mapped_column(String(32), default=None)
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    duplicate_reason: Mapped[str | None] = mapped_column(String(200), default=None)
    created_record_type: Mapped[str | None] = mapped_column(String(32), default=None)
    created_record_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    edited_fields: Mapped[list[str]] = mapped_column(
        ARRAY(Text()), default=list, server_default="{}"
    )
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
