"""Work that must happen only after a transaction commits (ADR 0028).

Repositories register callbacks on the session (`after_commit(session, fn)`); `tenant_session`
runs them once its transaction has committed and drops them on rollback. Callbacks are best
effort: a failure is logged and never turns a committed write into an error. Used to publish
domain events to the live stream, so a client never sees an event that was rolled back.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger

log = get_logger("after_commit")

_KEY = "eximflow.after_commit"

Callback = Callable[[], Awaitable[None]]


def after_commit(session: AsyncSession, callback: Callback) -> None:
    session.info.setdefault(_KEY, []).append(callback)


def discard(session: AsyncSession) -> None:
    session.info.pop(_KEY, None)


def mark(session: AsyncSession) -> int:
    """How many callbacks are registered now (see `discard_since`)."""
    return len(session.info.get(_KEY, []))


def discard_since(session: AsyncSession, marker: int) -> None:
    """Drop callbacks registered after `mark` returned `marker`: work inside a rolled-back
    SAVEPOINT must not publish (shadow dry runs, ADR 0212)."""
    callbacks: list[Callback] | None = session.info.get(_KEY)
    if callbacks is not None:
        del callbacks[marker:]


async def run_after_commit(session: AsyncSession) -> None:
    callbacks: list[Callback] = session.info.pop(_KEY, [])
    for callback in callbacks:
        try:
            await callback()
        except Exception as exc:  # noqa: BLE001 - best effort; the write is already committed
            log.warning("after_commit_failed", error=type(exc).__name__)
