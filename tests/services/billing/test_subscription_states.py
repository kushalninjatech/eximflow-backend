"""The subscription state machine (#187), hermetic: every state x action pair against the ticket's
table, with fakes for the repositories, plus the single-writer guard."""

from __future__ import annotations

import ast
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import clock, copy
from app.core.ai_usage import Meter
from app.core.billing_constants import EARLY_ACCESS_PLAN, SubscriptionStatus
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.models.billing import BillingPlan, BillingPlanEntitlement, WorkspaceSubscription
from app.services.billing.subscriptions import (
    BILLING_TIMER_KINDS,
    GRACE_END_TIMER,
    PERIOD_END_TIMER,
    TRIAL_END_TIMER,
    Action,
    SubscriptionService,
    add_interval,
)

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
P0, P1 = NOW, NOW + timedelta(days=30)
S = SubscriptionStatus
D = Decimal

# ---------------------------------------------------------------- fakes


@dataclass
class FakeSubscriptions:
    row: WorkspaceSubscription | None = None
    locks: int = 0

    async def get_mine(self, *, lock: bool = False) -> WorkspaceSubscription | None:
        self.locks += int(lock)
        return self.row

    async def add(self, obj: WorkspaceSubscription) -> WorkspaceSubscription:
        obj.id = uuid.uuid4()
        obj.version = 1
        obj.cancel_at_period_end = bool(obj.cancel_at_period_end)
        obj.extra_seats = 0
        obj.created_at = obj.updated_at = clock.now()
        self.row = obj
        return obj

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: WorkspaceSubscription) -> None:
        return None


METERS_GROWTH = {m: D(1000) for m in Meter}


@dataclass
class FakePlans:
    prices: set[tuple[str, str]] = field(
        default_factory=lambda: {
            ("growth", "USD"),
            ("growth", "INR"),
            ("scale", "USD"),
            ("scale", "INR"),
            ("lite", "INR"),
            (EARLY_ACCESS_PLAN, "USD"),
            (EARLY_ACCESS_PLAN, "INR"),
        }
    )

    async def get(self, code: str) -> BillingPlan | None:
        if code not in ("growth", "scale", "lite", "retired", EARLY_ACCESS_PLAN):
            return None
        return BillingPlan(
            code=code,
            name=code.title(),
            interval="month",
            trial_days=0 if code == EARLY_ACCESS_PLAN else 14,
            archived_at=NOW if code == "retired" else None,
        )

    async def price(self, code: str, currency: str, on: date) -> object | None:
        return object() if (code, currency.upper()) in self.prices else None

    async def entitlements(self, code: str) -> list[BillingPlanEntitlement]:
        rows = [BillingPlanEntitlement(plan_code=code, key="seats_included", int_value=D(10))]
        if code == "lite":  # a plan that names one meter only
            key = f"meter:{Meter.AI_DRAFTS.value}"
            return [*rows, BillingPlanEntitlement(plan_code=code, key=key, int_value=D(50))]
        for meter in Meter:
            value = None if code == "scale" else METERS_GROWTH[meter]
            rows.append(
                BillingPlanEntitlement(plan_code=code, key=f"meter:{meter.value}", int_value=value)
            )
        return rows if code != EARLY_ACCESS_PLAN else []


@dataclass
class FakeTenants:
    currency: str = "INR"

    async def get(self, tenant_id: uuid.UUID) -> object:
        return SimpleNamespace(id=tenant_id, base_currency=self.currency)


@dataclass
class FakeLog:
    rows: list[dict[str, Any]] = field(default_factory=list)

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        assert ctx.actor_type is ActorType.SYSTEM
        self.rows.append(kw)

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        assert ctx.actor_type is ActorType.SYSTEM
        self.rows.append(kw)


