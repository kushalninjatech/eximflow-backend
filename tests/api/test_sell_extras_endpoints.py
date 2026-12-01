"""Sell-extras endpoints without a database (ADRs 0136-0138): role gates, If-Match before the
service is called, request validation, and what is passed to the services."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_buyer_po_service,
    get_current_user,
    get_idempotency_service,
    get_lc_terms_sheet_service,
    get_sample_service,
)
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page

API = "/api/v1"
ID = uuid.uuid4()
SO = f"{API}/orders/sales-orders/{ID}"


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.answer: Any = None

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            return self.answer

        return call


class PassThrough:
    async def run(self, key: str | None, **kw: Any) -> Any:
        return await kw["call"]()


@pytest.fixture
def role() -> Role:
    return Role.SALES


@pytest.fixture
def fake(app: FastAPI, role: Role) -> Recorder:
    service = Recorder()
    app.dependency_overrides[get_current_user] = lambda: user(role)
    for dep in (get_sample_service, get_buyer_po_service, get_lc_terms_sheet_service):
        app.dependency_overrides[dep] = lambda: service
    app.dependency_overrides[get_idempotency_service] = PassThrough
    return service


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PATCH", f"{API}/samples/{ID}", {"notes": "x"}),
        ("DELETE", f"{API}/samples/{ID}", None),
        ("PATCH", f"{SO}/buyer-pos/{ID}", {}),
        (
            "POST",
            f"{SO}/buyer-pos/{ID}/decisions",
            {"items": [{"difference_id": str(ID), "decision": "accepted"}]},
        ),
        ("PATCH", f"{SO}/lc-terms-sheets/{ID}", {"notes": "x"}),
    ],
)
async def test_writes_to_a_record_need_if_match(
    client: httpx.AsyncClient, fake: Recorder, method: str, path: str, body: dict[str, Any] | None
) -> None:
    r = await client.request(method, path, json=body)
    assert r.status_code == 428, r.text
    assert fake.calls == []


@pytest.mark.parametrize("role", [Role.VIEWER])
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", f"{API}/samples", {}),
        ("POST", f"{API}/samples/{ID}/dispatch", {"courier_name": "X"}),
        ("POST", f"{API}/samples/{ID}/convert-to-quotation", {}),
        ("POST", f"{SO}/buyer-pos", {}),
        ("POST", f"{SO}/buyer-pos/extract", {"document_id": str(ID)}),
        ("POST", f"{SO}/lc-terms-sheets", {}),
        ("POST", f"{SO}/lc-terms-sheets/{ID}/mark-sent", {}),
    ],
)
async def test_viewers_cant_write(
    client: httpx.AsyncClient, fake: Recorder, method: str, path: str, body: dict[str, Any]
) -> None:
    r = await client.request(method, path, json=body)
    assert r.status_code == 403, r.text
    assert fake.calls == []


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (f"{API}/samples", {"customer_id": str(ID), "lines": []}),
        (f"{API}/samples/{ID}/feedback", {"outcome": "rejected"}),
        (f"{API}/samples/{ID}/transitions", {"to": "converted"}),
        (
            f"{SO}/buyer-pos",
            {"lines": [{"description": "x", "quantity": "1.5", "unit": "KGM", "unit_price": 1.2}]},
        ),
        (f"{SO}/lc-terms-sheets", {"port_of_loading": ""}),
    ],
)
async def test_bodies_are_validated_before_the_service(
    client: httpx.AsyncClient, fake: Recorder, path: str, body: dict[str, Any]
) -> None:
    r = await client.post(path, json=body)
    assert r.status_code == 422, r.text
    assert fake.calls == []


async def test_list_filters_reach_the_service(client: httpx.AsyncClient, fake: Recorder) -> None:
    fake.answer = Page(items=[], next_cursor=None)
    r = await client.get(
        f"{API}/samples",
        params={"status": "dispatched", "customer_id": str(ID), "q": "SC1", "limit": 5},
    )
    assert r.status_code == 200, r.text
    name, _, kwargs = fake.calls[0]
    assert name == "list"
    assert (kwargs["status"].value, kwargs["customer_id"], kwargs["q"], kwargs["limit"]) == (
        "dispatched",
        ID,
        "SC1",
        5,
    )
    assert (await client.get(f"{API}/samples", params={"limit": 500})).status_code == 422
    fake.answer = []
    assert (await client.get(f"{SO}/buyer-pos")).json() == []
    assert fake.calls[-1] == ("revisions", (ID,), {})
    assert (await client.get(f"{SO}/lc-terms-sheets")).json() == []
    assert fake.calls[-1] == ("revisions", (ID,), {})
