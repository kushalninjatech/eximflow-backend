"""Voice notes API shapes (#127, AIA-02). `VoiceNoteRead` follows the frontend's `VoiceNote`
(`eximflow-frontend/lib/api/voice-notes/types.ts`) with the backend's value sets (ADR 0463)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field, JsonValue, StringConstraints

from app.core.owner_channel_constants import (
    VoiceNoteOrigin,
    VoiceNoteStatus,
    VoiceProposalKind,
    VoiceProposalStatus,
)
from app.core.subjects import SubjectType
from app.schemas.common import StrictModel
from app.schemas.records import SubjectRefRead

TranscriptText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60_000)
]
ProposalText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class PersonRef(BaseModel):
    id: uuid.UUID
    name: str


class PartyRef(BaseModel):
    id: uuid.UUID
    name: str
    country: str


class VoiceRecordRef(BaseModel):
    """What accepting a suggestion made: a task, a comment, an approval or a Purser question."""

    type: str
    id: uuid.UUID
    label: str


class TranscriptSegmentRead(BaseModel):
    start_ms: int
    end_ms: int
    text: str


class TranscriptRead(BaseModel):
    text: str
    segments: list[TranscriptSegmentRead]
    # 0..1 from the speech provider; null when it reports none (or a person typed the text).
    confidence: Decimal | None
    edited_by_person: bool
    translated_text: str | None


class VoiceEvidenceRead(BaseModel):
    start_ms: int
    end_ms: int
    quote: str


class VoiceProposalRead(BaseModel):
    id: uuid.UUID
    kind: VoiceProposalKind
    text: str
    due_at: datetime | None
    subject: SubjectRefRead | None
    assignee: PersonRef | None
    confidence: Decimal | None
    evidence: VoiceEvidenceRead
    status: VoiceProposalStatus
    result: VoiceRecordRef | None
    decided_at: datetime | None
    reject_reason: str | None


class VoiceNoteRead(BaseModel):
    id: uuid.UUID
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    origin: VoiceNoteOrigin
    recorded_by: PersonRef | None
    party: PartyRef | None
    language: str | None
    duration_seconds: Decimal
    size_bytes: int
    mime_type: str
    # Short-lived signed link to the recording.
    audio_url: str
    status: VoiceNoteStatus
    failure_reason: str | None
    transcript: TranscriptRead | None
    subject: SubjectRefRead | None
    proposals: list[VoiceProposalRead]
    # From a party: untrusted content, handled in the inbox like any message; proposes nothing.
    untrusted: bool
    # Minutes on the `voice_minutes` meter (0.1 precision), once transcribed.
    billed_minutes: Decimal | None


class VoiceNotePage(BaseModel):
    items: list[VoiceNoteRead]
    next_cursor: str | None


class SubjectIn(StrictModel):
    type: SubjectType
    id: uuid.UUID


class VoiceNoteUpload(StrictModel):
    """The multipart form's fields (the file travels beside them)."""

    duration_seconds: Decimal = Field(max_digits=8, decimal_places=1)
    language: Annotated[str, StringConstraints(strip_whitespace=True, max_length=35)] | None = None
    subject_type: SubjectType | None = None
    subject_id: uuid.UUID | None = None


class VoiceNoteUpdate(StrictModel):
    """The manual twin: a person types or corrects the transcript; or links the note to a record
    (`subject: null` unlinks it)."""

    transcript_text: TranscriptText | None = None
    subject: SubjectIn | None = None


class VoiceProposalAccept(StrictModel):
    text: ProposalText | None = None
    due_at: AwareDatetime | None = None
    assignee_id: uuid.UUID | None = None


class VoiceProposalReject(StrictModel):
    reason: Reason | None = None


class VoiceListQuery(BaseModel):
    q: str | None = None
    origin: VoiceNoteOrigin | None = None
    status: VoiceNoteStatus | None = None
    include_archived: bool = False


class VoiceNoteShadowOutput(BaseModel):
    """`shadow_runs.output` of the `voice_note_reading` job: what the note would have shown."""

    language: str | None
    transcript_chars: int
    proposals: list[dict[str, JsonValue]]
