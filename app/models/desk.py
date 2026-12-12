"""Desk cases, their links and turns (ADR 0210 §4, ADR 0211).

A case is the durable state of one desk on one record: its open items as last planned, when it
next wakes and its budget. A turn is one short run of the desk, appended to `desk_turns` (monthly
partitions) and never changed afterwards. No model context lives anywhere: every turn re-plans
from Postgres. A case belongs to the legal entity of its record (ADR 0130), so members limited to
some entities see only those entities' cases.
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
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.desk_constants import (
    DEFAULT_CASE_BUDGET_USD,
    DeskCaseStatus,
    DeskKey,
    DeskLinkRole,
    SelectionSource,
    TurnStatus,
    TurnTrigger,
)
from app.core.ids import new_id
from app.core.subjects import SubjectType
from app.db.base import (
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)
from app.db.entities import EntityScopedMixin

COST = Numeric(18, 8)
# Subject types of linked records: any record kind that writes domain events.
SUBJECT_TYPE_FORMAT = "subject_type ~ '^[a-z][a-z_]{1,39}$'"


class DeskCase(
    EntityScopedMixin, UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, VersionMixin, Base
):
    __tablename__ = "desk_cases"
    __table_args__ = (
        # One case per desk and record.
        UniqueConstraint("tenant_id", "desk", "subject_type", "subject_id"),
        enum_check("desk", DeskKey),
        enum_check("subject_type", SubjectType),
        enum_check("status", DeskCaseStatus),
        enum_check("last_turn_status", TurnStatus, nullable=True),
        CheckConstraint("budget_usd_month >= 0", name="budget_not_negative"),
        CheckConstraint("turn_count >= 0", name="turn_count_not_negative"),
        CheckConstraint("(status = 'paused') = (paused_at IS NOT NULL)", name="paused_has_time"),
        Index("ix_desk_cases_subject", "tenant_id", "subject_type", "subject_id"),
        Index("ix_desk_cases_status", "tenant_id", "status", "updated_at"),
    )

    desk: Mapped[str] = mapped_column(String(24))
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(String(16), default=DeskCaseStatus.ACTIVE)
    # The open items of the last turn that planned (the "Next steps" a person sees).
    open_items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Steps a turn's plan no longer contains, newest first (`done_at`, `done_turn_id` added;
    # at most MAX_DONE_ITEMS; written only by the runtime, ADR 0451).
    done_items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # The earliest deadline or deferral: a `desk.wake` timer is pending for it.
    next_wake_at: Mapped[datetime | None] = mapped_column(default=None)
    last_turn_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    last_turn_at: Mapped[datetime | None] = mapped_column(default=None)
    last_turn_status: Mapped[str | None] = mapped_column(String(16), default=None)
    turn_count: Mapped[int] = mapped_column(default=0, server_default="0")
    # Selector spend allowed per calendar month; over it the desk keeps working in default
    # order without calling a model (ADR 0210 §4.5).
    budget_usd_month: Mapped[Decimal] = mapped_column(
        default=DEFAULT_CASE_BUDGET_USD, server_default=text(str(DEFAULT_CASE_BUDGET_USD))
    )
    paused_at: Mapped[datetime | None] = mapped_column(default=None)
    paused_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    pause_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    closed_at: Mapped[datetime | None] = mapped_column(default=None)


class DeskCaseLink(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """A record whose changes wake the case (its own record included)."""

    __tablename__ = "desk_case_links"
    __table_args__ = (
        UniqueConstraint("case_id", "subject_type", "subject_id"),
        CheckConstraint(SUBJECT_TYPE_FORMAT, name="subject_type_format"),
        enum_check("role", DeskLinkRole),
        Index("ix_desk_case_links_subject", "tenant_id", "subject_type", "subject_id"),
    )

    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("desk_cases.id", ondelete="CASCADE"))
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    role: Mapped[str] = mapped_column(String(16), default=DeskLinkRole.LINKED)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class DeskTurn(TenantMixin, Base):
    """One turn, written once when it ends (append-only, partitioned by month like `ai_runs`)."""

    __tablename__ = "desk_turns"
    __table_args__ = (
        enum_check("desk", DeskKey),
        enum_check("trigger", TurnTrigger),
        enum_check("status", TurnStatus),
        enum_check("selection_source", SelectionSource),
        CheckConstraint("seq >= 1", name="seq_positive"),
        CheckConstraint("cost_usd >= 0", name="cost_not_negative"),
        Index("ix_desk_turns_case", "case_id", "created_at"),
        Index("ix_desk_turns_id", "id"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(primary_key=True, server_default=func.now())
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("desk_cases.id", ondelete="CASCADE"))
    desk: Mapped[str] = mapped_column(String(24))
    # 1, 2, 3 ... per case.
    seq: Mapped[int]
    trigger: Mapped[str] = mapped_column(String(16))
    # What woke it: event id and type, timer id, the person, or the stale turn it re-plans.
    trigger_ref: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16))
    status_reason: Mapped[str | None] = mapped_column(String(64), default=None)
    # SHA-256 of the snapshot's facts and record versions, and the versions themselves.
    snapshot_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    record_versions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    selection: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    selection_source: Mapped[str] = mapped_column(String(16), default=SelectionSource.NONE)
    results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    ai_run_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    cost_usd: Mapped[Decimal] = mapped_column(COST, default=Decimal(0))
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime]
