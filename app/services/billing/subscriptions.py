"""The workspace subscription's lifecycle (ticket #187, ADR 0435): the one writer of
`workspace_subscriptions`.

Provider webhooks, the billing timers (`app/services/billing_timers.py`), the Early access cycle
(`EarlyAccessService`) and the ops script all call `SubscriptionService`; nothing else creates or
updates a subscription row (a unit test checks that no other module constructs one).

The state machine is data: `TRANSITIONS[(status, action)] -> next status`. Anything not in the
table raises 409 `subscription_transition_invalid`. Every change locks the row
(`get_mine(lock=True)`), bumps `version`, writes an audit row and appends a
`billing.subscription.<transition>` event, and (re)schedules the timer the new state needs.
Every write is the system's, inside the tenant's RLS transaction. No provider calls, no email.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final, NoReturn, Protocol

from app.core import clock
from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.billing_constants import (
    EARLY_ACCESS_PLAN,
    METER_PREFIX,
    BillingProviderKey,
    PlanInterval,
    SubscriptionStatus,
)
from app.core.config import get_settings
from app.core.constants import ActorType, AuditAction
from app.core.copy.billing_lifecycle import BILLING_LIFECYCLE
from app.core.copy.early_access_plan import EARLY_ACCESS
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.models.billing import BillingPlan, WorkspaceSubscription
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_usage import AIUsageRepository
from app.repositories.billing import BillingPlanRepository, WorkspaceSubscriptionRepository
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.repositories.usage_limits import UsageLimitRepository
from app.schemas.billing import SubscriptionRead

log = get_logger("billing")

SUBJECT: Final = "workspace_subscription"
TRIAL_END_TIMER: Final = "billing.trial_end"
PERIOD_END_TIMER: Final = "billing.period_end"
GRACE_END_TIMER: Final = "billing.grace_end"
BILLING_TIMER_KINDS: Final = (TRIAL_END_TIMER, PERIOD_END_TIMER, GRACE_END_TIMER)
# The Early access row keeps the event #707 has always written.
EARLY_ACCESS_STARTED_EVENT: Final = "subscription.started"
# A new workspace pays in its base currency when the plan has a price in it, otherwise in this.
FALLBACK_CURRENCY: Final = "USD"


class Action(StrEnum):
    START_TRIAL = "start_trial"
    START_EARLY_ACCESS = "start_early_access"
    # Not a transition: the Early access cycle recording its month (refused off that plan).
    RECORD_EARLY_ACCESS_PERIOD = "record_early_access_period"
    ACTIVATE = "activate"
    RENEW = "renew"
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_SUCCEEDED = "payment_succeeded"
    CANCEL_AT_PERIOD_END = "cancel_at_period_end"
    CANCEL_NOW = "cancel_now"
    TRIAL_END = "trial_end"
    GRACE_END = "grace_end"
    PERIOD_END = "period_end"
    CHANGE_PLAN = "change_plan"
    REACTIVATE = "reactivate"


_S = SubscriptionStatus
_LIVE: Final = (_S.TRIALING, _S.ACTIVE, _S.PAST_DUE)

# (current status or None for no subscription, action) -> next status. The ticket's table, plus
# `start_early_access` (#707's free plan, no trial) and `change_plan` on any live subscription.
TRANSITIONS: Final[dict[tuple[SubscriptionStatus | None, Action], SubscriptionStatus]] = {
    (None, Action.START_TRIAL): _S.TRIALING,
    (None, Action.START_EARLY_ACCESS): _S.ACTIVE,
    (_S.TRIALING, Action.ACTIVATE): _S.ACTIVE,
    (_S.TRIALING, Action.TRIAL_END): _S.PAST_DUE,
    (_S.ACTIVE, Action.RENEW): _S.ACTIVE,
    (_S.ACTIVE, Action.PAYMENT_FAILED): _S.PAST_DUE,
    (_S.PAST_DUE, Action.PAYMENT_SUCCEEDED): _S.ACTIVE,
    (_S.PAST_DUE, Action.GRACE_END): _S.CANCELLED,
    (_S.ACTIVE, Action.PERIOD_END): _S.CANCELLED,
    (_S.TRIALING, Action.PERIOD_END): _S.CANCELLED,
    (_S.CANCELLED, Action.REACTIVATE): _S.ACTIVE,
    **{(s, Action.CANCEL_AT_PERIOD_END): s for s in _LIVE},
    **{(s, Action.CANCEL_NOW): _S.CANCELLED for s in _LIVE},
    **{(s, Action.CHANGE_PLAN): s for s in _LIVE},
}

# The `<transition>` in `billing.subscription.<transition>`.
EVENT_NAMES: Final[dict[Action, str]] = {
    Action.START_TRIAL: "trial_started",
    Action.ACTIVATE: "activated",
    Action.RENEW: "renewed",
    Action.PAYMENT_FAILED: "past_due",
    Action.TRIAL_END: "past_due",
    Action.PAYMENT_SUCCEEDED: "recovered",
    Action.CANCEL_AT_PERIOD_END: "cancel_scheduled",
    Action.CANCEL_NOW: "cancelled",
    Action.GRACE_END: "cancelled",
    Action.PERIOD_END: "cancelled",
    Action.CHANGE_PLAN: "plan_changed",
    Action.REACTIVATE: "reactivated",
}


def event_type(action: Action) -> str:
    if action is Action.START_EARLY_ACCESS:
        return EARLY_ACCESS_STARTED_EVENT
    return f"billing.subscription.{EVENT_NAMES[action]}"


def next_status(current: SubscriptionStatus | None, action: Action) -> SubscriptionStatus:
    """The status `action` moves `current` to, or 409 `subscription_transition_invalid`."""
    target = TRANSITIONS.get((current, action))
    if target is None:
        refuse(current, action)
    return target


def refuse(current: SubscriptionStatus | None, action: Action) -> NoReturn:
    """409 `subscription_transition_invalid`."""
    verb = BILLING_LIFECYCLE[f"action_{action.value}"]
    message = (
        BILLING_LIFECYCLE["transition_invalid_none"].format(action=verb)
        if current is None
        else BILLING_LIFECYCLE["transition_invalid"].format(
            status=current.value.replace("_", " "), action=verb
        )
    )
    raise ConflictError(
        message,
        details={
            "code": "subscription_transition_invalid",
            "status": current.value if current is not None else None,
            "action": action.value,
        },
    )


def add_interval(start: datetime, interval: str) -> datetime:
    """One billing interval after `start` (a month or a year; the day is clamped to the month)."""
    months = 12 if interval == PlanInterval.YEAR.value else 1
    total = start.month - 1 + months
    year, month = start.year + total // 12, total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


class AllowanceSetter(Protocol):
    """`AIUsageService.set_allowance` (ADR 0214): the plan's monthly allowance on a meter."""

    async def set_allowance(
        self,
        meter: Meter,
        included: Decimal | None,
        *,
        behaviour: AllowanceBehaviour | None = None,
    ) -> object: ...


