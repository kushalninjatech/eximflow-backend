"""Background work for held workspaces (#714, ADR 0704): fan-outs and the scheduler's due-work
scans skip them, their outbox items and due timers wait (sent / fired after release), and
data-rights timers (the purge, and the retention purges it schedules) still fire so a declined
sign-up is deleted on schedule. Another workspace is never held back."""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from pydantic import JsonValue

from app.clients.channels.base import SendResult
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.constants import ActorType, TimerStatus
from app.core.data_rights_constants import DataRightsTimer
from app.core.platform_ops_constants import PlatformHold
from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.models.outbox import Timer
from app.repositories.maintenance import MaintenanceRepository
from app.repositories.reliability import OutboxRepository, TimerRepository
from app.repositories.unit_of_work import UnitOfWork
from app.services.outbox_dispatcher import OutboxDispatcher
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry, TimerJob
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import Workspace

PROBE_KIND = "hold.probe"
PROBE_TIMER = "hold.probe_timer"


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


class RecordingSender:
    """An outbox action adapter that records what it was asked to carry out."""

    def __init__(self) -> None:
        self.sent: list[tuple[uuid.UUID, str]] = []

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({PROBE_KIND})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        self.sent.append((ctx.tenant_id, idempotency_key))
        return SendResult(provider=None, provider_message_id=f"probe-{len(self.sent)}")


def _registry(fired: list[tuple[uuid.UUID, str]]) -> TimerHandlerRegistry:
    async def handler(ctx: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        fired.append((ctx.tenant_id, job.kind))

    registry = TimerHandlerRegistry()
    registry.register(PROBE_TIMER, handler)
    # Stand-ins for the real data-rights handlers: only the claim rule is under test here.
    for kind in DataRightsTimer:
        registry.register(kind.value, handler)
    return registry


async def _hold(ws: Workspace, hold: PlatformHold) -> None:
    await WorkspaceHoldService(ws.sessions).hold(
        ws.tenant_id, hold, reason="synthetic", actor_label="ops:test"
    )


async def _release(ws: Workspace, hold: PlatformHold) -> None:
    await WorkspaceHoldService(ws.sessions).release(
        ws.tenant_id, expected=hold, note=None, actor_label="ops:test"
    )


async def _active(ws: Workspace) -> list[uuid.UUID]:
    async with system_session(ws.sessions) as s:
        return await MaintenanceRepository(s).active_tenant_ids(limit=1_000_000)


async def _schedule(ws: Workspace, kind: str) -> uuid.UUID:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        timer = await TimerRepository(s).schedule(
            tenant_id=ws.tenant_id,
            kind=kind,
            subject_type="tenant",
            subject_id=ws.tenant_id,
            due_at=clock.now(),
        )
        return timer.id


async def _timer_status(ws: Workspace, timer_id: uuid.UUID) -> str:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        timer = await s.get(Timer, timer_id)
        assert timer is not None
        return timer.status


async def test_fan_outs_skip_held(ws: Workspace, other_ws: Workspace) -> None:
    before = await _active(ws)
    assert {ws.tenant_id, other_ws.tenant_id} <= set(before)
    await _hold(ws, PlatformHold.SUSPENDED)
    held = await _active(ws)
    assert ws.tenant_id not in held
    assert other_ws.tenant_id in held
    await _release(ws, PlatformHold.SUSPENDED)
    assert ws.tenant_id in await _active(ws)


async def test_outbox_waits_until_release(ws: Workspace, other_ws: Workspace) -> None:
    sender = RecordingSender()

    def dispatcher(w: Workspace) -> OutboxDispatcher:
        return OutboxDispatcher.on_sessions(
            w.sessions,
            FakeMessagingSender(),
            MemoryRateLimiter(),
            actions={PROBE_KIND: sender},
        )

    for w in (ws, other_ws):
        async with tenant_session(_ctx(w), w.sessions) as s:
            await OutboxRepository(s).enqueue(
                tenant_id=w.tenant_id,
                kind=PROBE_KIND,
                payload={"summary": "Probe"},
                idempotency_key=f"probe:{w.tenant_id}",
                now=clock.now(),
            )
    await _hold(ws, PlatformHold.SUSPENDED)

    held = await dispatcher(ws).dispatch_tenant(ws.tenant_id)
    assert (held.claimed, held.sent, sender.sent) == (0, 0, [])
    # The other workspace's item goes out as usual.
    other = await dispatcher(other_ws).dispatch_tenant(other_ws.tenant_id)
    assert other.claimed == 1
    assert sender.sent == [(other_ws.tenant_id, f"probe:{other_ws.tenant_id}")]

    await _release(ws, PlatformHold.SUSPENDED)
    released = await dispatcher(ws).dispatch_tenant(ws.tenant_id)
    assert released.claimed == 1
    assert sender.sent[-1] == (ws.tenant_id, f"probe:{ws.tenant_id}")
    assert len(sender.sent) == 2


async def test_timers_wait_until_release(ws: Workspace, other_ws: Workspace) -> None:
    fired: list[tuple[uuid.UUID, str]] = []
    service = TimerDispatchService(ws.sessions, _registry(fired))
    mine = await _schedule(ws, PROBE_TIMER)
    theirs = await _schedule(other_ws, PROBE_TIMER)
    await _hold(ws, PlatformHold.PENDING_APPROVAL)

    report = await service.fire_due(_ctx(ws), now=clock.now())
    assert (report.fired, report.failed, report.unhandled) == (0, 0, 0)
    assert await _timer_status(ws, mine) == TimerStatus.PENDING.value
    assert (await service.fire_due(_ctx(other_ws), now=clock.now())).fired == 1
    assert await _timer_status(other_ws, theirs) == TimerStatus.FIRED.value

    await _release(ws, PlatformHold.PENDING_APPROVAL)
    assert (await service.fire_due(_ctx(ws), now=clock.now())).fired == 1
    assert await _timer_status(ws, mine) == TimerStatus.FIRED.value
    assert fired == [(other_ws.tenant_id, PROBE_TIMER), (ws.tenant_id, PROBE_TIMER)]


async def test_purge_timer_fires_while_held(ws: Workspace) -> None:
    fired: list[tuple[uuid.UUID, str]] = []
    service = TimerDispatchService(ws.sessions, _registry(fired))
    purge = await _schedule(ws, DataRightsTimer.PURGE.value)
    other = await _schedule(ws, PROBE_TIMER)
    await _hold(ws, PlatformHold.DECLINED)

    report = await service.fire_due(_ctx(ws), now=clock.now())
    assert report.fired == 1
    assert fired == [(ws.tenant_id, DataRightsTimer.PURGE.value)]
    assert await _timer_status(ws, purge) == TimerStatus.FIRED.value
    assert await _timer_status(ws, other) == TimerStatus.PENDING.value
    # Redelivery: a fired purge timer is never claimed again.
    assert (await service.fire_due(_ctx(ws), now=clock.now())).fired == 0


async def test_retention_purge_timer_fires_while_held(ws: Workspace) -> None:
    """After the purge the workspace is deleted with its hold still set (release would 404): the
    retention purges it scheduled must still run."""
    fired: list[tuple[uuid.UUID, str]] = []
    service = TimerDispatchService(ws.sessions, _registry(fired))
    retention = await _schedule(ws, DataRightsTimer.RETENTION_PURGE.value)
    expire = await _schedule(ws, DataRightsTimer.EXPORT_EXPIRE.value)
    waiting = await _schedule(ws, PROBE_TIMER)
    await _hold(ws, PlatformHold.DECLINED)

    report = await service.fire_due(_ctx(ws), now=clock.now())
    assert report.fired == 2
    assert sorted(kind for _, kind in fired) == sorted(
        [DataRightsTimer.RETENTION_PURGE.value, DataRightsTimer.EXPORT_EXPIRE.value]
    )
    assert await _timer_status(ws, retention) == TimerStatus.FIRED.value
    assert await _timer_status(ws, expire) == TimerStatus.FIRED.value
    assert await _timer_status(ws, waiting) == TimerStatus.PENDING.value


async def _scans(ws: Workspace) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    async with system_session(ws.sessions) as s:
        now = clock.now()
        timers = await TimerRepository(s).tenants_with_due(now=now, max_tenants=1_000_000)
        outbox = await OutboxRepository(s).tenants_with_due(now=now, max_tenants=1_000_000)
    return timers, outbox


async def _enqueue(ws: Workspace) -> None:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id,
            kind=PROBE_KIND,
            payload={"summary": "Probe"},
            idempotency_key=f"scan:{uuid.uuid4()}",
            now=clock.now(),
        )


