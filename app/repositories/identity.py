"""Global identity data: tenants, users, auth identities. Used in sessions without a tenant."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, or_, select

from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User
from app.repositories.base import BaseRepository


class TenantRepository(BaseRepository[Tenant]):
    model = Tenant

    async def get_by_external_org_id(self, external_org_id: str) -> Tenant | None:
        stmt = select(Tenant).where(Tenant.external_org_id == external_org_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_many(self, ids: list[uuid.UUID]) -> list[Tenant]:
        if not ids:
            return []
        stmt = select(Tenant).where(Tenant.id.in_(ids)).order_by(Tenant.name, Tenant.id)
        return list((await self.db.execute(stmt)).scalars())

    async def get_by_slug(self, slug: str) -> Tenant | None:
        stmt = select(Tenant).where(Tenant.slug == slug)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # --- #28 create workspace (ADR 0457)

    async def get_by_creation_key(self, user_id: uuid.UUID, key: str) -> Tenant | None:
        """The workspace this person created from the app with this Idempotency-Key."""
        stmt = select(Tenant).where(
            Tenant.created_by_user_id == user_id, Tenant.creation_key == key
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def count_created_by_since(
        self, user_id: uuid.UUID, since: datetime, *, pending_since: datetime
    ) -> int:
        """Workspaces this person created from the app after `since`: those with an organization,
        plus claims without one created after `pending_since` (still in their provider call)."""
        stmt = (
            select(func.count())
            .select_from(Tenant)
            .where(
                Tenant.created_by_user_id == user_id,
                Tenant.creation_key.is_not(None),
                Tenant.created_at > since,
                or_(Tenant.external_org_id.is_not(None), Tenant.created_at > pending_since),
            )
        )
        return int((await self.db.execute(stmt)).scalar_one())


class UserRepository(BaseRepository[User]):
    model = User

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == email.strip().lower())
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def create(self, *, email: str, full_name: str) -> User:
        return await self.add(User(email=email.strip().lower(), full_name=full_name.strip()))


class AuthIdentityRepository(BaseRepository[AuthIdentity]):
    model = AuthIdentity

    async def find(self, provider: str, subject: str) -> AuthIdentity | None:
        stmt = select(AuthIdentity).where(
            AuthIdentity.provider == provider, AuthIdentity.subject == subject
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def link(self, *, provider: str, subject: str, user_id: uuid.UUID) -> AuthIdentity:
        return await self.add(AuthIdentity(provider=provider, subject=subject, user_id=user_id))

    async def subject_for_user(self, user_id: uuid.UUID, provider: str) -> str | None:
        stmt = select(AuthIdentity.subject).where(
            AuthIdentity.user_id == user_id, AuthIdentity.provider == provider
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()
