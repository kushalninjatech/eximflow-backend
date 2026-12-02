"""Money-gaps endpoints without a database (ADR 0121-0123): routing, permissions, If-Match and
validation, with the services replaced through dependency overrides."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_advance_service,
    get_current_user,
    get_outgoing_payment_service,
    get_owner_dashboard_service,
    get_payment_service,
    get_realised_fx_service,
    get_statement_service,
)
from app.core.constants import Role
from app.core.exceptions import ConflictError
from app.core.money_constants import DashboardPeriod, RealisedFxGroupBy
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page

API = "/api/v1"
ID = str(uuid.uuid4())
OTHER = str(uuid.uuid4())


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


def stop() -> ConflictError:
    """Raised by the fake once it has recorded the call (no response model to build)."""
    return ConflictError("stopped by the test", details={"code": "test_stop"})


class Fake:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kw: Any) -> Any:
            self.calls.append((name, args, kw))
            if name == "list":
                return Page(items=[], next_cursor=None)
            raise stop()

        return call


@pytest.fixture
def fake(app: FastAPI) -> Fake:
    service = Fake()
    for dep in (
        get_advance_service,
        get_payment_service,
        get_statement_service,
        get_realised_fx_service,
        get_outgoing_payment_service,
        get_owner_dashboard_service,
    ):
        app.dependency_overrides[dep] = lambda: service
    return service


def as_(app: FastAPI, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)


async def reached(client: httpx.AsyncClient, method: str, url: str, **kw: Any) -> None:
    r = await client.request(method, API + url, **kw)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "test_stop"


@pytest.mark.parametrize(
    ("role", "method", "url", "body"),
    [
        (
            Role.OPERATIONS,
            "POST",
            f"/advances/{ID}/apply",
            {"lines": [{"invoice_id": ID, "amount": "1"}]},
        ),
        (Role.VIEWER, "POST", f"/payments/{ID}/advances", {"sales_order_id": ID, "amount": "1"}),
        (Role.SALES, "POST", f"/advances/{ID}/release", {"reason": "x"}),
        (Role.OPERATIONS, "GET", "/payments/realised-fx", None),
        (Role.OPERATIONS, "GET", f"/parties/{ID}/statement", None),
        (Role.OPERATIONS, "POST", "/outgoing-payments", {}),
        (Role.ADMIN, "POST", f"/outgoing-payments/{ID}/transitions", {"to": "recorded"}),
    ],
)
async def test_permissions_come_first(
    app: FastAPI,
    client: httpx.AsyncClient,
    fake: Fake,
    role: Role,
    method: str,
    url: str,
    body: dict[str, Any] | None,
) -> None:
    as_(app, role)
    r = await client.request(method, API + url, json=body)
    assert r.status_code == 403, r.text
    assert fake.calls == []


async def test_apply_passes_the_version_only_when_sent(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_(app, Role.FINANCE)
    body = {"lines": [{"invoice_id": OTHER, "amount": "10.00"}]}
    await reached(client, "POST", f"/advances/{ID}/apply", json=body)
    await reached(client, "POST", f"/advances/{ID}/apply", json=body, headers={"If-Match": 'W/"3"'})
    assert [c[2]["expected_version"] for c in fake.calls] == [None, 3]
    r = await client.post(
        f"{API}/advances/{ID}/apply",
        json={"lines": [{"invoice_id": OTHER, "amount": 10.0}]},
    )
    assert r.status_code == 422  # never a float


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("DELETE", f"/advances/{ID}/applications/{OTHER}", None),
        ("POST", f"/advances/{ID}/release", {"reason": "Refund agreed"}),
        ("PATCH", f"/outgoing-payments/{ID}", {"notes": "x"}),
        ("POST", f"/outgoing-payments/{ID}/transitions", {"to": "recorded"}),
    ],
)
async def test_changes_need_if_match(
    app: FastAPI,
    client: httpx.AsyncClient,
    fake: Fake,
    method: str,
    url: str,
    body: dict[str, Any] | None,
) -> None:
    as_(app, Role.OWNER)
    r = await client.request(method, API + url, json=body)
    assert r.status_code == 428, r.text
    assert fake.calls == []


async def test_release_and_cancel_need_a_reason(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_(app, Role.OWNER)
    headers = {"If-Match": 'W/"1"'}
    r = await client.post(f"{API}/advances/{ID}/release", json={}, headers=headers)
    assert r.status_code == 422
    r = await client.post(
        f"{API}/outgoing-payments/{ID}/transitions", json={"to": "cancelled"}, headers=headers
    )
    assert r.status_code == 422
    assert fake.calls == []


async def test_realised_fx_is_not_read_as_a_payment_id(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_(app, Role.FINANCE)
    await reached(
        client,
        "GET",
        "/payments/realised-fx",
        params={"group_by": "shipment", "date_from": "2026-11-01", "lines": "true"},
    )
    (name, _, kw) = fake.calls[0]
    assert name == "report"
    assert (kw["group_by"], kw["lines"], str(kw["date_from"])) == (
        RealisedFxGroupBy.SHIPMENT,
        True,
        "2026-11-01",
    )
    r = await client.get(f"{API}/payments/realised-fx", params={"group_by": "week"})
    assert r.status_code == 422


async def test_dashboard_period(app: FastAPI, client: httpx.AsyncClient, fake: Fake) -> None:
    as_(app, Role.VIEWER)
    await reached(client, "GET", "/dashboards/owner")
    await reached(client, "GET", "/dashboards/owner", params={"period": "quarter"})
    assert [c[1] for c in fake.calls] == [(DashboardPeriod.MONTH,), (DashboardPeriod.QUARTER,)]
    assert (await client.get(f"{API}/dashboards/owner", params={"period": "x"})).status_code == 422


async def test_lists_pass_their_filters(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_(app, Role.OWNER)
    r = await client.get(
        f"{API}/advances", params={"status": ["held", "applied"], "currency": "usd", "limit": 5}
    )
    assert r.status_code == 200
    r = await client.get(
        f"{API}/outgoing-payments",
        params={"status": "recorded", "kind": "advance", "purchase_order_id": ID},
    )
    assert r.status_code == 200
    advances, payments_out = (c[2] for c in fake.calls)
    assert ([s.value for s in advances["statuses"]], advances["currency"], advances["limit"]) == (
        ["held", "applied"],
        "USD",
        5,
    )
    assert (
        [s.value for s in payments_out["statuses"]],
        [k.value for k in payments_out["kinds"]],
        str(payments_out["purchase_order_id"]),
    ) == (["recorded"], ["advance"], ID)
