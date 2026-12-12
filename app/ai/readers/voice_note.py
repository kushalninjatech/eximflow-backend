"""Voice note readers (#127, ADR 0210 §7). A transcript is untrusted content, even the owner's
own note (anyone can speak into a phone): these run on the reader path, with no tools and typed
output only, and every suggestion carries the quoted span it came from.

- `VoiceNoteReader` (`voice_note_read`): a short note a person recorded for themselves.
- `MeetingNotesReader` (`meeting_notes`): a longer recording of a call or meeting.

The transcript is passed with its timed segments (`[start_ms-end_ms] words`), so the model can
give the place in the recording; code checks the quote against the transcript afterwards.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from app.ai.readers.base import Reader, ReaderInput, UntrustedText
from app.ai.schemas.transcript import TranscriptSegment
from app.ai.schemas.voice_note import VoiceNoteFacts

VOICE_SOURCE = "voice_note"


def timed_transcript(text: str, segments: Sequence[TranscriptSegment]) -> str:
    """The transcript as the reader sees it: one line per timed segment, else the plain text."""
    if not segments:
        return text
    return "\n".join(f"[{s.start_ms}-{s.end_ms}] {s.text}" for s in segments)


def voice_input(
    text: str,
    segments: Sequence[TranscriptSegment],
    *,
    note_ref: str,
    context: dict[str, str] | None = None,
) -> ReaderInput:
    return ReaderInput(
        items=[UntrustedText(timed_transcript(text, segments), VOICE_SOURCE, ref=note_ref)],
        context=context or {},
    )


class VoiceNoteReader(Reader[VoiceNoteFacts]):
    task: ClassVar[str] = "voice_note_read"
    output_type = VoiceNoteFacts
    instruction: ClassVar[str] = (
        "Read the voice note transcript above and return the JSON object of suggestions."
    )


class MeetingNotesReader(Reader[VoiceNoteFacts]):
    task: ClassVar[str] = "meeting_notes"
    output_type = VoiceNoteFacts
    instruction: ClassVar[str] = (
        "Read the call or meeting transcript above and return the JSON object of suggestions."
    )
