"""Global identity data: tenants, users, auth identities. Used in sessions without a tenant."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User
from app.repositories.base import BaseRepository


class TenantRepository(BaseRepository[Tenant]):
    model = Tenant

    async def get_by_external_org_id(self, external_org_id: str) -> Tenant | None:
        stmt = select(Tenant).where(Tenant.external_org_id == external_org_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Tenant | None:
        stmt = select(Tenant).where(Tenant.slug == slug)
        return (await self.db.execute(stmt)).scalar_one_or_none()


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
