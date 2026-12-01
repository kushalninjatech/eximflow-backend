"""Payments endpoints without a database: services and auth replaced via dependency overrides."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_incentive_service,
    get_payment_service,
    get_realisation_service,
    get_receivables_service,
)
from app.core.constants import Role
from app.core.payment_constants import AgeingBucket, InvoiceGroupBy, InvoiceStatus
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.pagination import Page
from app.schemas.payments import InvoiceBoard, PaymentsSummary

API = "/api/v1"


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


class Fake:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list(self, **kw: Any) -> Page[Any]:
        self.calls.append(("list", kw))
        return Page(items=[], next_cursor=None)

    async def list_rates(self, **kw: Any) -> Page[Any]:
        self.calls.append(("list_rates", kw))
        return Page(items=[], next_cursor=None)

    async def board(self, **kw: Any) -> InvoiceBoard:
        self.calls.append(("board", kw))
        return InvoiceBoard(group_by=kw["group_by"].value, groups=[])

    async def summary(self) -> PaymentsSummary:
        self.calls.append(("summary", {}))
        return PaymentsSummary(
            amounts_visible=False,
            money_in_motion=[],
            overdue=[],
            ageing=[],
            unallocated_payments=[],
            incentives_due=[],
            incentives_blocked=0,
            realisation_open=0,
            reminders_waiting=0,
        )


@pytest.fixture
def fake(app: FastAPI) -> Fake:
    service = Fake()
    for dep in (
        get_receivables_service,
        get_payment_service,
        get_realisation_service,
        get_incentive_service,
    ):
        app.dependency_overrides[dep] = lambda: service
    return service


def as_role(app: FastAPI, role: Role) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(role)


async def test_invoice_list_passes_filters(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    as_role(app, Role.VIEWER)
    customer = uuid.uuid4()
    r = await client.get(
        f"{API}/invoices",
        params=[
            ("status", "open"),
            ("status", "partially_paid"),
            ("bucket", "31_60"),
            ("customer_id", str(customer)),
            ("q", "INV"),
            ("limit", "5"),
        ],
    )
    assert r.status_code == 200
    kind, kw = fake.calls[0]
    assert kind == "list"
    assert kw["statuses"] == [InvoiceStatus.OPEN, InvoiceStatus.PARTIALLY_PAID]
    assert kw["bucket"] is AgeingBucket.D31_60
    assert kw["customer_id"] == customer
    assert kw["limit"] == 5


async def test_invoice_board(app: FastAPI, client: httpx.AsyncClient, fake: Fake) -> None:
    as_role(app, Role.OPS)
    r = await client.get(f"{API}/invoices", params={"group_by": "customer", "show_empty": "true"})
    assert r.json() == {"group_by": "customer", "groups": []}
    kind, kw = fake.calls[0]
    assert kind == "board"
    assert kw["group_by"] is InvoiceGroupBy.CUSTOMER
    assert kw["per_group"] == 20
    assert (await client.get(f"{API}/invoices", params={"bucket": "soon"})).status_code == 422


@pytest.mark.parametrize(
    ("role", "summary", "payments"),
    [
        (Role.OWNER, 200, 200),
        (Role.ADMIN, 200, 200),
        (Role.FINANCE, 200, 200),
        (Role.OPS, 200, 403),
        (Role.VIEWER, 200, 403),
    ],
)
async def test_role_matrix(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake, role: Role, summary: int, payments: int
) -> None:
    as_role(app, role)
    assert (await client.get(f"{API}/payments/summary")).status_code == summary
    assert (await client.get(f"{API}/payments")).status_code == payments
    assert (await client.get(f"{API}/fx-rates")).status_code == payments
    assert (await client.get(f"{API}/realisations")).status_code == 200
    assert (await client.get(f"{API}/incentives")).status_code == 200


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OPS, Role.VIEWER])
async def test_writes_need_finance_write(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake, role: Role
) -> None:
    as_role(app, role)
    body = {"amount": "1", "currency": "USD", "value_date": "2026-12-01"}
    assert (await client.post(f"{API}/payments", json=body)).status_code == 403
    r = await client.post(f"{API}/invoices", json={"sales_order_id": str(uuid.uuid4())})
    assert r.status_code == 403
    assert fake.calls == []
