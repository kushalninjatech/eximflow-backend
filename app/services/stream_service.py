"""Live event stream (SSE) per user: domain events and approval queue changes (ADR 0028).

The stream subscribes to the tenant's channel FIRST, then replays from `domain_events` when the
client sends `Last-Event-ID`, then forwards live messages, skipping anything already replayed. So
nothing committed while the client was away, or while it was replaying, is lost. Heartbeat
comments keep proxies from closing an idle connection; connections end after a maximum duration
and the client reconnects with `Last-Event-ID`.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import timedelta

from app.clients.stream.base import StreamBus, StreamMessage
from app.core.constants import ActorType
from app.core.ids import uuid7_time
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.audit import DomainEvent
from app.repositories.activity import EventRepository
from app.schemas.auth import CurrentUser

RETRY_MS = 3000


@dataclass(frozen=True)
class StreamSettings:
    heartbeat_s: float = 15.0
    max_connection_s: float = 300.0
    replay_limit: int = 500
    replay_skew_s: float = 5.0


def sse_frame(message: StreamMessage) -> str:
    data = message.model_dump(mode="json", exclude={"tenant_id"})
    return f"id: {message.id}\nevent: {message.type}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def heartbeat_frame() -> str:
    return ": heartbeat\n\n"


def reset_frame() -> str:
    """Too much was missed to replay: the client should reload its data."""
    return 'event: stream.reset\ndata: {"reason":"replay_limit"}\n\n'


def parse_last_event_id(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


def visible_to(message: StreamMessage, user: CurrentUser) -> bool:
    """Tenant-wide by default; an event may narrow its audience to some users."""
    if message.tenant_id != user.tenant_id:
        return False
    audience = message.payload.get("audience_user_ids")
    if isinstance(audience, list):
        return str(user.user_id) in audience
    return True


def _to_message(event: DomainEvent) -> StreamMessage:
    return StreamMessage(
        id=event.id,
        tenant_id=event.tenant_id,
        type=event.type,
        subject_type=event.subject_type,
        subject_id=event.subject_id,
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        created_at=event.created_at,
        payload=event.payload,
    )


class StreamService:
    def __init__(
        self,
        sessions: SessionMaker,
        bus: StreamBus,
        *,
        settings: StreamSettings | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sessions = sessions
        self._bus = bus
        self._settings = settings or StreamSettings()
        self._monotonic = monotonic

    async def replay(
        self, user: CurrentUser, last_event_id: uuid.UUID
    ) -> tuple[list[StreamMessage], bool]:
        """Events after `last_event_id` (oldest first) and whether the replay was cut short."""
        since = uuid7_time(last_event_id)
        if since is None:
            return [], False
        since -= timedelta(seconds=self._settings.replay_skew_s)
        ctx = TenantContext(
            tenant_id=user.tenant_id, actor_type=ActorType.HUMAN, actor_id=user.user_id
        )
        limit = self._settings.replay_limit
        async with tenant_session(ctx, self._sessions) as session:
            rows = await EventRepository(session).since(created_from=since, limit=limit + 1)
        messages = [_to_message(r) for r in rows[:limit] if r.id != last_event_id]
        return [m for m in messages if visible_to(m, user)], len(rows) > limit

    async def events(self, user: CurrentUser, last_event_id: str | None) -> AsyncIterator[str]:
        # The connection's lifetime counts from connect, replay included.
        deadline = self._monotonic() + self._settings.max_connection_s
        subscription = await self._bus.subscribe(user.tenant_id)
        try:
            yield f"retry: {RETRY_MS}\n\n"
            seen: set[uuid.UUID] = set()
            resume_from = parse_last_event_id(last_event_id)
            if resume_from is not None:
                replayed, truncated = await self.replay(user, resume_from)
                if truncated:
                    yield reset_frame()
                for message in replayed:
                    seen.add(message.id)
                    yield sse_frame(message)
            next_beat = self._monotonic() + self._settings.heartbeat_s
            while (now := self._monotonic()) < deadline:
                if now >= next_beat:
                    yield heartbeat_frame()
                    next_beat = now + self._settings.heartbeat_s
                    continue
                live = await subscription.next(timeout_s=min(next_beat, deadline) - now)
                if live is None or live.id in seen or not visible_to(live, user):
                    continue
                yield sse_frame(live)
        finally:
            await subscription.close()