class SubscriptionService:
    """`SubscriptionService.on(ctx, session)`: the workspace's subscription, as system code."""

    def __init__(
        self,
        ctx: TenantContext,
        *,
        subscriptions: WorkspaceSubscriptionRepository,
        plans: BillingPlanRepository,
        tenants: TenantRepository,
        audit: AuditRepository,
        events: EventRepository,
        timers: TimerRepository,
        allowances: AllowanceSetter,
    ) -> None:
        # Always the system's work, whoever's transaction it runs in.
        self._ctx = TenantContext(tenant_id=ctx.tenant_id, actor_type=ActorType.SYSTEM)
        self._subs = subscriptions
        self._plans = plans
        self._tenants = tenants
        self._audit = audit
        self._events = events
        self._timers = timers
        self._allowances = allowances

    @classmethod
    def on(cls, ctx: TenantContext, session: DbSession) -> SubscriptionService:
        from app.services.ai_usage_service import AIUsageService

        system = TenantContext(tenant_id=ctx.tenant_id, actor_type=ActorType.SYSTEM)
        audit, events = AuditRepository(session), EventRepository(session)
        return cls(
            system,
            subscriptions=WorkspaceSubscriptionRepository(session),
            plans=BillingPlanRepository(session),
            tenants=TenantRepository(session),
            audit=audit,
            events=events,
            timers=TimerRepository(session),
            allowances=AIUsageService(
                system, AIUsageRepository(session), audit, events, UsageLimitRepository(session)
            ),
        )

    # ------------------------------------------------------------------ reads

    async def get(self) -> SubscriptionRead | None:
        row = await self._subs.get_mine()
        return SubscriptionRead.model_validate(row) if row is not None else None

    # ------------------------------------------------------------------ starting

    async def ensure_trial(self, plan_code: str | None = None) -> SubscriptionRead:
        """Start the trial of `plan_code` (default `BILLING_DEFAULT_PLAN`) when the workspace has
        no subscription; with a live one, return it unchanged (idempotent). A cancelled workspace
        is refused: it resubscribes through `reactivate`."""
        row = await self._subs.get_mine(lock=True)
        if row is not None:
            if row.status == _S.CANCELLED.value:
                refuse(_S.CANCELLED, Action.START_TRIAL)
            return SubscriptionRead.model_validate(row)
        code = plan_code or get_settings().billing_default_plan
        if code == EARLY_ACCESS_PLAN:
            # The free plan has no trial: `EarlyAccessService.ensure_cycle` starts it.
            refuse(None, Action.START_TRIAL)
        status = next_status(None, Action.START_TRIAL)
        plan = await self._plan(code)
        tenant = await self._tenants.get(self._ctx.tenant_id)
        base = tenant.base_currency if tenant is not None else FALLBACK_CURRENCY
        currency = await self._new_currency(plan, base)
        now = clock.now()
        row = await self._subs.add(
            WorkspaceSubscription(
                tenant_id=self._ctx.tenant_id,
                plan_code=plan.code,
                currency=currency,
                status=status.value,
                trial_ends_at=now + timedelta(days=plan.trial_days),
                provider=BillingProviderKey.FAKE.value,
            )
        )
        await self._apply_allowances(plan.code)
        await self._schedule_trial_end(row)
        return await self._record(row, Action.START_TRIAL, created=True)

    async def ensure_early_access(
        self, *, currency: str, period_start: datetime, period_end: datetime
    ) -> SubscriptionRead:
        """Put a workspace with no subscription on the free Early access plan (#707): active, no
        trial, the given period. With a subscription, return it unchanged (idempotent). The
        monthly credit grant stays in `EarlyAccessService`."""
        row = await self._subs.get_mine(lock=True)
        if row is not None:
            return SubscriptionRead.model_validate(row)
        status = next_status(None, Action.START_EARLY_ACCESS)
        row = await self._subs.add(
            WorkspaceSubscription(
                tenant_id=self._ctx.tenant_id,
                plan_code=EARLY_ACCESS_PLAN,
                currency=currency,
                status=status.value,
                provider=BillingProviderKey.FAKE.value,
                current_period_start=period_start,
                current_period_end=period_end,
            )
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=EARLY_ACCESS["audit_subscription_started"].format(
                plan=EARLY_ACCESS["plan_name"]
            ),
            changes={"plan_code": EARLY_ACCESS_PLAN, "status": status.value},
        )
        await self._events.append(
            self._ctx,
            type=EARLY_ACCESS_STARTED_EVENT,
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={"plan_code": EARLY_ACCESS_PLAN, "currency": currency},
        )
        log.info("early_access_subscription_started")
        await self._subs.refresh(row)
        return SubscriptionRead.model_validate(row)

    async def set_early_access_period(
        self, *, period_start: datetime, period_end: datetime
    ) -> SubscriptionRead:
        """The Early access cycle granted a new month: record that month as the current period."""
        row = await self._subs.get_mine(lock=True)
        if row is None or row.plan_code != EARLY_ACCESS_PLAN:
            refuse(_status(row), Action.RECORD_EARLY_ACCESS_PERIOD)
        _check_period(period_start, period_end)
        row.current_period_start = period_start
        row.current_period_end = period_end
        row.version += 1
        await self._subs.flush()
        await self._subs.refresh(row)
        return SubscriptionRead.model_validate(row)

    # ------------------------------------------------------------------ provider-driven steps

    async def activate(
        self,
        *,
        period_start: datetime,
        period_end: datetime,
        provider_customer_id: str | None = None,
        provider_subscription_id: str | None = None,
    ) -> SubscriptionRead:
        row, status = await self._locked(Action.ACTIVATE)
        _check_period(period_start, period_end)
        row.status = status.value
        row.current_period_start, row.current_period_end = period_start, period_end
        if provider_customer_id is not None:
            row.provider_customer_id = provider_customer_id
        if provider_subscription_id is not None:
            row.provider_subscription_id = provider_subscription_id
        await self._schedule_period_end(row)
        return await self._record(row, Action.ACTIVATE)

    async def renew(self, *, period_start: datetime, period_end: datetime) -> SubscriptionRead:
        row, status = await self._locked(Action.RENEW)
        _check_period(period_start, period_end)
        row.status = status.value
        row.current_period_start, row.current_period_end = period_start, period_end
        await self._schedule_period_end(row)
        return await self._record(row, Action.RENEW)

    async def payment_failed(self) -> SubscriptionRead:
        row, status = await self._locked(Action.PAYMENT_FAILED)
        await self._to_past_due(row, status)
        return await self._record(row, Action.PAYMENT_FAILED)

    async def payment_succeeded(
        self, *, period_start: datetime, period_end: datetime
    ) -> SubscriptionRead:
        row, status = await self._locked(Action.PAYMENT_SUCCEEDED)
        _check_period(period_start, period_end)
        row.status = status.value
        row.past_due_since = None
        row.current_period_start, row.current_period_end = period_start, period_end
        await self._schedule_period_end(row)
        return await self._record(row, Action.PAYMENT_SUCCEEDED)

    async def cancel(self, *, at_period_end: bool, reason: str) -> SubscriptionRead:
        action = Action.CANCEL_AT_PERIOD_END if at_period_end else Action.CANCEL_NOW
        row, status = await self._locked(action)
        if at_period_end:
            row.cancel_at_period_end = True
            # Armed again here under its own key: the period's timer may have fired already (as a
            # no-op, and a fired timer stays fired) or never existed. Its dedupe key makes a
            # repeated cancel harmless, and a second timer at the same time finds nothing to do.
            await self._schedule_period_end(row, suffix="cancel")
        else:
            await self._to_cancelled(row, status)
        return await self._record(row, action, extra={"reason": reason[:500]})

    # ------------------------------------------------------------------ plans

    async def change_plan(self, plan_code: str, *, currency: str | None = None) -> SubscriptionRead:
        row, status = await self._locked(Action.CHANGE_PLAN)
        plan = await self._plan(plan_code)
        target = (currency or row.currency).upper()
        await self._require_price(plan.code, target)
        before = row.plan_code
        row.plan_code, row.currency, row.status = plan.code, target, status.value
        await self._apply_allowances(plan.code)
        return await self._record(row, Action.CHANGE_PLAN, extra={"from_plan": before})

    async def reactivate(self, plan_code: str) -> SubscriptionRead:
        """Ops only: a cancelled workspace resubscribes, active from now for one interval."""
        row, status = await self._locked(Action.REACTIVATE)
        plan = await self._plan(plan_code)
        await self._require_price(plan.code, row.currency)
        now = clock.now()
        row.plan_code, row.status = plan.code, status.value
        row.cancel_at_period_end = False
        row.cancelled_at = None
        row.past_due_since = None
        row.current_period_start, row.current_period_end = now, add_interval(now, plan.interval)
        await self._apply_allowances(plan.code)
        await self._schedule_period_end(row)
        return await self._record(row, Action.REACTIVATE)

    # ------------------------------------------------------------------ timers (idempotent)

    async def on_trial_end(self) -> bool:
        """`billing.trial_end`: a trial that ran out without `activate` goes past due (or is
        cancelled when a cancel at the period end was asked for). False: nothing to do."""
        row = await self._subs.get_mine(lock=True)
        now = clock.now()
        if (
            row is None
            or row.status != _S.TRIALING.value
            or row.trial_ends_at is None
            or row.trial_ends_at > now
        ):
            return False
        if row.cancel_at_period_end:
            await self._to_cancelled(row, next_status(_S.TRIALING, Action.PERIOD_END))
            await self._record(row, Action.PERIOD_END)
            return True
        await self._to_past_due(row, next_status(_S.TRIALING, Action.TRIAL_END))
        await self._record(row, Action.TRIAL_END)
        return True

    async def on_grace_end(self) -> bool:
        """`billing.grace_end`: still past due after the grace days, so cancelled."""
        row = await self._subs.get_mine(lock=True)
        grace = timedelta(days=get_settings().billing_past_due_grace_days)
        if (
            row is None
            or row.status != _S.PAST_DUE.value
            or row.past_due_since is None
            or row.past_due_since + grace > clock.now()
        ):
            return False
        await self._to_cancelled(row, next_status(_S.PAST_DUE, Action.GRACE_END))
        await self._record(row, Action.GRACE_END)
        return True

    async def on_period_end(self) -> bool:
        """`billing.period_end`: a subscription set to cancel at its period end is cancelled."""
        row = await self._subs.get_mine(lock=True)
        if (
            row is None
            or row.status not in (_S.ACTIVE.value, _S.TRIALING.value)
            or not row.cancel_at_period_end
            or row.current_period_end is None
            or row.current_period_end > clock.now()
        ):
            return False
        await self._to_cancelled(row, next_status(_S(row.status), Action.PERIOD_END))
        await self._record(row, Action.PERIOD_END)
        return True

    # ------------------------------------------------------------------ helpers

    async def _locked(self, action: Action) -> tuple[WorkspaceSubscription, SubscriptionStatus]:
        """The locked row and the status `action` moves it to (status checked first)."""
        row = await self._subs.get_mine(lock=True)
        target = next_status(_status(row), action)
        assert row is not None  # next_status refuses every action but a start on no row
        return row, target

    async def _plan(self, code: str) -> BillingPlan:
        plan = await self._plans.get(code)
        if plan is None or plan.archived_at is not None:
            raise NotFoundError(
                BILLING_LIFECYCLE["plan_not_found"].format(plan=code),
                details={"code": "plan_not_found", "plan_code": code},
            )
        return plan

    async def _require_price(self, code: str, currency: str) -> None:
        if await self._plans.price(code, currency, clock.now().date()) is None:
            raise UnprocessableError(
                BILLING_LIFECYCLE["price_missing"].format(plan=code, currency=currency),
                details={"code": "price_missing", "plan_code": code, "currency": currency},
            )

    async def _new_currency(self, plan: BillingPlan, base: str) -> str:
        today = clock.now().date()
        for currency in dict.fromkeys((base.upper(), FALLBACK_CURRENCY)):
            if await self._plans.price(plan.code, currency, today) is not None:
                return currency
        await self._require_price(plan.code, base.upper())
        return base.upper()  # pragma: no cover - _require_price raised

    async def _apply_allowances(self, code: str) -> None:
        """Each `meter:<m>` entitlement of the plan becomes the workspace's allowance on `m`
        (NULL = no allowance); a meter the plan has no entitlement for is cleared to NULL, never
        left at the old plan's value. Each meter keeps its chosen pause/continue behaviour."""
        included: dict[Meter, Decimal | None] = dict.fromkeys(Meter)
        for entitlement in await self._plans.entitlements(code):
            if entitlement.key.startswith(METER_PREFIX):
                included[Meter(entitlement.key.removeprefix(METER_PREFIX))] = entitlement.int_value
        for meter, value in included.items():
            await self._allowances.set_allowance(meter, value, behaviour=None)

    async def _to_past_due(self, row: WorkspaceSubscription, status: SubscriptionStatus) -> None:
        now = clock.now()
        row.status = status.value
        row.past_due_since = now
        grace = timedelta(days=get_settings().billing_past_due_grace_days)
        await self._schedule(GRACE_END_TIMER, row, now + grace, key=now.isoformat())

    async def _to_cancelled(self, row: WorkspaceSubscription, status: SubscriptionStatus) -> None:
        row.status = status.value
        row.cancelled_at = clock.now()
        row.cancel_at_period_end = False
        await self._timers.cancel_for_subject(SUBJECT, row.id)

    async def _schedule_trial_end(self, row: WorkspaceSubscription) -> None:
        if row.trial_ends_at is not None:
            await self._schedule(TRIAL_END_TIMER, row, row.trial_ends_at, key=None)

    async def _schedule_period_end(self, row: WorkspaceSubscription, *, suffix: str = "") -> None:
        if row.current_period_end is not None and row.current_period_start is not None:
            key = row.current_period_start.isoformat() + (f":{suffix}" if suffix else "")
            await self._schedule(PERIOD_END_TIMER, row, row.current_period_end, key=key)

    async def _schedule(
        self, kind: str, row: WorkspaceSubscription, due_at: datetime, *, key: str | None
    ) -> None:
        # One timer per subscription and kind, and per period (period end) or past-due spell
        # (grace end): a changed date in the same one moves the pending timer; a fired timer
        # stays fired, so a later period or spell gets its own.
        dedupe = f"{kind}:{row.id}" + (f":{key}" if key else "")
        await self._timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=kind,
            subject_type=SUBJECT,
            subject_id=row.id,
            due_at=due_at,
            payload={"due_at": due_at.isoformat()},
            dedupe_key=dedupe,
        )

    async def _record(
        self,
        row: WorkspaceSubscription,
        action: Action,
        *,
        created: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> SubscriptionRead:
        if not created:
            row.version += 1
        await self._subs.flush()
        name = EVENT_NAMES[action]
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE if created else AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=row.id,
            summary=BILLING_LIFECYCLE["audit_summary"].format(
                transition=name.replace("_", " "), plan=row.plan_code, status=row.status
            )[:500],
            changes={
                "action": action.value,
                "plan_code": row.plan_code,
                "status": row.status,
                **(extra or {}),
            },
        )
        await self._events.append(
            self._ctx,
            type=event_type(action),
            subject_type=SUBJECT,
            subject_id=row.id,
            payload={
                "plan_code": row.plan_code,
                "status": row.status,
                "period_end": (
                    row.current_period_end.isoformat() if row.current_period_end else None
                ),
                "actor": self._ctx.actor_type.value,
            },
        )
        log.info("subscription_transition", action=action.value, status=row.status)
        await self._subs.refresh(row)
        return SubscriptionRead.model_validate(row)


def _status(row: WorkspaceSubscription | None) -> SubscriptionStatus | None:
    return SubscriptionStatus(row.status) if row is not None else None


def _check_period(start: datetime, end: datetime) -> None:
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        raise UnprocessableError(
            BILLING_LIFECYCLE["period_invalid"],
            details={"code": "subscription_period_invalid"},
        )
