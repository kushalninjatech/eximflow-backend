"""In-transaction subscribers to domain events (ADR 0076).

`EventRepository.append` calls every registered hook with the session the event was written in,
right after the event row, so whatever a hook writes (notifications) commits or rolls back with
the change that caused it. A hook names the event types it wants; other events cost nothing.
Hooks run inside a savepoint: a failing hook is logged and undone, never the business write.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.models.audit import DomainEvent

log = get_logger("event_hooks")


class HookScope:
    """What a hook gets: repositories on the event's own session (hooks live in services, which
    never touch a session directly)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def repo[R](self, factory: Callable[[AsyncSession], R]) -> R:
        return factory(self._session)


EventHook = Callable[[HookScope, TenantContext, DomainEvent], Awaitable[None]]

_hooks: dict[str, tuple[frozenset[str], EventHook]] = {}
_nested: set[str] = set()
# Events a hook appends are not fed back into hooks (no notification about a notification),
# except into hooks registered with `nested=True`: those append no events themselves, so they
# can safely see what other hooks write (webhooks see a track change a customs hook caused).
_running: ContextVar[bool] = ContextVar("event_hooks_running", default=False)


def register(name: str, types: frozenset[str], hook: EventHook, *, nested: bool = False) -> None:
    """Idempotent by name, so installing twice is harmless."""
    _hooks[name] = (types, hook)
    if nested:
        _nested.add(name)
    else:
        _nested.discard(name)


def unregister(name: str) -> None:
    _hooks.pop(name, None)
    _nested.discard(name)


def registered() -> frozenset[str]:
    return frozenset(_hooks)


async def run(session: AsyncSession, ctx: TenantContext, event: DomainEvent) -> None:
    inside = _running.get()
    wanted = [
        (n, h)
        for n, (types, h) in _hooks.items()
        if event.type in types and (n in _nested or not inside)
    ]
    if not wanted:
        return
    token = _running.set(True)
    try:
        scope = HookScope(session)
        for name, hook in wanted:
            try:
                async with session.begin_nested():
                    await hook(scope, ctx, event)
            except Exception:
                log.exception("event_hook_failed", hook=name, event_type=event.type)
    finally:
        _running.reset(token)