@dataclass
class FakeTimers:
    by_key: dict[str, dict[str, Any]] = field(default_factory=dict)
    cancelled: int = 0

    async def schedule(self, **kw: Any) -> None:
        existing = self.by_key.get(kw["dedupe_key"])
        if existing is None or existing["status"] == "pending":
            self.by_key[kw["dedupe_key"]] = {**kw, "status": "pending"}

    async def cancel_for_subject(self, subject_type: str, subject_id: uuid.UUID) -> int:
        n = 0
        for timer in self.by_key.values():
            if timer["status"] == "pending":
                timer["status"] = "cancelled"
                n += 1
        self.cancelled += n
        return n


@dataclass
class FakeAllowances:
    # meter -> (included, behaviour passed)
    set: dict[Meter, tuple[Decimal | None, object]] = field(default_factory=dict)

    async def set_allowance(
        self, meter: Meter, included: Decimal | None, *, behaviour: object = None
    ) -> None:
        self.set[meter] = (included, behaviour)


@dataclass
class Harness:
    service: SubscriptionService
    subs: FakeSubscriptions
    plans: FakePlans
    audit: FakeLog
    events: FakeLog
    timers: FakeTimers
    allowances: FakeAllowances

    @property
    def row(self) -> WorkspaceSubscription:
        assert self.subs.row is not None
        return self.subs.row

    def event_types(self) -> list[str]:
        return [e["type"] for e in self.events.rows]

    def pending(self, kind: str) -> list[dict[str, Any]]:
        return [
            t for t in self.timers.by_key.values() if t["kind"] == kind and t["status"] == "pending"
        ]


def harness(row: WorkspaceSubscription | None = None, currency: str = "INR") -> Harness:
    subs, plans, audit, events = FakeSubscriptions(row), FakePlans(), FakeLog(), FakeLog()
    timers, allowances = FakeTimers(), FakeAllowances()
    service = SubscriptionService(
        TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4()),
        subscriptions=subs,  # type: ignore[arg-type]
        plans=plans,  # type: ignore[arg-type]
        tenants=FakeTenants(currency),  # type: ignore[arg-type]
        audit=audit,  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
        timers=timers,  # type: ignore[arg-type]
        allowances=allowances,
    )
    return Harness(service, subs, plans, audit, events, timers, allowances)


def make_row(status: S, **fields: Any) -> WorkspaceSubscription:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": uuid.uuid4(),
        "plan_code": "growth",
        "currency": "INR",
        "status": status.value,
        "trial_ends_at": NOW - timedelta(days=1),
        "current_period_start": NOW - timedelta(days=30),
        "current_period_end": NOW - timedelta(minutes=1),
        "cancel_at_period_end": False,
        "cancelled_at": NOW - timedelta(days=2) if status is S.CANCELLED else None,
        "past_due_since": NOW - timedelta(days=15) if status is S.PAST_DUE else None,
        "extra_seats": 0,
        "billing_email": None,
        "tax_registration_id": None,
        "provider": "fake",
        "version": 3,
        "created_at": NOW - timedelta(days=60),
        "updated_at": NOW - timedelta(days=1),
    }
    values.update(fields)
    return WorkspaceSubscription(**values)


@pytest.fixture(autouse=True)
def _frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "billing_past_due_grace_days", 14)
    monkeypatch.setattr(get_settings(), "billing_default_plan", "growth")


# ---------------------------------------------------------------- AC2: the table, exhaustively

ACTIONS: dict[Action, Any] = {
    Action.START_TRIAL: lambda s: s.ensure_trial("growth"),
    Action.ACTIVATE: lambda s: s.activate(period_start=P0, period_end=P1),
    Action.RENEW: lambda s: s.renew(period_start=P0, period_end=P1),
    Action.PAYMENT_FAILED: lambda s: s.payment_failed(),
    Action.PAYMENT_SUCCEEDED: lambda s: s.payment_succeeded(period_start=P0, period_end=P1),
    Action.CANCEL_AT_PERIOD_END: lambda s: s.cancel(at_period_end=True, reason="moving on"),
    Action.CANCEL_NOW: lambda s: s.cancel(at_period_end=False, reason="moving on"),
    Action.CHANGE_PLAN: lambda s: s.change_plan("scale"),
    Action.REACTIVATE: lambda s: s.reactivate("growth"),
}

