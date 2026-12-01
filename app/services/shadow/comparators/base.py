"""What every comparator works with (ADR 0212). Comparators are deterministic.

A comparator has two halves:

- `observe(repo, run)`: what the person did about the run's subject (read-only queries through
  `ShadowObservationRepository`, keyed by trusted ids in the run's context);
- `compare(run, observed, now)`: pure. Returns a `Comparison`, or `None` to keep waiting (the person
  may still act and the observation window is not over).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from pydantic import JsonValue

from app.core.shadow import ShadowJob, Verdict
from app.repositories.shadow import ShadowObservationRepository


@dataclass(frozen=True)
class RunView:
    """A shadow run as comparators see it (sensitive values already decrypted)."""

    id: uuid.UUID
    job: ShadowJob
    created_at: datetime
    observe_until: datetime
    output: Mapping[str, Any]
    context: Mapping[str, Any]
    action_type: str | None = None
    recipient_class: str | None = None

    def window_over(self, now: datetime) -> bool:
        return now >= self.observe_until

    def uuid_of(self, key: str, source: str = "context") -> uuid.UUID | None:
        raw = (self.context if source == "context" else self.output).get(key)
        if not raw:
            return None
        try:
            return uuid.UUID(str(raw))
        except ValueError:
            return None

    def time_of(self, key: str) -> datetime | None:
        raw = self.context.get(key)
        if not raw:
            return None
        try:
            return datetime.fromisoformat(str(raw))
        except ValueError:
            return None


@dataclass(frozen=True)
class Comparison:
    verdict: Verdict
    critical_error: bool = False
    field_scores: dict[str, float] = field(default_factory=dict)
    details: dict[str, JsonValue] = field(default_factory=dict)
    human_action_at: datetime | None = None

    @property
    def fields_scored(self) -> int:
        return len(self.field_scores)

    @property
    def fields_matched(self) -> int:
        return sum(1 for v in self.field_scores.values() if v >= 1.0)


class Comparator[ObsT](Protocol):
    job: ShadowJob

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> ObsT: ...

    def compare(self, run: RunView, observed: ObsT, *, now: datetime) -> Comparison | None: ...


def nothing_yet(run: RunView, now: datetime, reason: str) -> Comparison | None:
    """No person action: keep waiting until the window ends, then `no_human_action`."""
    if not run.window_over(now):
        return None
    return Comparison(Verdict.NO_HUMAN_ACTION, details={"reason": reason})


def by_rate(matched: int, scored: int, *, extra_misses: int = 0) -> Verdict:
    """All agree: match; some: partial; none: miss."""
    if scored == 0:
        return Verdict.NO_HUMAN_ACTION
    if matched == scored and extra_misses == 0:
        return Verdict.MATCH
    if matched == 0:
        return Verdict.MISS
    return Verdict.PARTIAL
