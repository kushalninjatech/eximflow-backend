"""Document reading: each field the AI would have written against what the person typed.

- Compared once the person has entered every field the AI read, or has not touched the document
  for `SETTLED` after their last entry, or the window ended.
- Per field: 1.0 when equal (normalised values when both have one; otherwise the text, ignoring
  case and spacing), else 0.0. Fields the person entered that the AI did not read are misses.
- Verdict: every scored field equal and nothing missed → match; some → partial; none → miss.
- Critical: a field that would have been auto-accepted (skipping review) with a wrong value.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.core.document_constants import FieldStatus
from app.core.shadow import ShadowJob, Verdict
from app.repositories.shadow import PersonField, ShadowObservationRepository
from app.services.shadow.comparators.base import Comparison, RunView, by_rate, nothing_yet

# A person who stopped entering fields this long ago is done reviewing.
SETTLED = timedelta(days=2)


def field_key(key: str, row: int | None) -> str:
    return key if row is None else f"{key}[{row}]"


def _text(value: Any) -> str:
    return " ".join(str(value).split()).casefold()


def same_value(ai_value: Any, ai_normalized: Any, person: PersonField) -> bool:
    if ai_normalized is not None and person.normalized is not None:
        return bool(ai_normalized == person.normalized)
    if ai_value is None or person.value is None:
        return ai_value is None and person.value is None
    return _text(ai_value) == _text(person.value)


class DocumentReadingComparator:
    job = ShadowJob.DOCUMENT_READING

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> list[PersonField]:
        document_id = run.uuid_of("document_id")
        return await repo.person_fields(document_id) if document_id else []

    def compare(
        self, run: RunView, observed: list[PersonField], *, now: datetime
    ) -> Comparison | None:
        if not observed:
            return nothing_yet(run, now, "not_reviewed")
        ai_fields = {field_key(f["key"], f.get("row")): f for f in run.output.get("fields", [])}
        person = {field_key(p.key, p.row): p for p in observed}
        covered = set(ai_fields) <= set(person)
        last = max((p.at for p in observed if p.at is not None), default=None)
        settled = last is not None and now - last >= SETTLED
        if not (covered or settled or run.window_over(now)):
            return None
        scores: dict[str, float] = {}
        critical: list[str] = []
        for key, f in ai_fields.items():
            entered = person.get(key)
            if entered is None:
                continue
            equal = same_value(f.get("value"), f.get("normalized"), entered)
            scores[key] = 1.0 if equal else 0.0
            if not equal and f.get("status") == FieldStatus.AUTO_ACCEPTED.value:
                critical.append(key)
        missed = sorted(set(person) - set(ai_fields))
        if not scores:
            return Comparison(
                Verdict.NO_HUMAN_ACTION,
                details={"reason": "no_common_fields", "missed": [*missed]},
                human_action_at=last,
            )
        matched = sum(1 for v in scores.values() if v >= 1.0)
        return Comparison(
            by_rate(matched, len(scores), extra_misses=len(missed)),
            critical_error=bool(critical),
            field_scores=scores,
            details={
                "missed": [*missed],
                "not_entered": [*sorted(set(ai_fields) - set(person))],
                "critical_fields": [*critical],
            },
            human_action_at=last,
        )