NOOP = "noop"  # ensure_trial on a live subscription: idempotent, nothing written
# The ticket's table, written out independently of `TRANSITIONS`: (state, action) -> (next, event).
EXPECTED: dict[tuple[S | None, Action], tuple[S, str] | str] = {
    (None, Action.START_TRIAL): (S.TRIALING, "trial_started"),
    (S.TRIALING, Action.START_TRIAL): NOOP,
    (S.ACTIVE, Action.START_TRIAL): NOOP,
    (S.PAST_DUE, Action.START_TRIAL): NOOP,
    (S.TRIALING, Action.ACTIVATE): (S.ACTIVE, "activated"),
    (S.ACTIVE, Action.RENEW): (S.ACTIVE, "renewed"),
    (S.ACTIVE, Action.PAYMENT_FAILED): (S.PAST_DUE, "past_due"),
    (S.PAST_DUE, Action.PAYMENT_SUCCEEDED): (S.ACTIVE, "recovered"),
    (S.TRIALING, Action.CANCEL_AT_PERIOD_END): (S.TRIALING, "cancel_scheduled"),
    (S.ACTIVE, Action.CANCEL_AT_PERIOD_END): (S.ACTIVE, "cancel_scheduled"),
    (S.PAST_DUE, Action.CANCEL_AT_PERIOD_END): (S.PAST_DUE, "cancel_scheduled"),
    (S.TRIALING, Action.CANCEL_NOW): (S.CANCELLED, "cancelled"),
    (S.ACTIVE, Action.CANCEL_NOW): (S.CANCELLED, "cancelled"),
    (S.PAST_DUE, Action.CANCEL_NOW): (S.CANCELLED, "cancelled"),
    (S.TRIALING, Action.CHANGE_PLAN): (S.TRIALING, "plan_changed"),
    (S.ACTIVE, Action.CHANGE_PLAN): (S.ACTIVE, "plan_changed"),
    (S.PAST_DUE, Action.CHANGE_PLAN): (S.PAST_DUE, "plan_changed"),
    (S.CANCELLED, Action.REACTIVATE): (S.ACTIVE, "reactivated"),
}
STATES: list[S | None] = [None, *S]


@pytest.mark.parametrize("action", list(ACTIONS), ids=lambda a: a.value)
@pytest.mark.parametrize("state", STATES, ids=lambda s: s.value if s else "none")
async def test_ac2_transition_table(state: S | None, action: Action) -> None:
    h = harness(make_row(state) if state is not None else None)
    before = h.subs.row.version if h.subs.row is not None else None
    expected = EXPECTED.get((state, action))
    if expected is None:
        with pytest.raises(ConflictError) as err:
            await ACTIONS[action](h.service)
        assert err.value.details == {
            "code": "subscription_transition_invalid",
            "status": state.value if state else None,
            "action": action.value,
        }
        assert err.value.http_status == 409
        assert h.events.rows == []
        assert h.audit.rows == []
        if state is not None:
            assert (h.row.status, h.row.version) == (state.value, before)
        return
    read = await ACTIONS[action](h.service)
    if expected == NOOP:
        assert state is not None
        assert read.status is state
        assert h.row.version == before
        assert h.events.rows == []
        assert h.audit.rows == []
        return
    assert isinstance(expected, tuple)
    status, name = expected
    assert read.status is status
    assert h.row.status == status.value
    assert h.event_types() == [f"billing.subscription.{name}"]
    payload = h.events.rows[0]["payload"]
    assert set(payload) == {"plan_code", "status", "period_end", "actor"}
    assert (payload["status"], payload["actor"]) == (status.value, "system")
    assert len(h.audit.rows) == 1
    assert h.audit.rows[0]["subject_type"] == "workspace_subscription"
    assert h.row.version == (1 if state is None else before + 1)  # type: ignore[operator]


