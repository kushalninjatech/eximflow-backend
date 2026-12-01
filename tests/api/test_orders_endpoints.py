"""Orders endpoints without a database: services and auth replaced via dependency overrides."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_current_user, get_quotation_service, get_requirement_service
from app.core.constants import Role
from app.core.order_constants import OrderGroupBy
from app.core.permissions import can_see_costs, permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.orders import Board
from app.schemas.pagination import Page

URL = "/api/v1/orders"


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


class FakeRequirements:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list(self, **kw: Any) -> Page[Any]:
        self.calls.append(("list", kw))
        return Page(items=[], next_cursor=None)

    async def board(self, **kw: Any) -> Board[Any]:
        self.calls.append(("board", kw))
        return Board(group_by=kw["group_by"].value, groups=[])


@pytest.fixture
def fake(app: FastAPI) -> FakeRequirements:
    service = FakeRequirements()
    app.dependency_overrides[get_current_user] = lambda: user(Role.OPS)
    app.dependency_overrides[get_requirement_service] = lambda: service
    app.dependency_overrides[get_quotation_service] = lambda: service
    return service


async def test_list_passes_filters(client: httpx.AsyncClient, fake: FakeRequirements) -> None:
    customer = uuid.uuid4()
    r = await client.get(
        f"{URL}/requirements",
        params=[
            ("status", "new"),
            ("status", "quoted"),
            ("customer_id", str(customer)),
            ("q", "acetone"),
        ],
    )
    assert r.status_code == 200
    assert r.json() == {"items": [], "next_cursor": None}
    kind, kw = fake.calls[0]
    assert kind == "list"
    assert [s.value for s in kw["statuses"]] == ["new", "quoted"]
    assert kw["customer_id"] == customer
    assert kw["q"] == "acetone"


async def test_group_by_returns_a_board_with_per_group_limit(
    client: httpx.AsyncClient, fake: FakeRequirements
) -> None:
    r = await client.get(f"{URL}/quotations", params={"group_by": "customer", "limit": 7})
    assert r.json() == {"group_by": "customer", "groups": []}
    kind, kw = fake.calls[0]
    assert (kind, kw["group_by"], kw["per_group"]) == ("board", OrderGroupBy.CUSTOMER, 7)
    r = await client.get(f"{URL}/quotations", params={"group_by": "stage"})
    assert fake.calls[1][1]["per_group"] == 20


@pytest.mark.parametrize(
    "params",
    [{"group_by": "stage", "cursor": "abc"}],
)
async def test_board_refuses_a_cursor(
    client: httpx.AsyncClient, fake: FakeRequirements, params: dict[str, str]
) -> None:
    assert (await client.get(f"{URL}/requirements", params=params)).status_code == 400


@pytest.mark.parametrize(
    "params",
    [
        {"group_by": "supplier"},
        {"status": "shipped"},
        {"limit": 0},
        {"limit": 201},
        {"q": "x" * 101},
    ],
)
async def test_bad_query_is_422(
    client: httpx.AsyncClient, fake: FakeRequirements, params: dict[str, Any]
) -> None:
    assert (await client.get(f"{URL}/requirements", params=params)).status_code == 422


class Never:
    async def update(self, *a: Any, **kw: Any) -> None:
        raise AssertionError("service must not be called")


async def test_patch_without_if_match_is_428(client: httpx.AsyncClient, app: FastAPI) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(Role.OPS)
    app.dependency_overrides[get_quotation_service] = lambda: Never()
    r = await client.patch(f"{URL}/quotations/{uuid.uuid4()}", json={"notes": "x"})
    assert r.status_code == 428


@pytest.mark.parametrize(
    ("role", "status"),
    [
        (Role.VIEWER, 403),
        (Role.FINANCE, 403),
        (Role.OPS, 428),
        (Role.ADMIN, 428),
        (Role.OWNER, 428),
    ],
)
async def test_write_permission_by_role(
    client: httpx.AsyncClient, app: FastAPI, role: Role, status: int
) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)
    app.dependency_overrides[get_quotation_service] = lambda: Never()
    r = await client.patch(f"{URL}/quotations/{uuid.uuid4()}", json={"notes": "x"})
    assert r.status_code == status


@pytest.mark.parametrize(
    ("role", "visible"),
    [
        (Role.OWNER, True),
        (Role.ADMIN, True),
        (Role.OPS, True),
        (Role.FINANCE, True),
        (Role.VIEWER, False),
    ],
)
def test_cost_visibility_by_role(role: Role, visible: bool) -> None:
    assert can_see_costs(permissions_for(role)) is visible


async def test_unauthenticated_is_401(client: httpx.AsyncClient) -> None:
    assert (await client.get(f"{URL}/quotations")).status_code == 401
