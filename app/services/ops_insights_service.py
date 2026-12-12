"""Platform insights for operators (#708, ADR 0703).

A daily snapshot per workspace, never a live cross-tenant query: `collect_tenant` reads one
workspace inside its own tenant transaction (RLS applies) and upserts the aggregate into the
global `ops_workspace_stats` in a separate system transaction. Operators read only the snapshots
(`list`, `detail`) and may ask for today's to be recomputed (`refresh`). Snapshots hold counts,
timestamps, ids, meter keys and amounts, plus the workspace's own name/slug/country from
`tenants`; never customer content.
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.clients.queue.base import TaskQueue
from app.core import clock, copy
from app.core.ai_credits import LOW_RATIO, CreditState, credit_state
from app.core.ai_usage import Meter
from app.core.constants import ActorType, TenantStatus
from app.core.exceptions import NotFoundError, ValidationFailedError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.ops_insights import OpsWorkspaceStat
from app.repositories.ops_insights import (
    CreditUse,
    DayFigures,
    OpsWorkspaceStatRepository,
    TenantInsightsReader,
    WorkspaceInfo,
)
from app.repositories.platform_ops import PlatformOpsRepository
from app.schemas.ops_insights import (
    AlertKey,
    DayPoint,
    FunnelKey,
    FunnelStep,
    MeterLine,
    OpsInsightsDetail,
    OpsInsightsList,
    OpsInsightsRow,
    OpsInsightsTotals,
    SortKey,
    SortOrder,
    WeekCount,
)
from app.schemas.platform_ops import Operator
from app.services.ai_credit_policy_service import load_effective_policy
from app.services.platform_ops_service import PlatformOpsService

SCAN_TASK = "eximflow.ops_insights.scan"
COLLECT_TASK = "eximflow.ops_insights.collect_tenant"
MAX_RANGE_DAYS = 366
DEFAULT_RANGE_DAYS = 30
DAY = timedelta(days=1)
# How far back `last_active_at` and the first AI use are searched without an earlier snapshot.
LOOKBACK = timedelta(days=366)
ZERO = Decimal(0)
REFRESH_ACTION = "insights.refresh_requested"

log = get_logger("ops_insights")

# Funnel columns in step order ("created" is the workspace's own `created_at`).
FUNNEL_COLUMNS: tuple[tuple[FunnelKey, str], ...] = (
    ("first_party", "first_party_at"),
    ("first_shipment", "first_shipment_at"),
    ("first_document_issued", "first_document_issued_at"),
    ("first_ai_use", "first_ai_use_at"),
    ("first_approval", "first_approval_at"),
)


@dataclass(frozen=True, slots=True)
class AlertThresholds:
    """Owner rule (#708 amendment): query parameters, not constants."""

    inactive_days: int = 7
    stalled_days: int = 7
    stalled_min_steps: int = 3


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(), tzinfo=UTC)
    return start, start + DAY


def month_start(day: date) -> date:
    return day.replace(day=1)


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def resolve_range(start: date | None, end: date | None, *, today: date) -> tuple[date, date]:
    """Default: the last 30 days ending today (UTC). At most 366 days, `from` before `to`."""
    to = end or today
    frm = start or to - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if frm > to or (to - frm).days + 1 > MAX_RANGE_DAYS:
        raise ValidationFailedError(
            copy.OPS["insights_range"].format(days=MAX_RANGE_DAYS),
            details={"code": "invalid_range"},
        )
    return frm, to


def cost_in_range(points: Iterable[tuple[date, Decimal]], start: date) -> Decimal:
    """Sum of the daily increases of a month-to-date cost for days >= `start`. A day with no
    earlier snapshot in its month counts its whole value (a new month starts from zero)."""
    total = ZERO
    prev: tuple[date, Decimal] | None = None
    for day, cost in sorted(points):
        same_month = prev is not None and (prev[0].year, prev[0].month) == (day.year, day.month)
        delta = cost - prev[1] if same_month and prev is not None else cost
        if day >= start:
            total += max(delta, ZERO)
        prev = (day, cost)
    return total


def funnel_reached(stat: OpsWorkspaceStat | None) -> int:
    if stat is None:
        return 1
    return 1 + sum(1 for _key, column in FUNNEL_COLUMNS if getattr(stat, column) is not None)


