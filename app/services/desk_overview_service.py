"""The desks overview (screens AI-10, AI-11; ADR 0211): each desk's mode, its cases by bucket,
spend this month and approval accuracy, and a desk's turns.

Read-only and flat: a fixed number of queries whatever the number of cases. Reads work with AI
off. Only cases on record kinds the caller may read are counted or shown.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from app.ai.desks.registry import DeskRegistry, desks
from app.ai.desks.runtime import day_start, month_start
from app.core import clock, copy
from app.core.ai_features import AIFeature
from app.core.approval_constants import AUTOMATION_ACTIONS, AutomationKey
from app.core.autonomy_gates import EVIDENCE_WINDOW_DAYS
from app.core.desk_constants import DeskKey
from app.core.exceptions import NotFoundError
from app.core.stats import rate
from app.core.subjects import readable_types
from app.repositories.approval import ApprovalRepository, AutomationCounts
from app.repositories.desk import DeskCounts, DeskRepositories
from app.schemas.auth import CurrentUser
from app.schemas.automation import MeasuredRate
from app.schemas.desk import DeskSummaryRead, DeskTurnPage
from app.services.ai_feature_service import AIFeatureService
from app.services.automation_readiness_service import measured
from app.services.desk_case_service import turn_read

DESK_WINDOW_DAYS = 7


class DeskOverviewService:
    def __init__(
        self,
        repos: DeskRepositories,
        approvals: ApprovalRepository,
        features: AIFeatureService,
        *,
        registry: DeskRegistry = desks,
    ) -> None:
        self._r = repos
        self._approvals = approvals
        self._features = features
        self._registry = registry

    async def list(self, current: CurrentUser) -> list[DeskSummaryRead]:
        now = clock.now()
        readable = {t.value for t in readable_types(current.permissions)}
        counts = await self._r.cases.overview(
            subject_types=readable,
            now=now,
            month_start=month_start(now),
            week_ago=now - timedelta(days=DESK_WINDOW_DAYS),
        )
        decisions = await self._approvals.automation_counts(
            today_from=day_start(now), window_from=now - timedelta(days=EVIDENCE_WINDOW_DAYS)
        )
        return [await self._row(key, counts.get(key.value), decisions) for key in DeskKey]

    async def turns(
        self,
        desk: str,
        current: CurrentUser,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> DeskTurnPage:
        try:
            key = DeskKey(desk)
        except ValueError:
            raise NotFoundError(
                copy.DESK_OVERVIEW["desk_not_found"], details={"code": "desk_not_found"}
            ) from None
        readable = {t.value for t in readable_types(current.permissions)}
        rows, next_cursor = await self._r.turns.page_for_desk(
            key.value, readable, cursor=cursor, limit=limit
        )
        return DeskTurnPage(items=[turn_read(t) for t in rows], next_cursor=next_cursor)

    async def _row(
        self, key: DeskKey, found: DeskCounts | None, decisions: dict[str, AutomationCounts]
    ) -> DeskSummaryRead:
        desk = self._registry.get(key)
        if desk is not None:
            feature, automation = desk.feature, desk.automation
            decision = await self._features.decision(feature)
            mode = decision.mode.value
            label = copy.AI_FEATURE_REASONS[decision.reason.value]
        else:
            # A desk that isn't built must not read as "On", whatever its switch says.
            feature, automation = AIFeature(f"{key.value}_desk"), AutomationKey(f"{key.value}_desk")
            mode, label = "off", copy.DESK_OVERVIEW["not_available"]
        c = found or DeskCounts(key.value, 0, 0, 0, 0, 0, 0, Decimal(0), None)
        return DeskSummaryRead(
            key=key,
            name=copy.DESK_NAMES[key.value],
            feature_key=feature.value,
            available=desk is not None,
            mode=mode,
            mode_label=label,
            open_cases=c.open_cases,
            paused_cases=c.paused_cases,
            waiting_for_you=c.waiting_for_you,
            scheduled=c.scheduled,
            in_progress=c.in_progress,
            done_7d=c.done_7d,
            cases_over_budget=c.cases_over_budget,
            spent_usd_month=c.spent_usd_month,
            last_turn_at=c.last_turn_at,
            accuracy=_accuracy(decisions.get(automation.value)),
            jobs=[automation.value],
            action_types=sorted(a.value for a in AUTOMATION_ACTIONS.get(automation, ())),
        )


def _accuracy(counts: AutomationCounts | None) -> MeasuredRate | None:
    """The approve-as-is rate of people's decisions; null with none."""
    if counts is None or counts.decided == 0:
        return None
    return measured(rate(counts.approved_as_is, counts.decided))
