"""Data access for cases (BM-168). Tenant-scoped by RLS; entity-scoped members only see their
entities' cases (the session filter, ADR 0130). The list is keyset-paginated, newest first; a
page's labels (party, owner, link references) load in one query per kind, never per row."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Select, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.constants import CASE_ACTIVE_STATUSES, CaseCategory, CasePriority, CaseStatus
from app.core.permissions import Permission
from app.models.case import Case, CaseLink, CaseSettings
from app.models.message import MessageThread
from app.models.orders import PurchaseOrder, SalesOrder
from app.models.party import Party
from app.models.payments import Invoice
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.base import BaseRepository
from app.repositories.records import MemberDirectory

# Link kind -> (table, its reference column).
_LINK_TABLES: dict[str, Any] = {
    "sales_order": SalesOrder,
    "purchase_order": PurchaseOrder,
    "shipment": Shipment,
    "invoice": Invoice,
}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class CaseRepository(BaseRepository[Case]):
    model = Case

    async def get_one(self, case_id: uuid.UUID, *, lock: bool = False) -> Case | None:
        stmt = select(Case).where(Case.id == case_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # ---------------------------------------------------------------- list

    @staticmethod
    def filtered(
        *,
        statuses: Sequence[CaseStatus] | None,
        party_id: uuid.UUID | None,
        owner_id: uuid.UUID | None,
        priority: CasePriority | None,
        category: CaseCategory | None,
        overdue: bool | None,
        q: str | None,
        now: datetime,
        include_archived: bool,
    ) -> Select[Case]:
        stmt = select(Case)
        if not include_archived:
            stmt = stmt.where(Case.archived_at.is_(None))
        if statuses:
            stmt = stmt.where(Case.status.in_([s.value for s in statuses]))
        if party_id is not None:
            stmt = stmt.where(Case.party_id == party_id)
        if owner_id is not None:
            stmt = stmt.where(Case.owner_id == owner_id)
        if priority is not None:
            stmt = stmt.where(Case.priority == priority.value)
        if category is not None:
            stmt = stmt.where(Case.category == category.value)
        if overdue is not None:
            late = (
                Case.status.in_([s.value for s in CASE_ACTIVE_STATUSES])
                & Case.due_at.is_not(None)
                & (Case.due_at < now)
            )
            stmt = stmt.where(late if overdue else ~late)
        if q:
            pattern = f"%{_escape_like(q.strip())}%"
            stmt = stmt.where(
                or_(
                    Case.ref.ilike(pattern, escape="\\"),
                    Case.subject.ilike(pattern, escape="\\"),
                )
            )
        return stmt

    async def search(
        self, stmt: Select[Case], *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[Case], str | None]:
        return await self.page(
            stmt, sort=[Case.created_at, Case.id], cursor=cursor, limit=limit, descending=True
        )

    # ---------------------------------------------------------------- links

    async def links(self, case_ids: Sequence[uuid.UUID]) -> builtins.list[CaseLink]:
        if not case_ids:
            return []
        stmt = (
            select(CaseLink)
            .where(CaseLink.case_id.in_(list(case_ids)))
            .order_by(CaseLink.created_at, CaseLink.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_link(self, case_id: uuid.UUID, link_id: uuid.UUID) -> CaseLink | None:
        stmt = select(CaseLink).where(CaseLink.id == link_id, CaseLink.case_id == case_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def find_link(
        self, case_id: uuid.UUID, subject_type: str, subject_id: uuid.UUID
    ) -> CaseLink | None:
        stmt = select(CaseLink).where(
            CaseLink.case_id == case_id,
            CaseLink.subject_type == subject_type,
            CaseLink.subject_id == subject_id,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_link(self, link: CaseLink) -> CaseLink:
        self.db.add(link)
        await self.db.flush()
        return link

    async def remove_link(self, link: CaseLink) -> None:
        await self.db.execute(delete(CaseLink).where(CaseLink.id == link.id))
        await self.db.flush()

    async def subject_exists(self, subject_type: str, subject_id: uuid.UUID) -> bool:
        """Is there a live record of this kind in the caller's workspace (and entities)?"""
        if subject_type == "message_thread":
            model: Any = MessageThread
        else:
            model = _LINK_TABLES.get(subject_type)
        if model is None:
            return False
        stmt = select(model.id).where(model.id == subject_id)
        if hasattr(model, "archived_at"):
            stmt = stmt.where(model.archived_at.is_(None))
        return (await self.db.execute(stmt)).first() is not None

    async def refs(self, links: Sequence[CaseLink]) -> dict[tuple[str, uuid.UUID], str | None]:
        """The reference (number, subject) each linked record shows."""
        out: dict[tuple[str, uuid.UUID], str | None] = {}
        for kind in {link.subject_type for link in links}:
            ids = {link.subject_id for link in links if link.subject_type == kind}
            if kind == "message_thread":
                stmt = select(MessageThread.id, MessageThread.subject).where(
                    MessageThread.id.in_(ids)
                )
            elif kind in _LINK_TABLES:
                model = _LINK_TABLES[kind]
                stmt = select(model.id, model.ref).where(model.id.in_(ids))
            else:
                continue
            for row in (await self.db.execute(stmt)).all():
                out[(kind, row[0])] = None if row[1] is None else str(row[1])
        return out

    # ---------------------------------------------------------------- what a case points at

    async def party(self, party_id: uuid.UUID) -> Party | None:
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def party_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
            Party.id.in_(set(ids))
        )
        return {r[0]: str(r[1]) for r in (await self.db.execute(stmt)).all()}

    async def user_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(User.id, User.full_name).where(User.id.in_(set(ids)))
        return {r[0]: str(r[1]) for r in (await self.db.execute(stmt)).all()}

    async def member_can_write(self, user_id: uuid.UUID) -> bool | None:
        """None when `user_id` isn't an active member; else whether they hold `trade:write`."""
        member = (await MemberDirectory(self.db).by_ids([user_id])).get(user_id)
        return None if member is None else Permission.TRADE_WRITE in member.permissions

    async def thread(self, thread_id: uuid.UUID, *, lock: bool = False) -> MessageThread | None:
        stmt = select(MessageThread).where(MessageThread.id == thread_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_thread(self, thread_id: uuid.UUID) -> Case | None:
        # One case per thread across the whole workspace (uq_cases_message_thread), so the check
        # must not be narrowed by the member's entity scope (ADR 0130).
        stmt = (
            select(Case)
            .where(Case.message_thread_id == thread_id)
            .limit(1)
            .execution_options(entity_scope=False)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def locale(self, tenant_id: uuid.UUID) -> tuple[str, str]:
        """The workspace's (time zone, country)."""
        stmt = select(Tenant.timezone, Tenant.country).where(Tenant.id == tenant_id)
        row = (await self.db.execute(stmt)).one_or_none()
        return (str(row[0] or "UTC"), str(row[1] or "")) if row else ("UTC", "")


class CaseSettingsRepository(BaseRepository[CaseSettings]):
    model = CaseSettings

    async def current(self, *, lock: bool = False) -> CaseSettings | None:
        stmt = select(CaseSettings)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()

    async def ensure(
        self, tenant_id: uuid.UUID, defaults: dict[str, int], *, lock: bool = False
    ) -> CaseSettings:
        """The workspace's row, created with the defaults on first use."""
        found = await self.current(lock=lock)
        if found is not None:
            return found
        await self.db.execute(
            pg_insert(CaseSettings)
            .values(tenant_id=tenant_id, response_hours=defaults, version=1)
            .on_conflict_do_nothing(index_elements=["tenant_id"])
        )
        created = await self.current(lock=lock)
        assert created is not None
        return created