async def test_scans_skip_held_tenants(ws: Workspace, other_ws: Workspace) -> None:
    """A held tenant with due work never takes a scan slot; its neighbour still does."""
    for w in (ws, other_ws):
        await _schedule(w, PROBE_TIMER)
        await _enqueue(w)
    timers, outbox = await _scans(ws)
    assert {ws.tenant_id, other_ws.tenant_id} <= set(timers) & set(outbox)

    await _hold(ws, PlatformHold.SUSPENDED)
    timers, outbox = await _scans(ws)
    assert ws.tenant_id not in timers
    assert ws.tenant_id not in outbox
    assert other_ws.tenant_id in timers
    assert other_ws.tenant_id in outbox

    await _release(ws, PlatformHold.SUSPENDED)
    timers, outbox = await _scans(ws)
    assert ws.tenant_id in timers
    assert ws.tenant_id in outbox


async def test_scan_returns_held_tenant_with_data_rights_timer(ws: Workspace) -> None:
    """The scan mirrors the claim rule: a due data-rights timer still brings a held tenant in."""
    await _schedule(ws, PROBE_TIMER)
    await _hold(ws, PlatformHold.DECLINED)
    timers, _ = await _scans(ws)
    assert ws.tenant_id not in timers
    await _schedule(ws, DataRightsTimer.RETENTION_PURGE.value)
    timers, outbox = await _scans(ws)
    assert ws.tenant_id in timers
    assert ws.tenant_id not in outbox
