"""Smart inbox linking: the record the AI would have linked the conversation to, against the
record the person linked it to (ADR 0210 §6: "same record").

- AI auto-linked X; person linked X → match; person linked Y → miss and a critical error (the
  conversation would have sat under the wrong record unseen); person marked "no link needed" →
  false positive.
- AI left it for a person (needs linking, held): person linked its top candidate → partial (right
  but unsure); another record → miss; "no link needed" → match.
- Nobody links it within the window → no human action.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import JsonValue

from app.core.intake_constants import LinkDecision
from app.core.integration_constants import LinkStatus
from app.core.shadow import ShadowJob, Verdict
from app.repositories.shadow import ShadowObservationRepository, ThreadLink
from app.services.shadow.comparators.base import Comparison, RunView, nothing_yet


class IntakeLinkingComparator:
    job = ShadowJob.INTAKE_LINKING

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> ThreadLink | None:
        thread_id = run.uuid_of("thread_id")
        return await repo.thread_link(thread_id) if thread_id else None

    def compare(
        self, run: RunView, observed: ThreadLink | None, *, now: datetime
    ) -> Comparison | None:
        if observed is None:
            return Comparison(Verdict.NO_HUMAN_ACTION, details={"reason": "thread_gone"})
        by_person = observed.linked_by is not None or observed.link_status == LinkStatus.IGNORED
        if observed.link_status == LinkStatus.NEEDS_LINKING or not by_person:
            return nothing_yet(run, now, "not_linked")
        auto = run.output.get("decision") == LinkDecision.AUTO_LINKED.value
        ai_target = run.uuid_of("target_id", "output")
        candidates = [str(c) for c in run.output.get("candidates", [])]
        details: dict[str, JsonValue] = {
            "person_target_id": str(observed.target_id) if observed.target_id else None,
            "link_status": observed.link_status,
        }
        at = observed.linked_at
        if observed.link_status == LinkStatus.IGNORED:
            verdict = Verdict.FALSE_POSITIVE if auto else Verdict.MATCH
            return Comparison(verdict, details=details, human_action_at=at)
        person = observed.target_id
        if auto:
            if person == ai_target:
                return Comparison(Verdict.MATCH, details=details, human_action_at=at)
            return Comparison(
                Verdict.MISS, critical_error=True, details=details, human_action_at=at
            )
        if candidates and person is not None and candidates[0] == str(person):
            return Comparison(Verdict.PARTIAL, details=details, human_action_at=at)
        return Comparison(Verdict.MISS, details=details, human_action_at=at)
