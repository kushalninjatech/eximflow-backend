"""Voice notes and what they suggest (ADR 0210 §7, ADR 0463; #127 writes them).

One row per note; its transcript lives in `voice_notes.transcript` (the plan's separate
`voice_transcripts` table is folded in, so a transcript id is the voice note id). Notes from a
party are untrusted input. `message_id` has no foreign key because `messages` is partitioned;
`subject_type` is validated in code (no CHECK: subject kinds grow elsewhere).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, Numeric, String, Text
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.owner_channel_constants import (
    VoiceNoteOrigin,
    VoiceNoteStatus,
    VoiceProposalKind,
    VoiceProposalStatus,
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


class VoiceNote(
    UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, AuditMixin, ArchiveMixin, VersionMixin, Base
):
    __tablename__ = "voice_notes"
    __table_args__ = (
        enum_check("origin", VoiceNoteOrigin),
        enum_check("status", VoiceNoteStatus),
        CheckConstraint("(subject_type IS NULL) = (subject_id IS NULL)", name="subject_pair"),
        CheckConstraint(
            "(status = 'failed') = (failure_reason IS NOT NULL)", name="failure_reason"
        ),
        CheckConstraint(
            "origin <> 'party_whatsapp' OR (untrusted AND party_id IS NOT NULL)",
            name="party_note_untrusted",
        ),
        CheckConstraint(
            "duration_seconds >= 0 AND size_bytes >= 0 "
            "AND (billed_minutes IS NULL OR billed_minutes >= 0)",
            name="sizes_non_negative",
        ),
        Index("ix_voice_notes_tenant_created", "tenant_id", "created_at"),
        Index("ix_voice_notes_subject", "tenant_id", "subject_type", "subject_id"),
    )

    origin: Mapped[str] = mapped_column(String(16))
    recorded_by_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="SET NULL"), default=None
    )
    party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("parties.id", ondelete="RESTRICT"), default=None
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # BCP 47 language tag of the speech, when known.
    language: Mapped[str | None] = mapped_column(String(35), default=None)
    duration_seconds: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    mime_type: Mapped[str] = mapped_column(String(100))
    object_key: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(
        String(16), default=VoiceNoteStatus.STORED, server_default=VoiceNoteStatus.STORED.value
    )
    failure_reason: Mapped[str | None] = mapped_column(String(200), default=None)
    transcript: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    transcript_edited: Mapped[bool] = mapped_column(default=False, server_default=sql_text("false"))
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    untrusted: Mapped[bool] = mapped_column(default=False, server_default=sql_text("false"))
    billed_minutes: Mapped[Decimal | None] = mapped_column(Numeric(8, 1), default=None)


class VoiceNoteProposal(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """One thing a voice note suggests (a task, note, memory, reply or question), with the part
    of the recording it came from. A person accepts or rejects it. (`sql_text` is
    `sqlalchemy.text`: the `text` column shadows it in the class body.)"""

    __tablename__ = "voice_note_proposals"
    __table_args__ = (
        enum_check("kind", VoiceProposalKind),
        enum_check("status", VoiceProposalStatus),
        CheckConstraint("char_length(text) BETWEEN 1 AND 2000", name="text_length"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_range",
        ),
        CheckConstraint("(subject_type IS NULL) = (subject_id IS NULL)", name="subject_pair"),
        CheckConstraint("(result_type IS NULL) = (result_id IS NULL)", name="result_pair"),
        CheckConstraint("(status = 'proposed') = (decided_at IS NULL)", name="decided"),
        CheckConstraint("reject_reason IS NULL OR status = 'rejected'", name="reject_reason"),
        Index("ix_voice_note_proposals_note", "tenant_id", "voice_note_id"),
    )

    voice_note_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("voice_notes.id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(default=None)
    subject_type: Mapped[str | None] = mapped_column(String(40), default=None)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    # {start_ms, end_ms, quote}: where in the recording this came from.
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(16),
        default=VoiceProposalStatus.PROPOSED,
        server_default=VoiceProposalStatus.PROPOSED.value,
    )
    # The record an accepted proposal created (a task, a note, ...).
    result_type: Mapped[str | None] = mapped_column(String(40), default=None)
    result_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    reject_reason: Mapped[str | None] = mapped_column(String(500), default=None)
