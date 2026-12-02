"""The record of a merge of two parties (PTY-09; ADR 0131). The duplicate keeps its row,
archived, with `parties.merged_into_id` pointing at the survivor (the redirect)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin


class PartyMerge(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "party_merges"
    __table_args__ = (
        CheckConstraint("source_party_id <> target_party_id", name="two_parties"),
        Index("uq_party_merges_source", "tenant_id", "source_party_id", unique=True),
        Index("ix_party_merges_target", "tenant_id", "target_party_id"),
    )

    source_party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT")
    )
    target_party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT")
    )
    merged_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    merged_at: Mapped[datetime] = mapped_column()
    # {"<field>": "source" | "target"} as chosen, and what moved: {"<table>.<column>": count}.
    field_choices: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    moved: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    conflicts: Mapped[list[Any]] = mapped_column(JSONB, default=list)
