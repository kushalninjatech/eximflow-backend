"""`UsageMeter` and `AIUsageService` with an in-memory repository (ADR 0214): the order of the
record steps, duplicates, overage, notices, the overview's arithmetic and states, the CSV export
and the behaviour choice."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.core import clock
from app.core.ai_usage import AllowanceBehaviour, AllowanceStatus, Meter, usage_key
from app.core.constants import ActorType
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.tenancy import TenantContext
from app.models.ai_usage import AIUsageAllowance, AIUsageEvent, AIUsageMonthly
from app.services import ai_usage_service as module
from app.services.ai_usage_service import AIUsageService, UsageMeter

D = Decimal
NOW = datetime(2027, 1, 31, 20, 0, tzinfo=UTC)  # 1 Feb 01:30 in India


class FakeRepo:
    def __init__(self, zone: str = "UTC") -> None:
        self.zone = zone
        self.calls: list[str] = []
        self.stored: list[AIUsageEvent] = []
        self.months: dict[tuple[date, str], AIUsageMonthly] = {}
        self.rows: dict[str, AIUsageAllowance] = {}

    async def time_zone(self, tenant_id: uuid.UUID) -> str:
        return self.zone

    async def lock_key(self, tenant_id: uuid.UUID, key: str) -> None:
        self.calls.append(f"lock:{key}")

    async def by_key(self, key: str) -> AIUsageEvent | None:
        return next((e for e in self.stored if e.idempotency_key == key), None)

    async def monthly_for_update(
        self, tenant_id: uuid.UUID, period: date, meter: Meter
    ) -> AIUsageMonthly:
        self.calls.append(f"monthly:{meter.value}")
        return self.months.setdefault(
            (period, meter.value),
            AIUsageMonthly(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                period=period,
                meter=meter.value,
                quantity=D(0),
                overage_quantity=D(0),
                events=0,
            ),
        )

    async def monthly_row(self, period: date, meter: Meter) -> AIUsageMonthly | None:
        return self.months.get((period, meter.value))

    async def monthly(self, period: date) -> list[AIUsageMonthly]:
        return [m for (p, _), m in self.months.items() if p == period]

    async def add_event(self, event: AIUsageEvent) -> AIUsageEvent:
        self.calls.append("event")
        event.id = uuid.uuid4()
        self.stored.append(event)
        return event

    async def allowance(self, meter: Meter, *, lock: bool = False) -> AIUsageAllowance | None:
        return self.rows.get(meter.value)

    async def allowances(self) -> list[AIUsageAllowance]:
        return list(self.rows.values())

    async def add_allowance(self, row: AIUsageAllowance) -> AIUsageAllowance:
        row.id = uuid.uuid4()
        self.rows[row.meter] = row
        return row

    async def count_events(self, period: date, meter: Meter | None = None) -> int:
        return len(await self.events_for(period, meter))

    async def events_for(self, period: date, meter: Meter | None) -> list[AIUsageEvent]:
        return [
            e
            for e in self.stored
            if e.period == period and (meter is None or e.meter == meter.value)
        ]

    async def events(
        self, period: date, meter: Meter | None = None, *, limit: int
    ) -> list[AIUsageEvent]:
        return (await self.events_for(period, meter))[:limit]

    async def flush(self) -> None:
        self.calls.append("flush")


class Recorder:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.items.append({"ctx": ctx, **kw})

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.items.append({"ctx": ctx, **kw})


def meter(repo: FakeRepo, events: Recorder, tenant: TenantContext) -> UsageMeter:
    return UsageMeter(tenant, repo, events)  # type: ignore[arg-type]


def allowance(repo: FakeRepo, m: Meter, included: int | None, behaviour: str = "pause") -> None:
    repo.rows[m.value] = AIUsageAllowance(
        id=uuid.uuid4(),
        meter=m.value,
        included_quantity=D(included) if included is not None else None,
        behaviour=behaviour,
    )


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- UsageMeter


async def test_record_locks_the_key_before_anything_else(tenant_a: TenantContext) -> None:
    repo, events = FakeRepo(), Recorder()
    key = usage_key(Meter.DOCUMENT_PAGES_READ, "extraction_run", uuid.uuid4())
    out = await meter(repo, events, tenant_a).record(Meter.DOCUMENT_PAGES_READ, 3, key)
    assert repo.calls == [f"lock:{key}", "monthly:document_pages_read", "event", "flush"]
    assert not out.duplicate
    assert out.quantity == D(3)
    assert out.used == D(3)
    assert out.period == date(2027, 1, 1)
    [e] = repo.stored
    assert (e.unit, e.actor_type, e.occurred_at) == ("page", "human", NOW)


async def test_duplicates_add_nothing(tenant_a: TenantContext) -> None:
    repo, events = FakeRepo(), Recorder()
    key = usage_key(Meter.MESSAGES_ANALYSED, "message", uuid.uuid4())
    m = meter(repo, events, tenant_a)
    first = await m.record(Meter.MESSAGES_ANALYSED, 1, key)
    again = await m.record(Meter.MESSAGES_ANALYSED, 1, key)
    assert again.duplicate
    assert again.event_id == first.event_id
    assert len(repo.stored) == 1
    assert repo.months[(date(2027, 1, 1), "messages_analysed")].events == 1


async def test_the_period_follows_the_workspace_zone(tenant_a: TenantContext) -> None:
    repo = FakeRepo("Asia/Kolkata")
    m = meter(repo, Recorder(), tenant_a)
    assert await m.period() == date(2027, 2, 1)
    out = await m.record(Meter.ASSISTANT_QUESTIONS, 1, usage_key(Meter.ASSISTANT_QUESTIONS, 1))
    assert out.period == date(2027, 2, 1)


@pytest.mark.parametrize(
    "key",
    ["messages_analysed:x", "document_pages_read", "x" * 300, "document_pages_read:" + "x" * 190],
)
async def test_keys_must_start_with_their_meter_and_fit(tenant_a: TenantContext, key: str) -> None:
    with pytest.raises(ValueError, match="must start with"):
        await meter(FakeRepo(), Recorder(), tenant_a).record(Meter.DOCUMENT_PAGES_READ, 1, key)


async def test_bad_quantities_never_reach_the_repository(tenant_a: TenantContext) -> None:
    repo = FakeRepo()
    with pytest.raises(ValueError, match="positive"):
        await meter(repo, Recorder(), tenant_a).record(
            Meter.DOCUMENT_PAGES_READ, 0, "document_pages_read:x"
        )
    assert repo.calls == []


async def test_overage_and_notices(tenant_a: TenantContext) -> None:
    repo, events = FakeRepo(), Recorder()
    allowance(repo, Meter.DOCUMENT_PAGES_READ, 10, "continue")
    m = meter(repo, events, tenant_a)
    outs = [
        await m.record(Meter.DOCUMENT_PAGES_READ, 4, usage_key(Meter.DOCUMENT_PAGES_READ, n))
        for n in range(4)
    ]
    assert [o.overage for o in outs] == [D(0), D(0), D(2), D(4)]
    assert [o.warned for o in outs] == [False, True, False, False]
    assert [o.exhausted for o in outs] == [False, False, True, False]
    types = [i["type"] for i in events.items]
    assert types == [module.WARNING_EVENT, module.EXHAUSTED_EVENT]
    warning = events.items[0]
    assert warning["ctx"].actor_type is ActorType.SYSTEM
    assert warning["payload"] == {
        "meter": "document_pages_read",
        "period": "2027-01",
        "used": "8",
        "included": "10",
        "unit": "page",
        "behaviour": "continue",
        "percent": 80,
    }


async def test_one_jump_past_100_percent_sends_only_the_exhausted_notice(
    tenant_a: TenantContext,
) -> None:
    repo, events = FakeRepo(), Recorder()
    allowance(repo, Meter.AI_DRAFTS, 2)
    out = await meter(repo, events, tenant_a).record(
        Meter.AI_DRAFTS, 5, usage_key(Meter.AI_DRAFTS, "draft", uuid.uuid4())
    )
    assert out.exhausted
    assert not out.warned
    assert [i["type"] for i in events.items] == [module.EXHAUSTED_EVENT]
    row = repo.months[(date(2027, 1, 1), "ai_drafts")]
    assert row.warned_at == NOW
    assert row.exhausted_at == NOW


# ---------------------------------------------------------------- the usage screen


def service(repo: FakeRepo, tenant: TenantContext) -> tuple[AIUsageService, Recorder, Recorder]:
    audit, events = Recorder(), Recorder()
    return AIUsageService(tenant, repo, audit, events), audit, events  # type: ignore[arg-type]


async def test_overview_reads_zero_and_lists_every_meter(tenant_a: TenantContext) -> None:
    svc, _, _ = service(FakeRepo("Asia/Kolkata"), tenant_a)
    view = await svc.overview()
    assert view.period == "2027-02"
    assert view.time_zone == "Asia/Kolkata"
    assert view.current
    assert view.period_start == datetime(2027, 1, 31, 18, 30, tzinfo=UTC)
    assert [m.meter for m in view.meters] == list(Meter)
    assert all(m.used == 0 and m.status is AllowanceStatus.NO_ALLOWANCE for m in view.meters)
    voice = next(m for m in view.meters if m.meter is Meter.VOICE_MINUTES)
    assert voice.unit_label == "minutes"
    assert voice.pauses == ["voice_notes"]


async def test_overview_states_and_pause(tenant_a: TenantContext) -> None:
    repo = FakeRepo()
    allowance(repo, Meter.DOCUMENT_PAGES_READ, 10)
    allowance(repo, Meter.MESSAGES_ANALYSED, 10, "continue")
    m = meter(repo, Recorder(), tenant_a)
    await m.record(Meter.DOCUMENT_PAGES_READ, 10, "document_pages_read:a")
    await m.record(Meter.MESSAGES_ANALYSED, 12, "messages_analysed:a")
    svc, _, _ = service(repo, tenant_a)
    view = await svc.overview()
    pages = next(x for x in view.meters if x.meter is Meter.DOCUMENT_PAGES_READ)
    msgs = next(x for x in view.meters if x.meter is Meter.MESSAGES_ANALYSED)
    assert (pages.status, pages.paused, pages.remaining, pages.percent_used) == (
        AllowanceStatus.EXHAUSTED,
        True,
        D(0),
        100,
    )
    assert (msgs.status, msgs.paused, msgs.overage) == (AllowanceStatus.EXHAUSTED, False, D(2))
    assert view.paused_features == ["document_reading"]
    past = await svc.overview("2026-12")
    assert not past.current
    assert past.paused_features == []


async def test_a_bad_period_is_a_400(tenant_a: TenantContext) -> None:
    svc, _, _ = service(FakeRepo(), tenant_a)
    with pytest.raises(BadRequestError):
        await svc.overview("2027-13")


async def test_export_writes_ids_and_counts(tenant_a: TenantContext) -> None:
    repo = FakeRepo()
    m = meter(repo, Recorder(), tenant_a)
    doc = uuid.uuid4()
    await m.record(
        Meter.DOCUMENT_PAGES_READ,
        3,
        "document_pages_read:a",
        feature="document_reading",
        subject_type="document",
        subject_id=doc,
    )
    await m.record(Meter.VOICE_MINUTES, D("1.5"), "voice_minutes:a")
    svc, _, _ = service(repo, tenant_a)
    out = await svc.export()
    assert out.filename == "ai-usage-2027-01.csv"
    assert out.rows == 2
    rows = list(csv.DictReader(io.StringIO(out.data.decode())))
    assert rows[0] == {
        "occurred_at_utc": NOW.isoformat(),
        "period": "2027-01",
        "meter": "document_pages_read",
        "unit": "page",
        "quantity": "3",
        "overage_quantity": "0",
        "feature": "document_reading",
        "subject_type": "document",
        "subject_id": str(doc),
    }
    assert rows[1]["quantity"] == "1.5"
    only = await svc.export(meter="voice_minutes")
    assert only.filename == "ai-usage-2027-01-voice_minutes.csv"
    assert only.rows == 1
    with pytest.raises(NotFoundError):
        await svc.export(meter="nope")


async def test_export_refuses_more_rows_than_one_file_holds(
    tenant_a: TenantContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = FakeRepo()
    m = meter(repo, Recorder(), tenant_a)
    for n in range(3):
        await m.record(Meter.EXTERNAL_AGENT_CALLS, 1, f"external_agent_calls:{n}")
    monkeypatch.setattr(module, "EXPORT_MAX_ROWS", 2)
    svc, _, _ = service(repo, tenant_a)
    with pytest.raises(ConflictError) as caught:
        await svc.export()
    assert caught.value.details == {"code": "ai_usage_export_too_large", "rows": 3}


async def test_behaviour_changes_are_audited_once(tenant_a: TenantContext) -> None:
    repo = FakeRepo()
    svc, audit, events = service(repo, tenant_a)
    await svc.set_behaviour("assistant_questions", AllowanceBehaviour.CONTINUE)
    await svc.set_behaviour("assistant_questions", AllowanceBehaviour.CONTINUE)
    assert len(audit.items) == 1
    assert audit.items[0]["changes"] == {"behaviour": {"from": "pause", "to": "continue"}}
    assert [e["type"] for e in events.items] == ["ai_usage.allowance_changed"]
    assert repo.rows["assistant_questions"].included_quantity is None
    await svc.set_behaviour("assistant_questions", AllowanceBehaviour.PAUSE)
    assert len(audit.items) == 2
    with pytest.raises(NotFoundError):
        await svc.set_behaviour("nope", AllowanceBehaviour.PAUSE)


async def test_set_allowance_validates_and_re_arms(tenant_a: TenantContext) -> None:
    repo = FakeRepo()
    svc, audit, _ = service(repo, tenant_a)
    with pytest.raises(BadRequestError):
        await svc.set_allowance(Meter.AI_DRAFTS, D(-1))
    view = await svc.set_allowance(Meter.AI_DRAFTS, D(2))
    assert view.included == D(2)
    assert view.behaviour is AllowanceBehaviour.PAUSE
    m = meter(repo, Recorder(), tenant_a)
    await m.record(Meter.AI_DRAFTS, 2, "ai_drafts:a")
    row = repo.months[(date(2027, 1, 1), "ai_drafts")]
    assert row.exhausted_at is not None
    view = await svc.set_allowance(Meter.AI_DRAFTS, D(100), behaviour=AllowanceBehaviour.CONTINUE)
    assert row.exhausted_at is None
    assert row.warned_at is None
    assert view.behaviour is AllowanceBehaviour.CONTINUE
    assert audit.items[-1]["changes"]["included_quantity"] == {"from": "2", "to": "100"}
    view = await svc.set_allowance(Meter.AI_DRAFTS, None)
    assert view.status is AllowanceStatus.NO_ALLOWANCE


# ---------------------------------------------------------------- shadow mode (ADR 0212)


@pytest.mark.parametrize("m", list(Meter))
async def test_nothing_is_recorded_under_a_shadow_scope(tenant_a: TenantContext, m: Meter) -> None:
    """Shadow work is never billable (ADR 0210 §9): no event, no monthly total, no notice, no
    lock taken; the same key counts normally outside the scope."""
    from app.core.shadow import ShadowJob, shadow_scope

    repo, events = FakeRepo(), Recorder()
    allowance(repo, m, 1)
    key = usage_key(m, "subject", uuid.uuid4())
    with shadow_scope(ShadowJob.DOCUMENT_READING):
        got = await meter(repo, events, tenant_a).record(m, 1, key)
    assert got.shadow is True
    assert (got.quantity, got.overage, got.used, got.event_id) == (D(0), D(0), D(0), None)
    assert (repo.calls, repo.stored, repo.months, events.items) == ([], [], {}, [])
    counted = await meter(repo, events, tenant_a).record(m, 1, key)
    assert counted.shadow is False
    assert len(repo.stored) == 1