def alerts_for(
    *,
    state: CreditState,
    created_at: datetime,
    last_active_at: datetime | None,
    reached: int,
    reference: datetime,
    thresholds: AlertThresholds,
) -> list[AlertKey]:
    out: list[AlertKey] = []
    if state is CreditState.LOW:
        out.append("near_zero")
    if state is CreditState.EXHAUSTED:
        out.append("exhausted")
    inactive_cut = reference - timedelta(days=thresholds.inactive_days)
    if created_at <= inactive_cut and (last_active_at is None or last_active_at < inactive_cut):
        out.append("inactive_7d")
    stalled_cut = reference - timedelta(days=thresholds.stalled_days)
    if created_at <= stalled_cut and reached < thresholds.stalled_min_steps:
        out.append("stalled_onboarding")
    return out


def _decimal_text(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def _meter_lines(raw: dict[str, Any]) -> list[MeterLine]:
    lines = []
    for meter, figures in sorted(raw.items()):
        if meter not in Meter._value2member_map_ or not isinstance(figures, dict):
            continue
        try:
            lines.append(
                MeterLine(
                    meter=Meter(meter),
                    quantity=Decimal(str(figures.get("quantity", "0"))),
                    credits=Decimal(str(figures.get("credits", "0"))),
                    cost_usd=Decimal(str(figures.get("cost_usd", "0"))),
                )
            )
        except (ArithmeticError, ValidationError):
            continue
    return lines


class OpsInsightsService:
    def __init__(self, sessions: SessionMaker, *, max_tenants: int = 5000) -> None:
        self._sessions = sessions
        self._max_tenants = max_tenants

    # ------------------------------------------------------------ the collector

    async def collect_tenant(self, ctx: TenantContext, day: date) -> bool:
        """Compute and upsert one workspace's snapshot for `day` (UTC). False (nothing written)
        for the platform's own workspace and any workspace that isn't active."""
        start, end = day_bounds(day)
        async with system_session(self._sessions) as s:
            repo = OpsWorkspaceStatRepository(s)
            info = await repo.workspace(ctx.tenant_id)
            if info is None or info.is_platform or info.status != TenantStatus.ACTIVE.value:
                return False
            prev = await repo.latest_on_or_before(ctx.tenant_id, day)
            known = {col: getattr(prev, col) if prev else None for _k, col in FUNNEL_COLUMNS}
            prev_last_active = prev.last_active_at if prev else None

        floor = max(info.created_at - DAY, end - LOOKBACK)
        values: dict[str, Any] = {"workspace_id": ctx.tenant_id, "day": day}
        # Always the system in the workspace's own transaction (never the caller's identity).
        system = TenantContext(tenant_id=ctx.tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(system, self._sessions) as s:
            reader = TenantInsightsReader(s)
            values["plan_code"] = await reader.plan_code()
            values["members"] = await reader.members()
            values["active_members"] = await reader.active_members(start, end)
            values["active_members_7d"] = await reader.active_members(end - 7 * DAY, end)
            found = await reader.last_active_at(prev_last_active or floor, end)
            values["last_active_at"] = found or prev_last_active
            values["ai_events"] = await reader.ai_events(start, end)
            values["events_by_family"] = await reader.events_by_family(start, end)
            mstart, _ = day_bounds(month_start(day))
            values["meters_mtd"] = {
                meter: {
                    "quantity": _decimal_text(f.quantity),
                    "credits": _decimal_text(f.credits),
                    "cost_usd": _decimal_text(f.cost_usd),
                }
                for meter, f in (await reader.meters(mstart, end)).items()
            }
            values["cost_usd_mtd"] = await reader.cost_usd(mstart, end)
            account = await reader.credit_account()
            low_ratio = (await load_effective_policy(s)).low_ratio if account else LOW_RATIO
            values["credit_state"] = credit_state(
                account.balance if account else None,
                account.cycle_credited if account else None,
                low_ratio,
            ).value
            values["credits_balance"] = account.balance if account else None
            values["credits_cycle_credited"] = account.cycle_credited if account else None
            today = await reader.credit_use(start, end)
            cycle = (
                await reader.credit_use(account.cycle_started_at, end)
                if account
                else CreditUse(ZERO, ZERO)
            )
            values["credits_used_day"] = today.used
            values["credits_unfunded_day"] = today.unfunded
            values["credits_used_cycle"] = cycle.used
            values["credits_unfunded_cycle"] = cycle.unfunded
            values["open_credit_requests"] = await reader.open_credit_requests()
            # Stored once found, never recomputed backwards.
            missing = frozenset(col for col, at in known.items() if at is None)
            found_steps = await reader.funnel(missing, ai_since=info.created_at - DAY, end=end)
            for column, at in known.items():
                values[column] = at or found_steps.get(column)
        values["computed_at"] = clock.now()

        async with system_session(self._sessions) as s:
            await OpsWorkspaceStatRepository(s).upsert(values)
        return True

    async def _collectable(self, repo: OpsWorkspaceStatRepository) -> builtins.list[uuid.UUID]:
        ids = await repo.collectable_ids(limit=self._max_tenants + 1)
        if len(ids) > self._max_tenants:
            log.warning(
                "ops_insights_fan_out_capped",
                cap=self._max_tenants,
                active_workspaces=await repo.count_collectable(),
            )
            ids = ids[: self._max_tenants]
        return ids

    async def _enqueue(self, queue: TaskQueue, ids: Iterable[uuid.UUID], day: date) -> None:
        for workspace_id in ids:
            ctx = TenantContext(tenant_id=workspace_id, actor_type=ActorType.SYSTEM)
            await queue.enqueue(COLLECT_TASK, ctx, {"day": day.isoformat()})

    async def fan_out(self, queue: TaskQueue, day: date) -> int:
        """One collect task per active workspace (the platform's own excluded), at most
        `max_tenants` (a warning says when the cap cut the list)."""
        async with system_session(self._sessions) as s:
            ids = await self._collectable(OpsWorkspaceStatRepository(s))
        await self._enqueue(queue, ids, day)
        return len(ids)

    async def refresh(self, queue: TaskQueue, operator: Operator) -> int:
        """An operator asked for today's snapshots. The `ops_audit` row commits first, so no
        work is ever enqueued without one."""
        today = clock.now().astimezone(UTC).date()
        async with system_session(self._sessions) as s:
            ids = await self._collectable(OpsWorkspaceStatRepository(s))
            await PlatformOpsService.audit(
                PlatformOpsRepository(s),
                actor=operator,
                action=REFRESH_ACTION,
                target_type="ops_insights",
                target_id=today.isoformat(),
                details={"enqueued": len(ids)},
            )
        await self._enqueue(queue, ids, today)
        return len(ids)

    # ------------------------------------------------------------ operator reads

    async def list(
        self,
        *,
        start: date | None = None,
        end: date | None = None,
        sort: SortKey = "last_active",
        order: SortOrder = "desc",
        alert: AlertKey | None = None,
        limit: int = 200,
        thresholds: AlertThresholds | None = None,
    ) -> OpsInsightsList:
        now = clock.now()
        frm, to = resolve_range(start, end, today=now.astimezone(UTC).date())
        limits = thresholds or AlertThresholds()
        async with system_session(self._sessions) as s:
            repo = OpsWorkspaceStatRepository(s)
            latest = await repo.latest_in_range(frm, to)
            figures = await repo.day_figures(month_start(frm), to)
            signups = await repo.signups(day_bounds(frm)[0], day_bounds(to)[1])

        by_ws: dict[uuid.UUID, builtins.list[DayFigures]] = defaultdict(builtins.list)
        for f in figures:
            by_ws[f.workspace_id].append(f)
        reference = min(now, day_bounds(to)[1])
        rows = [
            self._row(info, stat, by_ws[info.workspace_id], frm, reference, limits)
            for stat, info in latest
        ]
        weeks: dict[date, int] = defaultdict(int)
        for created in signups:
            weeks[week_start(created.astimezone(UTC).date())] += 1
        totals = OpsInsightsTotals(
            workspaces=len(rows),
            active_7d=sum(1 for r in rows if r.active_members_7d > 0),
            signups_by_week=[WeekCount(week=w, count=n) for w, n in sorted(weeks.items())],
            credits_used_range=sum((r.credits_used_range for r in rows), ZERO),
            cost_usd_range=sum((r.cost_usd_range for r in rows), ZERO),
        )
        items = [r for r in rows if alert is None or alert in r.alerts]
        items = _sorted(items, sort, order)[:limit]
        return OpsInsightsList(
            as_of=max((stat.computed_at for stat, _ in latest), default=None),
            range_from=frm,
            range_to=to,
            totals=totals,
            items=items,
        )

    async def detail(
        self,
        workspace_id: uuid.UUID,
        *,
        start: date | None = None,
        end: date | None = None,
        thresholds: AlertThresholds | None = None,
    ) -> OpsInsightsDetail:
        now = clock.now()
        frm, to = resolve_range(start, end, today=now.astimezone(UTC).date())
        async with system_session(self._sessions) as s:
            repo = OpsWorkspaceStatRepository(s)
            info = await repo.visible_workspace(workspace_id)
            if info is None:
                raise NotFoundError(
                    copy.OPS["insights_workspace_not_found"],
                    details={"code": "workspace_not_found"},
                )
            latest = await repo.latest_in_range(frm, to, workspace_id=workspace_id)
            figures = await repo.day_figures(month_start(frm), to, workspace_id=workspace_id)
            days = await repo.days(workspace_id, frm, to)

        stat = latest[0][0] if latest else None
        row = self._row(
            info, stat, figures, frm, min(now, day_bounds(to)[1]), thresholds or AlertThresholds()
        )
        funnel = [FunnelStep(key="created", at=info.created_at)] + [
            FunnelStep(key=key, at=getattr(stat, column) if stat else None)
            for key, column in FUNNEL_COLUMNS
        ]
        by_day = {d.day: d for d in days}
        first = max(frm, info.created_at.astimezone(UTC).date())
        points = []
        day = first
        while day <= to:
            snap = by_day.get(day)
            points.append(
                DayPoint(
                    day=day,
                    active_members=snap.active_members if snap else 0,
                    ai_events=snap.ai_events if snap else 0,
                    credits_used=snap.credits_used_day if snap else ZERO,
                    events_by_family=(
                        {str(k): int(v) for k, v in snap.events_by_family.items()} if snap else {}
                    ),
                )
            )
            day += DAY
        return OpsInsightsDetail(
            workspace=row,
            funnel=funnel,
            days=points,
            meters_mtd=_meter_lines(stat.meters_mtd) if stat else [],
            cost_usd_mtd=stat.cost_usd_mtd if stat else ZERO,
        )

    @staticmethod
    def _row(
        info: WorkspaceInfo,
        stat: OpsWorkspaceStat | None,
        figures: Sequence[DayFigures],
        start: date,
        reference: datetime,
        thresholds: AlertThresholds,
    ) -> OpsInsightsRow:
        in_range = [f for f in figures if f.day >= start]
        state = CreditState(stat.credit_state) if stat else CreditState.NOT_METERED
        reached = funnel_reached(stat)
        last_active = stat.last_active_at if stat else None
        return OpsInsightsRow(
            workspace_id=info.workspace_id,
            name=info.name,
            slug=info.slug,
            country=info.country,
            created_at=info.created_at,
            plan_code=stat.plan_code if stat else None,
            members=stat.members if stat else 0,
            active_members_7d=stat.active_members_7d if stat else 0,
            last_active_at=last_active,
            funnel_reached=reached,
            credit_state=state,
            credits_balance=stat.credits_balance if stat else None,
            credits_used_range=sum((f.credits_used_day for f in in_range), ZERO),
            credits_unfunded_range=sum((f.credits_unfunded_day for f in in_range), ZERO),
            open_credit_requests=stat.open_credit_requests if stat else 0,
            cost_usd_range=cost_in_range(((f.day, f.cost_usd_mtd) for f in figures), start),
            ai_events_range=sum(f.ai_events for f in in_range),
            alerts=alerts_for(
                state=state,
                created_at=info.created_at,
                last_active_at=last_active,
                reached=reached,
                reference=reference,
                thresholds=thresholds,
            ),
        )


def _sorted(rows: list[OpsInsightsRow], sort: SortKey, order: SortOrder) -> list[OpsInsightsRow]:
    """Stable order: the sort key, then the workspace id; a missing `last_active_at` sorts last
    either way."""
    reverse = order == "desc"
    by_id = sorted(rows, key=lambda r: str(r.workspace_id))
    if sort == "last_active":
        known = [r for r in by_id if r.last_active_at is not None]
        unknown = [r for r in by_id if r.last_active_at is None]
        known.sort(
            key=lambda r: r.last_active_at or datetime.min.replace(tzinfo=UTC), reverse=reverse
        )
        return known + unknown
    if sort == "created":
        return sorted(by_id, key=lambda r: r.created_at, reverse=reverse)
    if sort == "credits_used":
        return sorted(by_id, key=lambda r: r.credits_used_range, reverse=reverse)
    if sort == "cost":
        return sorted(by_id, key=lambda r: r.cost_usd_range, reverse=reverse)
    return sorted(by_id, key=lambda r: r.name.casefold(), reverse=reverse)