async def test_ac2_transition_fields() -> None:
    h = harness()
    await h.service.ensure_trial()  # BILLING_DEFAULT_PLAN (growth here)
    assert (h.row.plan_code, h.row.currency, h.row.trial_ends_at) == (
        "growth",
        "INR",
        NOW + timedelta(days=14),
    )
    await h.service.activate(period_start=P0, period_end=P1, provider_subscription_id="sub_1")
    assert (h.row.current_period_end, h.row.provider_subscription_id) == (P1, "sub_1")
    assert h.pending(PERIOD_END_TIMER)[0]["due_at"] == P1
    await h.service.payment_failed()
    assert h.row.past_due_since == NOW
    assert h.pending(GRACE_END_TIMER)[0]["due_at"] == NOW + timedelta(days=14)
    await h.service.payment_succeeded(period_start=P1, period_end=P1 + timedelta(days=30))
    assert h.row.past_due_since is None
    await h.service.cancel(at_period_end=True, reason="too dear")
    assert h.row.cancel_at_period_end is True
    assert h.audit.rows[-1]["changes"]["reason"] == "too dear"
    await h.service.cancel(at_period_end=False, reason="now")
    assert (h.row.status, h.row.cancelled_at, h.row.cancel_at_period_end) == (
        "cancelled",
        NOW,
        False,
    )
    assert all(t["status"] != "pending" for t in h.timers.by_key.values())
    read = await h.service.reactivate("scale")
    assert (read.plan_code, read.status, read.cancelled_at) == ("scale", S.ACTIVE, None)
    assert (read.current_period_start, read.current_period_end) == (NOW, add_interval(NOW, "month"))


async def test_period_must_be_ordered_and_aware() -> None:
    h = harness(make_row(S.TRIALING))
    with pytest.raises(UnprocessableError) as err:
        await h.service.activate(period_start=P1, period_end=P0)
    assert err.value.details == {"code": "subscription_period_invalid"}
    with pytest.raises(UnprocessableError):
        await h.service.activate(period_start=P0.replace(tzinfo=None), period_end=P1)


async def test_trial_currency_falls_back_to_usd() -> None:
    h = harness(currency="EUR")
    read = await h.service.ensure_trial("growth")
    assert read.currency == "USD"


async def test_early_access_is_not_a_trial() -> None:
    h = harness()
    with pytest.raises(ConflictError):
        await h.service.ensure_trial(EARLY_ACCESS_PLAN)
    read = await h.service.ensure_early_access(currency="INR", period_start=P0, period_end=P1)
    assert (read.plan_code, read.status, read.trial_ends_at) == (EARLY_ACCESS_PLAN, S.ACTIVE, None)
    assert h.event_types() == ["subscription.started"]
    # Idempotent; the cycle then records its month.
    await h.service.ensure_early_access(currency="INR", period_start=P0, period_end=P1)
    assert len(h.events.rows) == 1
    nxt = P1 + timedelta(days=31)
    read = await h.service.set_early_access_period(period_start=P1, period_end=nxt)
    assert (read.current_period_start, read.current_period_end, read.version) == (P1, nxt, 2)


# ---------------------------------------------------------------- AC3, AC4, AC6: timers


