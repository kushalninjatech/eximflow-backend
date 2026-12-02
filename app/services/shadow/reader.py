"""`ShadowMetricsReader` over the database (ADR 0212): what autonomy gates read (AG1.3).

Runs in the caller's tenant transaction (RLS scopes it). The match rate sums the nightly
`ai_job_metrics_daily` rows of the window (so it is as fresh as the last rollup); critical errors
come from the latest graded `shadow_matches` directly.
"""

from __future__ import annotations

from datetime import timedelta

from app.core import clock
from app.core.shadow import GRADED_VERDICTS, MetricKey
from app.core.shadow_metrics import DEFAULT_RECENT, DEFAULT_WINDOW_DAYS, ShadowAgreement
from app.core.stats import DEFAULT_CONFIDENCE, rate
from app.repositories.shadow import ShadowRepositories


class DbShadowMetrics:
    def __init__(self, repos: ShadowRepositories) -> None:
        self._r = repos

    async def agreement(
        self,
        *,
        action_type: str,
        recipient_class: str,
        window_days: int = DEFAULT_WINDOW_DAYS,
        recent: int = DEFAULT_RECENT,
        confidence: float = DEFAULT_CONFIDENCE,
    ) -> ShadowAgreement:
        today = clock.now().date()
        rows = await self._r.metrics.between(
            day_from=today - timedelta(days=window_days), day_to=today
        )
        samples = matches = silent = 0
        for row in rows:
            if row.action_type != action_type or row.recipient_class != recipient_class:
                continue
            if row.metric == MetricKey.MATCH_RATE.value:
                samples += row.n
                matches += row.successes
            elif row.metric == MetricKey.NO_HUMAN_ACTION.value:
                silent += row.n
        latest = await self._r.matches.recent(
            jobs=None,
            action_type=action_type,
            recipient_class=recipient_class,
            limit=recent,
            verdicts=GRADED_VERDICTS,
        )
        critical = [m for m in latest if m.critical_error]
        return ShadowAgreement(
            action_type=action_type,
            recipient_class=recipient_class,
            window_days=window_days,
            samples=samples,
            matches=matches,
            rate=rate(matches, samples, confidence=confidence),
            no_human_action=silent,
            recent=len(latest),
            critical_errors_recent=len(critical),
            last_critical_at=max((m.run_created_at for m in critical), default=None),
        )
