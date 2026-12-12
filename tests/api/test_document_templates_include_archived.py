"""`GET /document-templates?include_archived=true` without a database: the flag reaches the
service, needs `records:archived`, and is validated."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user, get_document_template_service
from app.core import copy
from app.core.constants import Role
from app.core.permissions import Permission, permissions_for
from app.schemas.auth import CurrentUser

URL = "/api/v1/document-templates"


class StubTemplates:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def search(self, **kw: Any) -> dict[str, Any]:
        self.calls.append(kw)
        return {"items": [], "next_cursor": None}


def _user(role: Role, permissions: frozenset[Permission] | None = None) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email=f"{role.value}@example.test",
        permissions=permissions if permissions is not None else permissions_for(role),
    )


@pytest.fixture
def stub(app: FastAPI) -> Iterator[StubTemplates]:
    templates = StubTemplates()
    app.dependency_overrides[get_document_template_service] = lambda: templates
    yield templates
    app.dependency_overrides.clear()


def _as(app: FastAPI, user: CurrentUser) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


async def test_flag_is_passed_to_the_service(
    app: FastAPI, client: httpx.AsyncClient, stub: StubTemplates
) -> None:
    _as(app, _user(Role.ADMIN))
    assert (await client.get(URL)).status_code == 200
    assert (await client.get(f"{URL}?include_archived=true&type=CI")).status_code == 200
    first, second = stub.calls
    assert first["include_archived"] is False
    assert first["document_type_code"] is None
    assert second["include_archived"] is True
    assert second["document_type_code"].value == "CI"


async def test_flag_needs_records_archived(
    app: FastAPI, client: httpx.AsyncClient, stub: StubTemplates
) -> None:
    perms = permissions_for(Role.ADMIN) - {Permission.RECORDS_ARCHIVED}
    assert Permission.SETTINGS_MANAGE in perms
    _as(app, _user(Role.ADMIN, perms))
    r = await client.get(f"{URL}?include_archived=true")
    assert r.status_code == 403
    assert r.json()["detail"] == copy.ARCHIVE["admins_only"]
    assert stub.calls == []
    assert (await client.get(URL)).status_code == 200
    assert len(stub.calls) == 1


@pytest.mark.parametrize("role", [Role.OPERATIONS, Role.FINANCE, Role.VIEWER])
@pytest.mark.parametrize("query", ["", "?include_archived=true"])
async def test_non_admins_are_refused(
    app: FastAPI, client: httpx.AsyncClient, stub: StubTemplates, role: Role, query: str
) -> None:
    _as(app, _user(role))
    assert (await client.get(f"{URL}{query}")).status_code == 403
    assert stub.calls == []


async def test_flag_must_be_boolean(
    app: FastAPI, client: httpx.AsyncClient, stub: StubTemplates
) -> None:
    _as(app, _user(Role.ADMIN))
    assert (await client.get(f"{URL}?include_archived=notabool")).status_code == 422
    assert stub.calls == []