async def test_ac3_trial_end_timer() -> None:
    h = harness()
    await h.service.ensure_trial("growth")
    assert [t["due_at"] for t in h.pending(TRIAL_END_TIMER)] == [NOW + timedelta(days=14)]
    assert await h.service.on_trial_end() is False  # not due yet
    with clock.frozen_at(NOW + timedelta(days=14)):
        assert await h.service.on_trial_end() is True
        assert (h.row.status, h.row.past_due_since) == ("past_due", NOW + timedelta(days=14))
        assert h.pending(GRACE_END_TIMER)[0]["due_at"] == NOW + timedelta(days=28)
    # After activation the timer does nothing.
    h2 = harness(make_row(S.TRIALING))
    await h2.service.activate(period_start=P0, period_end=P1)
    events = len(h2.events.rows)
    assert await h2.service.on_trial_end() is False
    assert (h2.row.status, len(h2.events.rows)) == ("active", events)


async def test_trial_end_with_cancel_scheduled_cancels() -> None:
    h = harness(make_row(S.TRIALING, cancel_at_period_end=True))
    assert await h.service.on_trial_end() is True
    assert h.row.status == "cancelled"
    assert h.event_types() == ["billing.subscription.cancelled"]


async def test_ac4_grace_end_timer() -> None:
    h = harness(make_row(S.PAST_DUE, past_due_since=NOW - timedelta(days=13)))
    assert await h.service.on_grace_end() is False  # 13 of 14 days
    with clock.frozen_at(NOW + timedelta(days=1)):
        assert await h.service.on_grace_end() is True
    assert h.row.status == "cancelled"
    assert h.event_types() == ["billing.subscription.cancelled"]
    # A payment that arrived first makes the timer a no-op.
    h2 = harness(make_row(S.PAST_DUE))
    await h2.service.payment_succeeded(period_start=P0, period_end=P1)
    assert await h2.service.on_grace_end() is False
    assert (h2.row.status, h2.event_types()) == ("active", ["billing.subscription.recovered"])


async def test_period_end_timer() -> None:
    h = harness(make_row(S.ACTIVE))
    assert await h.service.on_period_end() is False  # no cancel asked for
    await h.service.cancel(at_period_end=True, reason="r")
    assert await h.service.on_period_end() is True
    assert h.row.status == "cancelled"


@pytest.mark.parametrize("state", list(S), ids=lambda s: s.value)
async def test_ac6_timer_idempotent(state: S) -> None:
    h = harness(make_row(state, cancel_at_period_end=state is not S.CANCELLED))
    for step in (h.service.on_trial_end, h.service.on_grace_end, h.service.on_period_end):
        await step()
    first = (h.row.status, h.row.version, len(h.events.rows), len(h.audit.rows))
    for step in (h.service.on_trial_end, h.service.on_grace_end, h.service.on_period_end):
        assert await step() is False
    assert (h.row.status, h.row.version, len(h.events.rows), len(h.audit.rows)) == first


async def test_dedupe_keys_per_period_and_past_due_spell() -> None:
    h = harness(make_row(S.ACTIVE))
    await h.service.renew(period_start=P0, period_end=P1)
    await h.service.renew(period_start=P0, period_end=P1 + timedelta(days=1))  # same period moved
    assert [t["due_at"] for t in h.pending(PERIOD_END_TIMER)] == [P1 + timedelta(days=1)]
    await h.service.payment_failed()
    await h.service.payment_succeeded(period_start=P1, period_end=P1 + timedelta(days=30))
    with clock.frozen_at(NOW + timedelta(days=40)):
        await h.service.payment_failed()
    assert len([t for t in h.timers.by_key.values() if t["kind"] == GRACE_END_TIMER]) == 2


# ---------------------------------------------------------------- AC5: plans and allowances


async def test_ac5_change_plan_applies_allowances() -> None:
    h = harness(make_row(S.ACTIVE))
    await h.service.change_plan("scale")
    assert h.allowances.set == {m: (None, None) for m in Meter}  # NULL; behaviour kept
    await h.service.change_plan("growth")
    assert h.allowances.set == {m: (D(1000), None) for m in Meter}
    assert h.row.plan_code == "growth"


