"""Platform insights (#708, ADR 0703, migration 0706).

`ops_workspace_stats` is a **global** table (no `tenant_id`, no RLS): one row per workspace per UTC
day, computed by the nightly collector inside that workspace's tenant transaction and upserted here
in a system session. Operators read it through `/ops/v1/insights`. It holds counts, timestamps,
ids, meter keys and amounts only; never customer content (party names, document numbers, message
text, file names or member names).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ai_credits import CreditState
from app.db.base import Base, enum_check

COST = Numeric(18, 8)


class OpsWorkspaceStat(Base):
    __tablename__ = "ops_workspace_stats"
    __table_args__ = (
        enum_check("credit_state", CreditState),
        CheckConstraint(
            "members >= 0 AND active_members >= 0 AND active_members_7d >= 0 AND ai_events >= 0"
            " AND open_credit_requests >= 0",
            name="counts_not_negative",
        ),
        CheckConstraint(
            "credits_used_day >= 0 AND credits_used_cycle >= 0 AND credits_unfunded_day >= 0"
            " AND credits_unfunded_cycle >= 0 AND cost_usd_mtd >= 0",
            name="amounts_not_negative",
        ),
        Index("ix_ops_workspace_stats_day_workspace", "day", "workspace_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    # UTC day.
    day: Mapped[date] = mapped_column(primary_key=True)
    plan_code: Mapped[str | None] = mapped_column(String(40), default=None)
    members: Mapped[int] = mapped_column(default=0)
    active_members: Mapped[int] = mapped_column(default=0)
    active_members_7d: Mapped[int] = mapped_column(default=0)
    last_active_at: Mapped[datetime | None] = mapped_column(default=None)
    ai_events: Mapped[int] = mapped_column(default=0)
    # {"shipment": 12, "document": 4}: domain events that day by the part of `type` before ".".
    events_by_family: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # {"document_pages_read": {"quantity": "840", "credits": "840", "cost_usd": "1.92"}}, UTC
    # month to date.
    meters_mtd: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    cost_usd_mtd: Mapped[Decimal] = mapped_column(COST, default=Decimal(0))
    credit_state: Mapped[str] = mapped_column(String(16))
    credits_balance: Mapped[Decimal | None] = mapped_column(default=None)
    credits_cycle_credited: Mapped[Decimal | None] = mapped_column(default=None)
    # Credits usage cost (charged + unfunded) that day and this grant cycle.
    credits_used_day: Mapped[Decimal] = mapped_column(default=Decimal(0))
    credits_used_cycle: Mapped[Decimal] = mapped_column(default=Decimal(0))
    # The part of that usage the balance could not cover (the platform ate it).
    credits_unfunded_day: Mapped[Decimal] = mapped_column(default=Decimal(0))
    credits_unfunded_cycle: Mapped[Decimal] = mapped_column(default=Decimal(0))
    open_credit_requests: Mapped[int] = mapped_column(default=0)
    first_party_at: Mapped[datetime | None] = mapped_column(default=None)
    first_shipment_at: Mapped[datetime | None] = mapped_column(default=None)
    first_document_issued_at: Mapped[datetime | None] = mapped_column(default=None)
    first_ai_use_at: Mapped[datetime | None] = mapped_column(default=None)
    first_approval_at: Mapped[datetime | None] = mapped_column(default=None)
    computed_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
