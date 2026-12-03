"""Just-in-time provisioning (ADR 0262), hermetic: when the directory may be asked, the negative
cache, and how provider answers and failures map to "provision" or "answer as today". The database
side runs end to end in `tests/integration/test_auth_jit.py`."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.clients.auth.base import (
    DirectoryError,
    DirectoryMembership,
    DirectoryUser,
    Principal,
)
from app.clients.auth.clerk import ClerkOrganizationDirectory
from app.clients.auth.fake import FakeOrganizationDirectory
from app.core import clock
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import PermissionDeniedError
from app.services import auth_service
from app.services.auth_service import (
    NEGATIVE_TTL,
    AuthService,
    NegativeCache,
    _Account,
    jit_directory,
)

NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
ORG = "org_2ySynthetic"
SUB = "user_2xSynthetic"
KEY = ("user", "clerk", SUB, ORG)


def principal(provider: str = "clerk", subject: str = SUB, org: str = ORG) -> Principal:
    return Principal(provider=provider, subject=subject, org_external_id=org)


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, app_env=AppEnv.TEST, **kw)  # type: ignore[call-arg]


# ---------------------------------------------------------------- negative cache


def test_negative_cache_remembers_for_sixty_seconds() -> None:
    assert timedelta(seconds=60) == NEGATIVE_TTL
    cache = NegativeCache()
    with clock.frozen_at(NOW):
        assert not cache.hit(KEY)
        cache.add(KEY)
        assert cache.hit(KEY)
        clock.advance(timedelta(seconds=59))
        assert cache.hit(KEY)
        clock.advance(timedelta(seconds=1))
        assert not cache.hit(KEY)
        assert len(cache) == 0


def test_negative_cache_keys_are_exact() -> None:
    cache = NegativeCache()
    with clock.frozen_at(NOW):
        cache.add(KEY)
        assert not cache.hit(("membership", "clerk", SUB, ORG))
        assert not cache.hit(("user", "clerk", SUB, "org_other"))
        assert not cache.hit(("user", "clerk", "user_other", ORG))
        assert not cache.hit(("user", "oidc", SUB, ORG))


def test_negative_cache_is_bounded_dropping_expired_then_oldest() -> None:
    cache = NegativeCache(max_entries=3)
    with clock.frozen_at(NOW):
        cache.add(("user", "clerk", "a", ORG))
        clock.advance(timedelta(seconds=30))
        cache.add(("user", "clerk", "b", ORG))
        cache.add(("user", "clerk", "c", ORG))
        clock.advance(timedelta(seconds=31))  # "a" expired, "b" and "c" live
        cache.add(("user", "clerk", "d", ORG))
        assert len(cache) == 3
        cache.add(("user", "clerk", "e", ORG))  # full of live entries: the oldest ("b") goes
        assert len(cache) == 3
        assert not cache.hit(("user", "clerk", "b", ORG))
        assert all(cache.hit(("user", "clerk", s, ORG)) for s in ("c", "d", "e"))
        cache.add(("user", "clerk", "e", ORG))  # re-adding refreshes, never grows
        assert len(cache) == 3


# ---------------------------------------------------------------- when the directory is asked


def test_jit_directory_only_for_clerk_with_a_secret_key() -> None:
    assert jit_directory(settings()) is None  # fake
    assert jit_directory(settings(auth_provider="oidc", clerk_secret_key="sk_test_x")) is None
    assert jit_directory(settings(auth_provider="clerk")) is None  # no secret key
    found = jit_directory(settings(auth_provider="clerk", clerk_secret_key="sk_test_x"))
    assert isinstance(found, ClerkOrganizationDirectory)


@pytest.mark.parametrize("provider", ["fake", "oidc"])
def test_fake_and_oidc_principals_never_get_a_directory(provider: str) -> None:
    service = AuthService(None, FakeOrganizationDirectory())  # type: ignore[arg-type]
    assert service._jit_directory(principal(provider)) is None


def test_clerk_principal_gets_the_injected_directory() -> None:
    directory = FakeOrganizationDirectory()
    service = AuthService(None, directory)  # type: ignore[arg-type]
    assert service._jit_directory(principal()) is directory


def test_default_directory_comes_from_settings_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    directory = FakeOrganizationDirectory()

    def _resolve(_: Settings | None = None) -> FakeOrganizationDirectory:
        calls.append(1)
        return directory

    monkeypatch.setattr(auth_service, "jit_directory", _resolve)
    service = AuthService(None)  # type: ignore[arg-type]
    assert service._jit_directory(principal("fake")) is None
    assert calls == []  # not even looked up for other providers
    assert service._jit_directory(principal()) is directory
    assert service._jit_directory(principal()) is directory
    assert calls == [1]


# ---------------------------------------------------------------- provider answers -> outcome


@dataclass
class World:
    tenant: object | None = object()
    refused: bool = False
    users: list[dict[str, Any]] = field(default_factory=list)
    memberships: list[dict[str, Any]] = field(default_factory=list)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    """Stand-ins for the session and the shared provisioning helpers."""
    state = World()
    auth_service.negative_cache.clear()

    @asynccontextmanager
    async def _session(_: object) -> AsyncIterator[object]:
        yield object()

    class _Tenants:
        def __init__(self, _: object) -> None: ...

        async def get_by_external_org_id(self, _: str) -> object | None:
            return state.tenant

    class _Screening:
        def __init__(self, _: object) -> None: ...

        async def refused_org(self, _: str) -> object | None:
            return object() if state.refused else None

    async def _ensure_user(_: object, **kw: Any) -> uuid.UUID:
        state.users.append(kw)
        return uuid.uuid4()

    async def _ensure_membership(_: object, *args: Any, **kw: Any) -> bool:
        state.memberships.append({"args": args, **kw})
        return True

    monkeypatch.setattr(auth_service, "system_session", _session)
    monkeypatch.setattr(auth_service, "TenantRepository", _Tenants)
    monkeypatch.setattr(auth_service, "SignupScreeningRepository", _Screening)
    monkeypatch.setattr(auth_service, "ensure_user", _ensure_user)
    monkeypatch.setattr(auth_service, "ensure_membership", _ensure_membership)
    yield state
    auth_service.negative_cache.clear()


def account() -> _Account:
    return _Account(uuid.uuid4(), "asha@example.test", uuid.uuid4(), False)


async def test_found_user_is_provisioned_with_the_directory_email_and_name(world: World) -> None:
    directory = FakeOrganizationDirectory()
    directory.users[SUB] = DirectoryUser(
        subject=SUB, email="asha@example.test", first_name="Asha", last_name="Rao"
    )
    service = AuthService(None, directory)  # type: ignore[arg-type]
    assert await service._provision_user(principal(), ORG) is not None
    (call,) = world.users
    assert call == {
        "provider": "clerk",
        "subject": SUB,
        "email": "asha@example.test",
        "name": "Asha Rao",
        "update": False,
    }


async def test_user_negative_answers_and_errors_are_cached(world: World) -> None:
    directory = FakeOrganizationDirectory()
    service = AuthService(None, directory)  # type: ignore[arg-type]
    with clock.frozen_at(NOW):
        assert await service._provision_user(principal(), ORG) is None  # no such user
        assert await service._provision_user(principal(), ORG) is None  # cached
        assert directory.lookups == [("user", SUB)]
        clock.advance(timedelta(seconds=61))
        directory.fail_next = DirectoryError("clerk 503", retryable=True)
        assert await service._provision_user(principal(), ORG) is None  # error
        assert await service._provision_user(principal(), ORG) is None  # cached
        assert directory.lookups == [("user", SUB)] * 2
    assert world.users == []


async def test_user_answer_for_another_subject_is_refused(world: World) -> None:
    directory = FakeOrganizationDirectory()
    directory.users[SUB] = DirectoryUser(subject="user_someone_else", email="x@example.test")
    service = AuthService(None, directory)  # type: ignore[arg-type]
    assert await service._provision_user(principal(), ORG) is None
    assert world.users == []


async def test_refused_org_answers_workspace_refused_without_asking(world: World) -> None:
    world.tenant, world.refused = None, True
    directory = FakeOrganizationDirectory()
    service = AuthService(None, directory)  # type: ignore[arg-type]
    with pytest.raises(PermissionDeniedError) as denied:
        await service._provision_user(principal(), ORG)
    assert denied.value.details == {"code": "workspace_refused"}
    assert directory.lookups == []


async def test_found_membership_is_ensured_in_the_accounts_tenant(world: World) -> None:
    directory = FakeOrganizationDirectory()
    directory.memberships[(ORG, SUB)] = DirectoryMembership(
        org_external_id=ORG, user_subject=SUB, role="org:admin", org_created_by=SUB
    )
    service = AuthService(None, directory)  # type: ignore[arg-type]
    who = account()
    assert await service._provision_membership(principal(), ORG, who)
    (call,) = world.memberships
    assert call == {
        "args": (who.tenant_id, who.user_id),
        "email": who.email,
        "is_creator": True,
        "reactivate": False,
    }


async def test_membership_of_another_org_or_user_is_refused(world: World) -> None:
    directory = FakeOrganizationDirectory()
    service = AuthService(None, directory)  # type: ignore[arg-type]
    for found in (
        DirectoryMembership(org_external_id="org_other", user_subject=SUB, role="org:member"),
        DirectoryMembership(org_external_id=ORG, user_subject="user_other", role="org:member"),
    ):
        auth_service.negative_cache.clear()
        directory.memberships[(ORG, SUB)] = found
        assert not await service._provision_membership(principal(), ORG, account())
    assert world.memberships == []


async def test_membership_negative_answers_and_errors_are_cached(world: World) -> None:
    directory = FakeOrganizationDirectory()
    service = AuthService(None, directory)  # type: ignore[arg-type]
    with clock.frozen_at(NOW):
        directory.fail_next = DirectoryError("clerk unreachable: ReadTimeout", retryable=True)
        assert not await service._provision_membership(principal(), ORG, account())
        assert not await service._provision_membership(principal(), ORG, account())
        assert directory.lookups == [("membership", ORG, SUB)]
        clock.advance(timedelta(seconds=60))
        assert not await service._provision_membership(principal(), ORG, account())  # "no"
        assert not await service._provision_membership(principal(), ORG, account())
        assert directory.lookups == [("membership", ORG, SUB)] * 2
    assert world.memberships == []


@pytest.mark.parametrize("provider", ["fake", "oidc"])
async def test_other_providers_never_provision(world: World, provider: str) -> None:
    directory = FakeOrganizationDirectory()
    directory.users[SUB] = DirectoryUser(subject=SUB, email="asha@example.test")
    directory.memberships[(ORG, SUB)] = DirectoryMembership(
        org_external_id=ORG, user_subject=SUB, role="org:member"
    )
    service = AuthService(None, directory)  # type: ignore[arg-type]
    assert await service._provision_user(principal(provider), ORG) is None
    assert not await service._provision_membership(principal(provider), ORG, account())
    assert directory.lookups == []
    assert world.users == world.memberships == []
