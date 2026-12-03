"""Data access for playbooks (ADR 0390). Tenant-scoped by RLS; the list is keyset-paginated by
name (case-insensitive), then id."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import func, select, tuple_
from sqlalchemy.exc import IntegrityError

from app.core import copy
from app.core.exceptions import BadRequestError, ConflictError
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.models.playbook import Playbook
from app.repositories.base import BaseRepository

NAME_INDEX = "ux_playbooks_tenant_name_live"


def _name_taken(exc: IntegrityError) -> Exception:
    """A concurrent create or rename took the name between the service's check and the write."""
    if NAME_INDEX not in str(exc.orig):
        return exc
    return ConflictError(
        copy.PLAYBOOKS["name_taken"].format(name="that name"),
        details={"code": "playbook_name_taken"},
    )


class PlaybookRepository(BaseRepository[Playbook]):
    model = Playbook

    async def add(self, obj: Playbook) -> Playbook:
        try:
            return await super().add(obj)
        except IntegrityError as exc:
            raise _name_taken(exc) from exc

    async def flush(self) -> None:
        try:
            await super().flush()
        except IntegrityError as exc:
            raise _name_taken(exc) from exc

    async def get_one(self, playbook_id: uuid.UUID, *, lock: bool = False) -> Playbook | None:
        """The playbook, archived or not."""
        stmt = select(Playbook).where(Playbook.id == playbook_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_live(self, playbook_id: uuid.UUID, *, lock: bool = False) -> Playbook | None:
        stmt = select(Playbook).where(Playbook.id == playbook_id, Playbook.archived_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def name_taken(self, name: str, *, exclude: uuid.UUID | None = None) -> bool:
        stmt = select(Playbook.id).where(
            func.lower(Playbook.name) == name.lower(), Playbook.archived_at.is_(None)
        )
        if exclude is not None:
            stmt = stmt.where(Playbook.id != exclude)
        return (await self.db.execute(stmt.limit(1))).first() is not None

    async def search(
        self, *, include_archived: bool, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[Playbook], str | None]:
        """By `(lower(name), id)`; the cursor carries the last row's sort key."""
        size = clamp_limit(limit)
        key = func.lower(Playbook.name)
        stmt = select(Playbook)
        if not include_archived:
            stmt = stmt.where(Playbook.archived_at.is_(None))
        if cursor is not None:
            after = decode_cursor(cursor, arity=2)
            name, last_id = after
            if not isinstance(name, str) or not isinstance(last_id, uuid.UUID):
                raise BadRequestError("This page link is no longer valid. Reload the list.")
            stmt = stmt.where(tuple_(key, Playbook.id) > tuple_(name, last_id))
        rows = list(
            (await self.db.execute(stmt.order_by(key, Playbook.id).limit(size + 1))).scalars()
        )
        if len(rows) <= size:
            return rows, None
        rows = rows[:size]
        return rows, encode_cursor((rows[-1].name.lower(), rows[-1].id))
