"""The only place the code reads the current time. Always UTC, freezable in tests."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

_frozen: ContextVar[datetime | None] = ContextVar("frozen_now", default=None)


def now() -> datetime:
    frozen = _frozen.get()
    if frozen is not None:
        return frozen
    return datetime.now(UTC)  # noqa: TID251 - the one sanctioned call


@contextmanager
def frozen_at(at: datetime) -> Iterator[None]:
    if at.tzinfo is None:
        raise ValueError("frozen time must be timezone-aware")
    token = _frozen.set(at.astimezone(UTC))
    try:
        yield
    finally:
        _frozen.reset(token)


def advance(delta: timedelta) -> None:
    """Move a frozen clock forward (tests only)."""
    current = _frozen.get()
    if current is None:
        raise RuntimeError("clock is not frozen")
    _frozen.set(current + delta)
