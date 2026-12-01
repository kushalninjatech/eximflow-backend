"""Semantic memory (BUILD_PROMPT §11.1-11.2, ADR 0060).

Every item carries provenance (where it was learned), confidence, scope, validity dates and status.
Only `confirmed` items are ever used: retrieval filters on status in Qdrant AND re-checks it in
Postgres, which stays the source of truth (the vector point is rebuilt from this row).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Index, Numeric, String, Text, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.purser_constants import MemoryKind, MemoryScope, MemorySource, MemoryStatus
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class MemoryItem(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    __tablename__ = "memory_items"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedupe_key"),
        enum_check("scope", MemoryScope),
        enum_check("kind", MemoryKind),
        enum_check("status", MemoryStatus),
        enum_check("source", MemorySource),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint("jsonb_typeof(provenance) = 'array'", name="provenance_array"),
        CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from", name="validity"
        ),
        CheckConstraint(
            "(scope IN ('party', 'product', 'user')) = (scope_id IS NOT NULL)",
            name="scope_id_matches_scope",
        ),
        CheckConstraint("(scope = 'lane') = (scope_key IS NOT NULL)", name="lane_has_key"),
        CheckConstraint(
            "(status = 'confirmed') = (confirmed_at IS NOT NULL)", name="confirmed_when_confirmed"
        ),
        Index("ix_memory_items_scope", "tenant_id", "scope", "scope_id", "status"),
        Index("ix_memory_items_status", "tenant_id", "status", "created_at"),
    )

    scope: Mapped[str] = mapped_column(String(16))
    scope_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    scope_key: Mapped[str | None] = mapped_column(String(64), default=None)
    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    # Machine-usable form, e.g. {"field": "notify_party", "value": "<party id>"}.
    structured: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default=MemoryStatus.PROPOSED)
    source: Mapped[str] = mapped_column(String(16))
    # [{"kind": "approval_edit" | "purser_conversation" | ..., "ref": "<id>", "summary", "at"}]
    provenance: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    valid_from: Mapped[datetime | None] = mapped_column(default=None)
    valid_to: Mapped[datetime | None] = mapped_column(default=None)
    qdrant_point_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    indexed_at: Mapped[datetime | None] = mapped_column(default=None)
    # Learned patterns carry one, so the same pattern is proposed once.
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)
    # The approval that asks a person to confirm it (Purser proposals).
    approval_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    confirmed_at: Mapped[datetime | None] = mapped_column(default=None)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_note: Mapped[str | None] = mapped_column(Text, default=None)
    # Consolidation: merged into another item, or contradicting confirmed items (ask a person).
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    conflicts_with_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), default=list)
    needs_review: Mapped[bool] = mapped_column(default=False)
