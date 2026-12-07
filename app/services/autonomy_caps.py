"""Daily caps and the anomaly hold on automatic actions (#590, ADR 0210 §5.1-5.2, ADR 0459
"Part 2b").

An item a policy would run on its own is routed to a person instead (a normal pending approval,
never dropped) when, on the workspace's local day:
1. its policy already did `max_auto_per_day` (the gate's `cap_per_day` when unset);
2. the workspace already did `ai_workspace_settings.daily_auto_cap` (100 without a row);
3. `anomaly_hold` is on (on without a row) and today is above 3x the median of the active days
   among the 30 local days before today (only with at least 7 active days).
The first that holds names the route reason. Counts reset at the workspace's local midnight.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.approval_constants import ActionType, RecipientClass, RouteReason
from app.core.autonomy_gates import DEFAULT_WORKSPACE_DAILY_CAP, Gate, gate_for
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.approval import AutonomyPolicy
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository
from app.repositories.autonomy_counts import AutonomyCountRepository
from app.repositories.identity import TenantRepository
from app.services.automation_service import local_midnight

ANOMALY_FACTOR: Final = 3
ANOMALY_MIN_ACTIVE_DAYS: Final = 7
ANOMALY_WINDOW_DAYS: Final = 30


def policy_cap(max_auto_per_day: int | None, gate: Gate | None) -> int:
    """The policy's own cap, else its gate's. No gate (never automated): 0, always held."""
    if max_auto_per_day is not None:
        return max_auto_per_day
    return gate.cap_per_day if gate is not None else 0


def policy_cap_reached(count_today: int, cap: int) -> bool:
    return count_today >= cap


def workspace_cap_reached(count_today: int, cap: int) -> bool:
    return count_today >= cap


def anomalous(count_today: int, previous_days: Sequence[int]) -> bool:
    """Today is far above the usual: more than 3x the median of the active previous days, once
    there are at least 7 of them."""
    active = [c for c in previous_days if c > 0]
    if len(active) < ANOMALY_MIN_ACTIVE_DAYS:
        return False
    return count_today > ANOMALY_FACTOR * statistics.median(active)


def _zone_name(tz_name: str) -> str:
    """The tenant's zone, or UTC when it isn't a known one (as `local_midnight` does)."""
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return tz_name


class AutonomyCaps:
    def __init__(self, ctx: TenantContext, session: DbSession) -> None:
        self._ctx = ctx
        self._session = session
        self._counts = AutonomyCountRepository(session)

    async def hold_reason(self, policy: AutonomyPolicy, now: datetime) -> RouteReason | None:
        """Why an item `policy` would run on its own goes to a person instead, or None. Holds a
        per-workspace advisory lock until the transaction ends (race-safe last slot)."""
        await self._counts.lock(self._ctx.tenant_id)
        tenant = await TenantRepository(self._session).get(self._ctx.tenant_id)
        zone = _zone_name(tenant.timezone if tenant is not None else "UTC")
        settings = await AIWorkspaceSettingsRepository(self._session).current()
        workspace_cap = (
            settings.daily_auto_cap if settings is not None else DEFAULT_WORKSPACE_DAILY_CAP
        )
        anomaly_on = settings.anomaly_hold if settings is not None else True

        today = local_midnight(now, zone)
        policy_count, workspace_count = await self._counts.automatic_today(today, policy.id)
        gate = gate_for(ActionType(policy.action_type), RecipientClass(policy.recipient_class))
        if policy_cap_reached(policy_count, policy_cap(policy.max_auto_per_day, gate)):
            return RouteReason.POLICY_DAILY_CAP
        if workspace_cap_reached(workspace_count, workspace_cap):
            return RouteReason.WORKSPACE_DAILY_CAP
        if anomaly_on:
            previous = await self._counts.automatic_by_local_day(
                zone, today - timedelta(days=ANOMALY_WINDOW_DAYS), today
            )
            if anomalous(workspace_count, previous):
                return RouteReason.ANOMALY_HOLD
        return None