async def test_ac5_price_missing() -> None:
    h = harness(make_row(S.ACTIVE))
    with pytest.raises(UnprocessableError) as err:
        await h.service.change_plan("scale", currency="EUR")
    assert err.value.details is not None
    assert err.value.details["code"] == "price_missing"
    assert err.value.http_status == 422
    assert (h.row.plan_code, h.allowances.set, h.events.rows) == ("growth", {}, [])


@pytest.mark.parametrize("code", ["platinum", "retired"])
async def test_plan_not_found(code: str) -> None:
    h = harness(make_row(S.ACTIVE))
    with pytest.raises(NotFoundError) as err:
        await h.service.change_plan(code)
    assert err.value.details is not None
    assert err.value.details["code"] == "plan_not_found"


# ---------------------------------------------------------------- wiring and the single writer


def test_add_interval_clamps_the_day() -> None:
    assert add_interval(datetime(2027, 1, 31, tzinfo=UTC), "month") == datetime(
        2027, 2, 28, tzinfo=UTC
    )
    assert add_interval(datetime(2026, 12, 15, tzinfo=UTC), "month").month == 1
    assert add_interval(datetime(2028, 2, 29, tzinfo=UTC), "year") == datetime(
        2029, 2, 28, tzinfo=UTC
    )


def test_billing_timers_are_registered_and_labelled() -> None:
    from app.services.timer_handlers import default_registry

    assert set(BILLING_TIMER_KINDS) <= default_registry().kinds()
    for kind in BILLING_TIMER_KINDS:
        assert copy.TIMER_KIND_LABELS[kind]


def test_only_subscription_service_constructs_workspace_subscription() -> None:
    allowed = ROOT / "app/services/billing/subscriptions.py"
    offenders: list[str] = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path == allowed or path == ROOT / "app/models/billing.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
                if name == "WorkspaceSubscription":
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == []


# ---------------------------------------------------------------- review fixes


async def test_change_plan_clears_meters_the_plan_does_not_name() -> None:
    h = harness(make_row(S.ACTIVE))
    await h.service.change_plan("growth")
    assert h.allowances.set == {m: (D(1000), None) for m in Meter}
    await h.service.change_plan("lite")
    expected = {m: (None, None) for m in Meter} | {Meter.AI_DRAFTS: (D(50), None)}
    assert h.allowances.set == expected


async def test_cancel_at_period_end_arms_the_period_end_when_no_timer_exists() -> None:
    end = NOW + timedelta(days=3)
    h = harness(make_row(S.ACTIVE, current_period_end=end))
    assert h.timers.by_key == {}
    await h.service.cancel(at_period_end=True, reason="season over")
    assert [t["due_at"] for t in h.pending(PERIOD_END_TIMER)] == [end]
    with clock.frozen_at(end + timedelta(seconds=1)):
        assert await h.service.on_period_end() is True
    assert h.row.status == "cancelled"


async def test_cancel_at_period_end_arms_again_after_the_period_timer_fired() -> None:
    end = NOW + timedelta(days=3)
    row = make_row(S.ACTIVE, current_period_end=end)
    h = harness(row)
    await h.service.renew(period_start=row.current_period_start, period_end=end)
    # The period's timer already fired (a no-op: no cancel was asked for then).
    for timer in h.timers.by_key.values():
        timer["status"] = "fired"
    await h.service.cancel(at_period_end=True, reason="season over")
    assert [t["due_at"] for t in h.pending(PERIOD_END_TIMER)] == [end]
    # A repeated cancel adds nothing.
    await h.service.cancel(at_period_end=True, reason="again")
    assert len(h.pending(PERIOD_END_TIMER)) == 1


async def test_period_refusal_has_its_own_copy() -> None:
    h = harness(make_row(S.ACTIVE))  # on growth, not Early access
    with pytest.raises(ConflictError) as err:
        await h.service.set_early_access_period(period_start=P0, period_end=P1)
    assert err.value.details is not None
    assert err.value.details["action"] == "record_early_access_period"
    assert "Early access month" in err.value.message
