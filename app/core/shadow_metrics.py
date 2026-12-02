"""The shadow metrics autonomy gates read (ADR 0210 §5.1, ADR 0212). Pure interface.

`app/core/autonomy_gates.py` (AG1.3) decides whether an (action type, recipient class) pair may be
raised above `always_ask`. Its shadow half reads one `ShadowAgreement` per pair through a
`ShadowMetricsReader`:

- `samples` / `matches` / `rate`: graded shadow comparisons in the window (`no_human_action` is
  not a sample) and the Wilson interval of the match rate (`rate.lower` is the gate's bound);
- `critical_errors_recent` over the last `recent` graded comparisons (the gate wants 0 in 200);
- `last_critical_at` for the readiness screen.

`app.services.shadow.reader.DbShadowMetrics` implements it over `ai_job_metrics_daily` and
`shadow_matches` in the caller's tenant transaction; `StaticShadowMetrics` is a fixed table for
tests and for gates built before real data exists.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.core.stats import DEFAULT_CONFIDENCE, Rate, rate

DEFAULT_WINDOW_DAYS = 90
DEFAULT_RECENT = 200


@dataclass(frozen=True, slots=True)
class ShadowAgreement:
    action_type: str
    recipient_class: str
    window_days: int
    samples: int
    matches: int
    rate: Rate
    no_human_action: int
    recent: int
    critical_errors_recent: int
    last_critical_at: datetime | None

    @property
    def lower_bound(self) -> float:
        return self.rate.lower


class ShadowMetricsReader(Protocol):
    async def agreement(
        self,
        *,
        action_type: str,
        recipient_class: str,
        window_days: int = DEFAULT_WINDOW_DAYS,
        recent: int = DEFAULT_RECENT,
        confidence: float = DEFAULT_CONFIDENCE,
    ) -> ShadowAgreement: ...


def empty_agreement(
    action_type: str,
    recipient_class: str,
    *,
    window_days: int = DEFAULT_WINDOW_DAYS,
    recent: int = DEFAULT_RECENT,
    confidence: float = DEFAULT_CONFIDENCE,
) -> ShadowAgreement:
    """No shadow evidence: zero samples, interval [0, 1] (a gate never passes on it)."""
    return ShadowAgreement(
        action_type=action_type,
        recipient_class=recipient_class,
        window_days=window_days,
        samples=0,
        matches=0,
        rate=rate(0, 0, confidence=confidence),
        no_human_action=0,
        recent=recent,
        critical_errors_recent=0,
        last_critical_at=None,
    )


class StaticShadowMetrics:
    """A fixed table of agreements, keyed by (action type, recipient class)."""

    def __init__(self, table: Mapping[tuple[str, str], ShadowAgreement] | None = None) -> None:
        self._table = dict(table or {})

    async def agreement(
        self,
        *,
        action_type: str,
        recipient_class: str,
        window_days: int = DEFAULT_WINDOW_DAYS,
        recent: int = DEFAULT_RECENT,
        confidence: float = DEFAULT_CONFIDENCE,
    ) -> ShadowAgreement:
        found = self._table.get((action_type, recipient_class))
        if found is not None:
            return found
        return empty_agreement(
            action_type,
            recipient_class,
            window_days=window_days,
            recent=recent,
            confidence=confidence,
        )
