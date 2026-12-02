"""The party event hook and the re-screen timer, with the screening service faked (ADR 0235)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.constants import ActorType
from app.core.screening_constants import RESCREEN_TIMER, ScreeningTrigger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent
from app.services.screening import hooks, timers
from app.services.timer_handlers import TimerJob, default_registry

CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
NOW = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)


@dataclass
class FakeService:
    screened: list[tuple[uuid.UUID, ScreeningTrigger]] = field(default_factory=list)
    stale: int = 0
    limits: list[int] = field(default_factory=list)

    async def screen_party(self, party_id: uuid.UUID, *, trigger: ScreeningTrigger) -> None:
        self.screened.append((party_id, trigger))

    async def rescreen_stale(self, *, limit: int) -> int:
        self.limits.append(limit)
        return min(self.stale, limit)


class FakeScope:
    def repo(self, factory: Any) -> object:
        return object()


@dataclass
class FakeTimers:
    scheduled: list[dict[str, Any]] = field(default_factory=list)

    async def schedule(self, **kw: Any) -> None:
        self.scheduled.append(kw)


class FakeUow:
    def __init__(self) -> None:
        self.timers = FakeTimers()

    def repo(self, factory: Any) -> object:
        return object()


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    fake = FakeService()
    monkeypatch.setattr(hooks, "PartyScreeningService", lambda ctx, repos: fake)
    monkeypatch.setattr(timers, "PartyScreeningService", lambda ctx, repos: fake)
    return fake


def _event(type_: str, payload: dict[str, Any] | None = None) -> DomainEvent:
    return DomainEvent(
        id=uuid.uuid4(),
        tenant_id=CTX.tenant_id,
        type=type_,
        subject_type="party",
        subject_id=uuid.uuid4(),
        actor_type="system",
        payload=payload or {},
    )


@pytest.mark.parametrize(
    ("type_", "payload", "trigger"),
    [
        ("party.created", {}, ScreeningTrigger.PARTY_CREATED),
        ("party.restored", {}, ScreeningTrigger.PARTY_RESTORED),
        ("party.updated", {"fields": ["legal_name"]}, ScreeningTrigger.PARTY_CHANGED),
        ("party.updated", {"fields": ["country", "notes"]}, ScreeningTrigger.PARTY_CHANGED),
        ("party.updated", {"fields": ["display_name"]}, ScreeningTrigger.PARTY_CHANGED),
        ("party.updated", {"fields": ["notes", "payment_terms_days"]}, None),
        ("party.archived", {}, None),
    ],
)
async def test_hook_screens_only_when_what_is_screened_changes(
    service: FakeService,
    type_: str,
    payload: dict[str, Any],
    trigger: ScreeningTrigger | None,
) -> None:
    event = _event(type_, payload)
    await hooks._hook(FakeScope(), CTX, event)  # type: ignore[arg-type]
    expected = [(event.subject_id, trigger)] if trigger else []
    assert service.screened == expected


def test_hook_install_is_idempotent() -> None:
    from app.repositories import event_hooks

    hooks.install()
    hooks.install()
    assert hooks.HOOK_NAME in event_hooks.registered()


def _job(dedupe: str | None, page: int = 0) -> TimerJob:
    version = uuid.uuid4()
    return TimerJob(
        id=uuid.uuid4(),
        kind=RESCREEN_TIMER,
        subject_type="screening_list_version",
        subject_id=version,
        due_at=NOW,
        payload={"version_id": str(version), "page": page},
        dedupe_key=dedupe,
    )


async def test_a_partial_batch_ends_the_rescreen(
    service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "screening_rescreen_batch", 10)
    service.stale = 3
    uow = FakeUow()
    await timers.handle_rescreen(CTX, uow, _job("screening.rescreen:v"))  # type: ignore[arg-type]
    assert service.limits == [10]
    assert uow.timers.scheduled == []


@pytest.mark.parametrize(
    ("dedupe", "page", "next_key"),
    [
        ("screening.rescreen:v", 0, "screening.rescreen:v#1"),
        ("screening.rescreen:v#1", 1, "screening.rescreen:v#2"),
    ],
)
async def test_a_full_batch_schedules_the_next_one(
    service: FakeService,
    monkeypatch: pytest.MonkeyPatch,
    dedupe: str,
    page: int,
    next_key: str,
) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "screening_rescreen_batch", 2)
    service.stale = 5
    uow = FakeUow()
    job = _job(dedupe, page)
    await timers.handle_rescreen(CTX, uow, job)  # type: ignore[arg-type]
    [scheduled] = uow.timers.scheduled
    assert scheduled["kind"] == RESCREEN_TIMER
    assert scheduled["dedupe_key"] == next_key
    assert scheduled["payload"]["page"] == page + 1
    assert scheduled["subject_id"] == job.subject_id
    assert scheduled["tenant_id"] == CTX.tenant_id


def test_the_rescreen_timer_is_registered() -> None:
    assert RESCREEN_TIMER in default_registry().kinds()
