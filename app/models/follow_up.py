"""Follow-ups: open chases for something we are waiting on, and each step taken (ADR 0054).

A follow-up is created by a trigger (a cut-off reminder, a commitment found by intake, a required
document that hasn't arrived) and climbs the escalation ladder until the item arrives, a person
stops it, or the ladder ends. Every reminder it drafts goes through Approvals.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.approval_constants import ApprovalRoute
from app.core.compose_constants import (
    EscalationStep,
    FollowUpKind,
    FollowUpStatus,
    FollowUpStepOutcome,
    Tone,
)
from app.core.constants import Channel
from app.db.base import (
    AuditMixin,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    VersionMixin,
    enum_check,
)


class FollowUp(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, VersionMixin, Base):
    __tablename__ = "follow_ups"
    __table_args__ = (
        enum_check("kind", FollowUpKind),
        enum_check("status", FollowUpStatus),
        enum_check("next_step", EscalationStep, nullable=True),
        CheckConstraint("steps_taken >= 0", name="steps_taken_not_negative"),
        CheckConstraint(
            "status <> 'snoozed' OR snoozed_until IS NOT NULL", name="snooze_has_until"
        ),
        # One chase per thing we wait for; a trigger firing again finds the same row.
        Index("uq_follow_ups_dedupe_key", "tenant_id", "dedupe_key", unique=True),
        Index("ix_follow_ups_status_due", "tenant_id", "status", "next_due_at"),
        Index("ix_follow_ups_shipment", "tenant_id", "shipment_id"),
    )

    kind: Mapped[str] = mapped_column(String(24))
    dedupe_key: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    # The thing awaited: "SI", "VGM", a document type code, or a commitment's short label.
    item: Mapped[str] = mapped_column(String(120))
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), default=None
    )
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # Who we chase. Always master data, never text from a message (CLAUDE.md rule 3).
    party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="SET NULL"), default=None
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    # When the awaited thing is due (cut-off time, promised date).
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(16), default=FollowUpStatus.OPEN)
    steps_taken: Mapped[int] = mapped_column(default=0)
    next_step: Mapped[str | None] = mapped_column(String(16), default=EscalationStep.REMINDER)
    next_due_at: Mapped[datetime | None] = mapped_column(default=None)
    snoozed_until: Mapped[datetime | None] = mapped_column(default=None)
    last_step_at: Mapped[datetime | None] = mapped_column(default=None)
    last_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", ondelete="SET NULL"), default=None
    )
    stop_reason: Mapped[str | None] = mapped_column(String(500), default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(default=None)


class FollowUpStepRecord(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One run of the workflow on a follow-up: what it chose and what came of it."""

    __tablename__ = "follow_up_steps"
    __table_args__ = (
        enum_check("step", EscalationStep),
        enum_check("outcome", FollowUpStepOutcome),
        enum_check("tone", Tone, nullable=True),
        enum_check("channel", Channel, nullable=True),
        enum_check("route", ApprovalRoute, nullable=True),
        CheckConstraint("step_no >= 1", name="step_no_positive"),
        Index("uq_follow_up_steps_no", "follow_up_id", "step_no", unique=True),
    )

    follow_up_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("follow_ups.id", ondelete="CASCADE"), index=True
    )
    step_no: Mapped[int]
    step: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str] = mapped_column(String(16))
    tone: Mapped[str | None] = mapped_column(String(16), default=None)
    channel: Mapped[str | None] = mapped_column(String(16), default=None)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("contacts.id", ondelete="SET NULL"), default=None
    )
    language: Mapped[str | None] = mapped_column(String(16), default=None)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approvals.id", ondelete="SET NULL"), default=None
    )
    route: Mapped[str | None] = mapped_column(String(24), default=None)
    # Why this contact, channel and tone (shown in the approval's reasoning too).
    reasons: Mapped[str | None] = mapped_column(Text, default=None)
    deferred_until: Mapped[datetime | None] = mapped_column(default=None)
