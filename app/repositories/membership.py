"""Membership data access (tenant-scoped)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, text

from app.models.membership import Membership
from app.models.user import User
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class WorkspaceMembership:
    tenant_id: uuid.UUID
    role: str
    status: str


class MembershipRepository(BaseRepository[Membership]):
    model = Membership

    async def get_by_user(self, user_id: uuid.UUID) -> Membership | None:
        stmt = select(Membership).where(Membership.user_id == user_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def list_with_users(self) -> list[tuple[Membership, User]]:
        stmt = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .order_by(User.full_name, Membership.id)
        )
        return [(m, u) for m, u in (await self.db.execute(stmt)).all()]

    async def count_owners(self) -> int:
        stmt = select(Membership.id).where(
            Membership.role == "owner", Membership.status == "active"
        )
        return len((await self.db.execute(stmt)).all())

    async def get_locked(self, membership_id: uuid.UUID) -> Membership | None:
        stmt = select(Membership).where(Membership.id == membership_id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def with_user(self, membership_id: uuid.UUID) -> tuple[Membership, User] | None:
        stmt = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.id == membership_id)
        )
        row = (await self.db.execute(stmt)).first()
        return (row[0], row[1]) if row is not None else None

    async def active_by_email(self, email: str) -> Membership | None:
        stmt = (
            select(Membership)
            .join(User, User.id == Membership.user_id)
            .where(User.email == email.strip().lower(), Membership.status == "active")
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_ids(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, Membership]:
        if not ids:
            return {}
        stmt = select(Membership).where(Membership.id.in_(ids))
        return {m.id: m for m in (await self.db.execute(stmt)).scalars()}

    async def workspaces_for_user(self, user_id: uuid.UUID) -> list[WorkspaceMembership]:
        """Every workspace the user belongs to, across tenants: through the `user_workspaces`
        SECURITY DEFINER function (tenant ids and roles only, migration 0042)."""
        rows = await self.db.execute(
            text("SELECT tenant_id, role, status FROM user_workspaces(:user_id)"),
            {"user_id": user_id},
        )
        return [WorkspaceMembership(r[0], str(r[1]), str(r[2])) for r in rows]

    async def count_by_role(self) -> dict[str, int]:
        stmt = (
            select(Membership.role, func.count(Membership.id))
            .where(Membership.status == "active")
            .group_by(Membership.role)
        )
        return {str(r[0]): int(r[1]) for r in (await self.db.execute(stmt)).all()}
