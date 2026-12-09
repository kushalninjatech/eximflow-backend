"""Fixtures for `/ops/v1` and the platform workspace (#168): a configured staff organisation and
platform operators (users with a fake-provider identity and an allow-list row)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.auth.fake import fake_token
from app.core.config import get_settings
from app.core.platform_ops_constants import OperatorRole
from app.db.session import system_session
from app.repositories.identity import AuthIdentityRepository, UserRepository
from app.services.platform_ops_service import PlatformOpsService


@dataclass(frozen=True)
class Person:
    user_id: uuid.UUID
    email: str
    subject: str
    full_name: str

    def token(self, org: str, *, mfa: bool = True) -> str:
        return fake_token(org, self.subject, mfa=mfa)

    def headers(self, org: str, *, mfa: bool = True) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(org, mfa=mfa)}"}


@pytest.fixture
def staff_org(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """`OPS_STAFF_ORG_ID` set to a fresh staff organisation for this test."""
    org = f"org_staff_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("OPS_STAFF_ORG_ID", org)
    get_settings.cache_clear()
    yield org
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def ops_service(api_sessions: async_sessionmaker[AsyncSession]) -> PlatformOpsService:
    return PlatformOpsService(api_sessions, get_settings())


PersonFactory = Callable[..., Awaitable[Person]]


@pytest.fixture
def make_person(api_sessions: async_sessionmaker[AsyncSession]) -> PersonFactory:
    """A signed-up person (user + auth identity, as Clerk's `user.created` makes them), with an
    active operator row when `role` is given."""

    async def _make(role: OperatorRole | None = None, *, active: bool = True) -> Person:
        tag = uuid.uuid4().hex[:10]
        email, subject, name = f"ops-{tag}@example.test", f"user_ops_{tag}", "Synthetic Operator"
        async with system_session(api_sessions) as s:
            user = await UserRepository(s).create(email=email, full_name=name)
            user.is_active = active
            await AuthIdentityRepository(s).link(provider="fake", subject=subject, user_id=user.id)
            user_id = user.id
        if role is not None:
            await PlatformOpsService(api_sessions, get_settings()).grant(email, role)
        return Person(user_id, email, subject, name)

    return _make
