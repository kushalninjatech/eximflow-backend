"""StreamService without a database: framing, heartbeats, audience, dedupe, clean close."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.clients.stream.base import StreamMessage
from app.clients.stream.fake import MemoryStreamBus
from app.core.constants import Role
from app.core.ids import new_id
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.services.stream_service import (
    StreamService,
    StreamSettings,
    heartbeat_frame,
    parse_last_event_id,
    reset_frame,
    sse_frame,
    visible_to,
)

TENANT = uuid.uuid4()
USER = CurrentUser(
    user_id=uuid.uuid4(),
    tenant_id=TENANT,
    membership_id=uuid.uuid4(),
    role=Role.OPS,
    email="ops@example.test",
    permissions=permissions_for(Role.OPS),
)


def message(**overrides: Any) -> StreamMessage:
    body: dict[str, Any] = {
        "id": new_id(),
        "tenant_id": TENANT,
        "type": "approval.created",
        "subject_type": "approval",
        "subject_id": uuid.uuid4(),
        "actor_type": "ai",
        "created_at": datetime(2026, 12, 1, tzinfo=UTC),
        "payload": {"line": "Suggested by AI: SI reminder"},
    }
    body.update(overrides)
    return StreamMessage.model_validate(body)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_frame_format() -> None:
    m = message()
    frame = sse_frame(m)
    lines = frame.split("\n")
    assert lines[0] == f"id: {m.id}"
    assert lines[1] == "event: approval.created"
    data = json.loads(lines[2].removeprefix("data: "))
    assert "tenant_id" not in data
    assert data["payload"]["line"].startswith("Suggested by AI")
    assert frame.endswith("\n\n")
    assert heartbeat_frame().startswith(":")
    assert "stream.reset" in reset_frame()


@pytest.mark.parametrize(
    ("raw", "ok"), [(None, False), ("", False), ("nope", False), (str(uuid.uuid4()), True)]
)
def test_parse_last_event_id(raw: str | None, ok: bool) -> None:
    assert (parse_last_event_id(raw) is not None) is ok


def test_visibility() -> None:
    assert visible_to(message(), USER)
    assert not visible_to(message(tenant_id=uuid.uuid4()), USER)
    assert visible_to(message(payload={"audience_user_ids": [str(USER.user_id)]}), USER)
    assert not visible_to(message(payload={"audience_user_ids": [str(uuid.uuid4())]}), USER)


async def collect(
    service: StreamService, bus: MemoryStreamBus, clock: Clock, script: list[Any]
) -> list[str]:
    """Drive the generator: each script entry is a message to publish or a time advance."""
    frames: list[str] = []
    gen = service.events(USER, None)
    frames.append(await gen.__anext__())  # retry hint; subscription now open
    for step in script:
        if isinstance(step, StreamMessage):
            await bus.publish(step)
        else:
            clock.t += step
        try:
            frames.append(await gen.__anext__())
        except StopAsyncIteration:
            break
    await gen.aclose()
    return frames


async def test_live_messages_heartbeats_and_close() -> None:
    bus = MemoryStreamBus()
    clock = Clock()
    service = StreamService(
        None,  # type: ignore[arg-type]  # no replay in this test
        bus,
        settings=StreamSettings(heartbeat_s=10, max_connection_s=30),
        monotonic=clock,
    )
    live = message()
    frames = await collect(service, bus, clock, [live, 11.0])
    assert frames[0].startswith("retry: ")
    assert frames[1] == sse_frame(live)
    assert frames[2] == heartbeat_frame()
    assert bus.subscribers[TENANT] == set()  # closed on exit


async def test_messages_for_others_are_skipped() -> None:
    bus = MemoryStreamBus()
    clock = Clock()
    service = StreamService(
        None,  # type: ignore[arg-type]
        bus,
        settings=StreamSettings(heartbeat_s=1, max_connection_s=5),
        monotonic=clock,
    )
    hidden = message(payload={"audience_user_ids": [str(uuid.uuid4())]})
    shown = message()
    gen = service.events(USER, None)
    await gen.__anext__()
    await bus.publish(hidden)
    await bus.publish(shown)
    assert await gen.__anext__() == sse_frame(shown)
    await gen.aclose()


async def test_connection_ends_after_max_duration() -> None:
    bus = MemoryStreamBus()
    clock = Clock()
    service = StreamService(
        None,  # type: ignore[arg-type]
        bus,
        settings=StreamSettings(heartbeat_s=100, max_connection_s=0.05),
        monotonic=clock,
    )
    gen = service.events(USER, None)
    await gen.__anext__()
    clock.t = 1.0
    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()
    assert bus.subscribers[TENANT] == set()


async def test_replay_skips_non_uuid7_ids() -> None:
    service = StreamService(None, MemoryStreamBus())  # type: ignore[arg-type]
    assert await service.replay(USER, uuid.uuid4()) == ([], False)


async def test_memory_subscription_timeout_returns_none() -> None:
    bus = MemoryStreamBus()
    sub = await bus.subscribe(TENANT)
    assert await sub.next(0.01) is None
    await sub.close()
    await sub.close()  # idempotent
