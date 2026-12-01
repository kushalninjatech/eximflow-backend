"""Live stream: after-commit publishing, resume with Last-Event-ID, the SSE endpoint, Redis bus."""

from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest

from app.clients.stream.base import StreamMessage
from app.clients.stream.factory import get_stream_bus
from app.clients.stream.fake import MemoryStreamBus
from app.clients.stream.redis import RedisStreamBus
from app.core.config import Settings, get_settings
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import EventRepository
from app.services.stream_service import StreamService, StreamSettings
from tests.integration.approvals.conftest import actor, make_recipient, proposal, propose
from tests.integration.conftest import Workspace


def bus() -> MemoryStreamBus:
    b = get_stream_bus()
    assert isinstance(b, MemoryStreamBus)
    return b


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def append(ws: Workspace, type_: str = "test.event") -> uuid.UUID:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        event = await EventRepository(s).append(
            ctx(ws), type=type_, subject_type="test", subject_id=None, payload={"n": 1}
        )
        return event.id


def frames(text: str) -> list[dict[str, str]]:
    out = []
    for block in text.split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if line.startswith(":"):
                fields["comment"] = line
            elif ": " in line:
                key, value = line.split(": ", 1)
                fields[key] = value
        if fields:
            out.append(fields)
    return out


async def test_events_are_published_only_after_commit(ws: Workspace) -> None:
    published_before = len(bus().published)
    event_id = await append(ws)
    new = bus().published[published_before:]
    assert [m.id for m in new] == [event_id]
    assert new[0].tenant_id == ws.tenant_id
    assert new[0].payload == {"n": 1}

    count = len(bus().published)

    async def append_then_fail() -> None:
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await EventRepository(s).append(ctx(ws), type="x", subject_type="t", subject_id=None)
            raise RuntimeError("roll back")

    with pytest.raises(RuntimeError):
        await append_then_fail()
    assert len(bus().published) == count


async def test_publish_failure_never_breaks_the_write(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(_: StreamMessage) -> None:
        raise ConnectionError("redis down")

    monkeypatch.setattr(bus(), "publish", broken)
    event_id = await append(ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        rows = await EventRepository(s).feed(
            subject_type="test", subject_id=None, cursor=None, limit=50
        )
    assert event_id in [r.id for r in rows[0]]


async def test_approval_queue_changes_reach_the_bus(ws: Workspace) -> None:
    before = len(bus().published)
    r = await make_recipient(ws)
    outcome = await propose(ws, proposal(r))
    types = [m.type for m in bus().published[before:] if m.tenant_id == ws.tenant_id]
    assert "approval.created" in types
    assert any(m.subject_id == outcome.approval.id for m in bus().published[before:])


async def test_replay_after_last_event_id(ws: Workspace, other_ws: Workspace) -> None:
    first = await append(ws, "a.first")
    second = await append(ws, "a.second")
    third = await append(ws, "a.third")
    await append(other_ws, "other.tenant")
    service = StreamService(ws.sessions, bus(), settings=StreamSettings(replay_skew_s=60))
    user = await actor(ws)
    replayed, truncated = await service.replay(user, first)
    ids = [m.id for m in replayed]
    assert not truncated
    assert first not in ids
    assert ids[-2:] == [second, third]
    assert all(m.tenant_id == ws.tenant_id for m in replayed)


async def test_replay_is_capped_and_signals_reset(ws: Workspace) -> None:
    first = await append(ws)
    for _ in range(3):
        await append(ws)
    service = StreamService(
        ws.sessions, bus(), settings=StreamSettings(replay_limit=2, replay_skew_s=60)
    )
    replayed, truncated = await service.replay(await actor(ws), first)
    assert truncated
    assert len(replayed) <= 2


async def test_stream_endpoint_replays_then_forwards_live(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "sse_max_connection_s", 0.6)
    monkeypatch.setattr(settings, "sse_heartbeat_s", 0.2)
    monkeypatch.setattr(settings, "sse_replay_skew_s", 60.0)
    first = await append(ws, "seen.before")
    missed = await append(ws, "missed.while.away")

    async def publish_live() -> uuid.UUID:
        await asyncio.sleep(0.2)
        return await append(ws, "live.now")

    task = asyncio.create_task(publish_live())
    r = await client.get("/api/v1/stream", headers={**ws.headers(), "Last-Event-ID": str(first)})
    live = await task
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache"
    parsed = frames(r.text)
    assert parsed[0] == {"retry": "3000"}
    ids = [f["id"] for f in parsed if "id" in f]
    assert str(first) not in ids
    assert ids.index(str(missed)) < ids.index(str(live))
    assert len(ids) == len(set(ids))
    live_frame = next(f for f in parsed if f.get("id") == str(live))
    assert live_frame["event"] == "live.now"
    assert json.loads(live_frame["data"])["payload"] == {"n": 1}
    assert any("comment" in f for f in parsed)  # heartbeat


async def test_stream_query_param_resume_and_auth(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "sse_max_connection_s", 0.1)
    monkeypatch.setattr(get_settings(), "sse_replay_skew_s", 60.0)
    assert (await client.get("/api/v1/stream")).status_code == 401
    first = await append(ws)
    nxt = await append(ws)
    await append(other_ws)
    r = await client.get(
        "/api/v1/stream", params={"last_event_id": str(first)}, headers=ws.headers()
    )
    ids = [f["id"] for f in frames(r.text) if "id" in f]
    assert str(nxt) in ids
    # Another tenant's stream never carries these events.
    r = await client.get(
        "/api/v1/stream", params={"last_event_id": str(first)}, headers=other_ws.headers()
    )
    assert str(nxt) not in r.text


async def test_redis_bus_round_trip(stack_settings: Settings) -> None:
    from redis.asyncio import Redis

    client = Redis.from_url(stack_settings.redis_url.get_secret_value(), socket_timeout=2)
    redis_bus = RedisStreamBus(client, prefix="stream:it")
    tenant = uuid.uuid4()
    sub = await redis_bus.subscribe(tenant)
    try:
        message = StreamMessage(
            id=uuid.uuid4(),
            tenant_id=tenant,
            type="approval.created",
            subject_type="approval",
            actor_type="ai",
            created_at="2026-12-01T00:00:00Z",  # type: ignore[arg-type]
            payload={"line": "x"},
        )
        await redis_bus.publish(message)
        await redis_bus.publish(message.model_copy(update={"tenant_id": uuid.uuid4()}))
        got = None
        for _ in range(20):
            got = await sub.next(0.2)
            if got is not None:
                break
        assert got == message
        assert await sub.next(0.1) is None  # the other tenant's message never arrives
        await client.publish(redis_bus.channel(tenant), "not json")
        assert await sub.next(0.5) is None
    finally:
        await sub.close()
        await client.aclose()


async def test_redis_rate_limiter(stack_settings: Settings) -> None:
    from redis.asyncio import Redis

    from app.clients.ratelimit.redis import RedisRateLimiter

    client = Redis.from_url(stack_settings.redis_url.get_secret_value(), socket_timeout=2)
    limiter = RedisRateLimiter(client, prefix="ratelimit:it")
    key = f"t:{uuid.uuid4()}"
    try:
        assert (await limiter.hit(key, limit=2, window_s=60)).allowed
        assert (await limiter.hit(key, limit=2, window_s=60)).allowed
        refused = await limiter.hit(key, limit=2, window_s=60)
        assert not refused.allowed
        assert 0 < refused.retry_after_s <= 60
    finally:
        await client.aclose()
