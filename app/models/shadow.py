"""Shadow mode (ADR 0210 §6, ADR 0212): what AI jobs would have done, how it compared with what
people did, and the daily accuracy metrics.

- `shadow_runs` (monthly partitions, append-mostly): one row per job output produced in `shadow`
  mode. It is never shown as a suggestion and never becomes a record, an approval or an outbox
  item. Kept `SHADOW_RETENTION_DAYS` (180).
- `shadow_matches`: one verdict per compared run (per-field scores, critical error). Retention
  deletes it with its run. (No foreign key: a key into a partitioned table becomes one constraint
  per partition, which partition maintenance and `alembic check` would have to know about.)
- `ai_job_metrics_daily`: counts and rates per day, job, action type and recipient class. Counts
  only, no record data; kept as accuracy history.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ids import new_id
from app.core.shadow import MetricKey, ShadowJob, ShadowRunStatus, Verdict
from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin, enum_check


class ShadowRun(TenantMixin, Base):
    __tablename__ = "shadow_runs"
    __table_args__ = (
        enum_check("job", ShadowJob),
        enum_check("status", ShadowRunStatus),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        Index("ix_shadow_runs_id", "id"),
        Index("ix_shadow_runs_pending", "tenant_id", "status", "created_at"),
        Index("ix_shadow_runs_job", "tenant_id", "job", "created_at"),
        Index("ix_shadow_runs_dedupe", "tenant_id", "dedupe_key"),
        Index("ix_shadow_runs_subject", "tenant_id", "subject_type", "subject_id"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(primary_key=True, server_default=func.now())
    job: Mapped[str] = mapped_column(String(40))
    subject_type: Mapped[str] = mapped_column(String(40))
    subject_id: Mapped[uuid.UUID]
    # For proposals: what it would have been (metrics are kept per action and recipient class).
    action_type: Mapped[str | None] = mapped_column(String(40), default=None)
    recipient_class: Mapped[str | None] = mapped_column(String(32), default=None)
    # What the job would have done (typed per job, `app.schemas.shadow`).
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Trusted facts the comparator needs (ids from master data, times), never message text.
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    ai_run_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid()), default=list)
    model: Mapped[str | None] = mapped_column(String(100), default=None)
    prompt_version: Mapped[str | None] = mapped_column(String(64), default=None)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    # One run per job output: a redelivered task finds it and writes nothing.
    dedupe_key: Mapped[str] = mapped_column(String(200))
    # The comparator closes the run at this time if the person has not acted by then.
    observe_until: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(16), default=ShadowRunStatus.PENDING)
    compared_at: Mapped[datetime | None] = mapped_column(default=None)


class ShadowMatch(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "shadow_matches"
    __table_args__ = (
        enum_check("job", ShadowJob),
        enum_check("verdict", Verdict),
        UniqueConstraint("tenant_id", "shadow_run_id", name="uq_shadow_matches_run"),
        CheckConstraint(
            "fields_matched >= 0 AND fields_scored >= fields_matched", name="field_counts"
        ),
        Index("ix_shadow_matches_job_day", "tenant_id", "job", "run_created_at"),
        Index("ix_shadow_matches_critical", "tenant_id", "action_type", "recipient_class", "id"),
    )

    # The run (`shadow_runs.id`, `created_at`): `run_created_at` is also the day its metrics go to.
    shadow_run_id: Mapped[uuid.UUID]
    run_created_at: Mapped[datetime]
    job: Mapped[str] = mapped_column(String(40))
    action_type: Mapped[str | None] = mapped_column(String(40), default=None)
    recipient_class: Mapped[str | None] = mapped_column(String(32), default=None)
    verdict: Mapped[str] = mapped_column(String(20))
    # An error that would have reached a customer or a record unreviewed (ADR 0210 §5.3).
    critical_error: Mapped[bool] = mapped_column(default=False)
    # key -> 1.0 (same as the person's) / 0.0; for jobs that produce fields.
    field_scores: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    fields_scored: Mapped[int] = mapped_column(default=0)
    fields_matched: Mapped[int] = mapped_column(default=0)
    # What the person did (record ids, values) and why the comparator decided as it did.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    human_action_at: Mapped[datetime | None] = mapped_column(default=None)
    # A reviewer's note on the sample (BM-203). It never changes the verdict or the metrics
    # (ADR 0212); re-reviewing overwrites the note and the audit log keeps the earlier ones.
    reviewed_at: Mapped[datetime | None] = mapped_column(default=None)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(default=None)
    review_note: Mapped[str | None] = mapped_column(Text, default=None)


class AIJobMetricDaily(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One metric for one day (UTC, by the run's creation) and job. `action_type` and
    `recipient_class` are '' for the job as a whole."""

    __tablename__ = "ai_job_metrics_daily"
    __table_args__ = (
        enum_check("job", ShadowJob),
        enum_check("metric", MetricKey),
        CheckConstraint("n >= 0 AND successes >= 0 AND successes <= n", name="counts"),
        UniqueConstraint(
            "tenant_id",
            "day",
            "job",
            "action_type",
            "recipient_class",
            "metric",
            name="uq_ai_job_metrics_daily_key",
        ),
        Index("ix_ai_job_metrics_daily_job_day", "tenant_id", "job", "day"),
    )

    day: Mapped[date]
    job: Mapped[str] = mapped_column(String(40))
    action_type: Mapped[str] = mapped_column(String(40), default="")
    recipient_class: Mapped[str] = mapped_column(String(32), default="")
    metric: Mapped[str] = mapped_column(String(40))
    # A count (value = n) or a rate (value = successes / n).
    value: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    n: Mapped[int] = mapped_column(default=0)
    successes: Mapped[int] = mapped_column(default=0)
