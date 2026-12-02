"""Run real code and undo everything it wrote (shadow mode, ADR 0212).

A SAVEPOINT that is always rolled back. It also drops the after-commit callbacks registered inside
it (`app.db.after_commit`), so an event appended there is never published on the live stream.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.after_commit import discard_since, mark


@asynccontextmanager
async def dry_run(session: AsyncSession) -> AsyncIterator[None]:
    """Everything the block writes is rolled back; its own exceptions propagate afterwards."""
    marker = mark(session)
    nested = await session.begin_nested()
    try:
        yield
    finally:
        if nested.is_active:
            await nested.rollback()
        discard_since(session, marker)
