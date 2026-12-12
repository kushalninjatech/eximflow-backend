"""Voice note reading (#127): the suggestions AI would have made from a voice note (ADR 0212).

In shadow the note shows nothing new: the person types the note and files its follow-ups by hand.
Those hand-made records carry no link back to the note yet, so there is nothing to grade the
suggestions against: every run waits for its window and closes as `no_human_action` (not counted
in agreement rates). The runs still give the dashboard volumes, suggestion counts and models.
TODO(#127 follow-up): grade against tasks and notes created on the note's record in the window.
"""

from __future__ import annotations

from datetime import datetime

from app.core.shadow import ShadowJob
from app.repositories.shadow import ShadowObservationRepository
from app.services.shadow.comparators.base import Comparison, RunView, nothing_yet


class VoiceNoteReadingComparator:
    job = ShadowJob.VOICE_NOTE_READING

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> None:
        return None

    def compare(self, run: RunView, observed: None, *, now: datetime) -> Comparison | None:
        return nothing_yet(run, now, "no_link_to_person_records")
