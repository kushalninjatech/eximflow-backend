"""`voice_note_facts.v1`: what a person's voice note suggests (#127, ADR 0210 §7, ADR 0463).

Read by `VoiceNoteReader` / `MeetingNotesReader` from the transcript (untrusted content: the reader
has no tools). Each suggestion quotes the words it came from with their place in the recording;
`app.services.voice_service` drops any suggestion whose quote is not in the transcript. Names
(an assignee) are matched against the workspace's members by code, never trusted as ids.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from app.core.owner_channel_constants import VoiceProposalKind

MAX_FACTS = 20


class VoiceEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start_ms: int = Field(ge=0, description="Where the quoted words start in the recording.")
    end_ms: int = Field(ge=0, description="Where the quoted words end in the recording.")
    quote: str = Field(min_length=1, max_length=500, description="The words, copied exactly.")


class VoiceFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: VoiceProposalKind
    text: str = Field(min_length=1, max_length=2000)
    due_on: date | None = Field(default=None, description="When a task is due, if said.")
    assignee_name: str | None = Field(
        default=None, max_length=200, description="Who should do a task, as said in the note."
    )
    confidence: float = Field(ge=0, le=1)
    evidence: VoiceEvidence


class VoiceNoteFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    proposals: list[VoiceFact] = Field(default_factory=list, max_length=MAX_FACTS)
