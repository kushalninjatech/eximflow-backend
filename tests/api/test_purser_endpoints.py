"""Purser, memory and skills endpoints without a database (dependency overrides): parsing,
permissions, and what reaches the services."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_memory_service,
    get_purser_service,
    get_skill_service,
)
from app.core.constants import Role
from app.core.exceptions import NotFoundError
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email=f"{role.value}@example.test",
        permissions=permissions_for(role),
    )


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        async def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, (args, kwargs)))
            raise NotFoundError("stub")

        return method


@pytest.fixture
def stub() -> Recorder:
    return Recorder()


def wire(app: FastAPI, stub: Recorder, role: Role) -> CurrentUser:
    u = user(role)
    app.dependency_overrides[get_current_user] = lambda: u
    app.dependency_overrides[get_purser_service] = lambda: stub
    app.dependency_overrides[get_memory_service] = lambda: stub
    app.dependency_overrides[get_skill_service] = lambda: stub
    return u


async def test_ask_passes_the_person_and_question(
    app: FastAPI, client: httpx.AsyncClient, stub: Recorder
) -> None:
    u = wire(app, stub, Role.VIEWER)
    cid = uuid.uuid4()
    r = await client.post(f"/api/v1/purser/conversations/{cid}/messages", json={"content": " hi "})
    assert r.status_code == 404
    name, (args, _) = stub.calls[0]
    assert name == "ask"
    assert args[0] == u
    assert args[1] == cid
    assert args[2].content == "hi"


@pytest.mark.parametrize(
    "body",
    [{}, {"content": ""}, {"content": "x" * 4001}, {"content": "hi", "tools": ["x"]}],
)
async def test_ask_validates_the_body(
    app: FastAPI, client: httpx.AsyncClient, stub: Recorder, body: dict[str, Any]
) -> None:
    wire(app, stub, Role.OWNER)
    r = await client.post(f"/api/v1/purser/conversations/{uuid.uuid4()}/messages", json=body)
    assert r.status_code == 422
    assert stub.calls == []


async def test_memory_decisions_need_master_write(
    app: FastAPI, client: httpx.AsyncClient, stub: Recorder
) -> None:
    wire(app, stub, Role.FINANCE)
    r = await client.post(f"/api/v1/memory/{uuid.uuid4()}/confirm")
    assert r.status_code == 403
    assert stub.calls == []


async def test_memory_list_filters_are_typed(
    app: FastAPI, client: httpx.AsyncClient, stub: Recorder
) -> None:
    wire(app, stub, Role.VIEWER)
    assert (await client.get("/api/v1/memory?status=maybe")).status_code == 422
    await client.get("/api/v1/memory?status=proposed&scope=party")
    name, (_, kwargs) = stub.calls[0]
    assert name == "list"
    assert kwargs["status"].value == "proposed"
    assert kwargs["scope"].value == "party"


async def test_skill_writes_need_automations_manage(
    app: FastAPI, client: httpx.AsyncClient, stub: Recorder
) -> None:
    wire(app, stub, Role.OPS)
    r = await client.post(f"/api/v1/skills/{uuid.uuid4()}/versions/1/activate")
    assert r.status_code == 403
    r = await client.post(f"/api/v1/skills/{uuid.uuid4()}/rollback")
    assert r.status_code == 403
    assert stub.calls == []
