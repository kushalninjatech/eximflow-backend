"""C1 sales endpoints without a database: services and auth replaced via dependency overrides.
Role gates, If-Match handling, the arguments passed on, and validation of request bodies."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_cost_sheet_service,
    get_current_user,
    get_idempotency_service,
    get_pipeline_service,
    get_purchase_order_service,
    get_quotation_service,
    get_requirement_service,
    get_sales_order_service,
)
from app.core.constants import Role
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser

URL = "/api/v1"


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
    """Stands in for every sales service: records the call, answers with a canned value."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.answer: Any = None

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            return self.answer

        return call


class PassThrough:
    """Idempotency without a database: just run the call."""

    async def run(self, key: str | None, **kw: Any) -> Any:
        return await kw["call"]()


@pytest.fixture
def role() -> Role:
    return Role.SALES


@pytest.fixture
def fake(app: FastAPI, role: Role) -> Recorder:
    service = Recorder()
    app.dependency_overrides[get_current_user] = lambda: user(role)
    for dep in (
        get_requirement_service,
        get_quotation_service,
        get_sales_order_service,
        get_purchase_order_service,
        get_cost_sheet_service,
        get_pipeline_service,
    ):
        app.dependency_overrides[dep] = lambda: service
    app.dependency_overrides[get_idempotency_service] = PassThrough
    return service


ID = uuid.uuid4()


@pytest.mark.parametrize(
    "path",
    [
        f"/orders/requirements/{ID}",
        f"/orders/quotations/{ID}",
        f"/orders/sales-orders/{ID}",
        f"/orders/purchase-orders/{ID}",
    ],
)
async def test_delete_archives_with_the_version_from_if_match(
    client: httpx.AsyncClient, fake: Recorder, path: str
) -> None:
    r = await client.delete(f"{URL}{path}", headers={"If-Match": 'W/"4"'})
    assert r.status_code == 204, r.text
    name, args, kwargs = fake.calls[0]
    assert (name, args, kwargs) == ("archive", (ID,), {"expected_version": 4})
    # Without If-Match the service decides (it answers 428 after its own checks).
    assert (await client.delete(f"{URL}{path}")).status_code == 204
    assert fake.calls[1][2] == {"expected_version": None}
    bad = await client.delete(f"{URL}{path}", headers={"If-Match": "nope"})
    assert bad.status_code == 412


@pytest.mark.parametrize("role", [Role.VIEWER])
async def test_viewers_cant_write(client: httpx.AsyncClient, fake: Recorder) -> None:
    assert (await client.delete(f"{URL}/orders/quotations/{ID}")).status_code == 403
    r = await client.post(f"{URL}/costing/calculate", json={})
    assert r.status_code == 403
    r = await client.get(f"{URL}/orders/quotations/{ID}/cost-sheet")
    assert r.status_code == 403
    r = await client.post(
        f"{URL}/orders/quotations/{ID}/margin-approval", json={"decision": "approved"}
    )
    assert r.status_code == 403
    assert fake.calls == []


@pytest.mark.parametrize("role", [Role.FINANCE])
async def test_finance_reads_costs_and_decides_margins_but_doesnt_edit_sheets(
    client: httpx.AsyncClient, fake: Recorder
) -> None:
    from app.schemas.sales import CostSheetRead

    fake.answer = CostSheetRead(
        quotation_id=ID,
        exists=False,
        currency="USD",
        incoterm=None,
        margin_pct=None,
        target_incoterm=None,
        lines=[],
        elements=[],
        fx_rates=[],
        incentives=[],
        result=None,
        computed_at=None,
        applied_at=None,
        version=0,
        available_incentives=[],
    )
    r = await client.get(f"{URL}/orders/quotations/{ID}/cost-sheet")
    assert r.status_code == 200
    assert r.headers["ETag"] == 'W/"0"'
    put = await client.put(
        f"{URL}/orders/quotations/{ID}/cost-sheet",
        json={"lines": [{"quotation_line_id": str(ID)}]},
        headers={"If-Match": 'W/"0"'},
    )
    assert put.status_code == 403


async def test_amend_requires_if_match_and_a_reason(
    client: httpx.AsyncClient, fake: Recorder
) -> None:
    body = {"reason": "Buyer's request", "changes": {"notes": "x"}}
    r = await client.post(f"{URL}/orders/sales-orders/{ID}/amend", json=body)
    assert r.status_code == 428
    r = await client.post(
        f"{URL}/orders/sales-orders/{ID}/amend",
        json={"changes": {"notes": "x"}},
        headers={"If-Match": 'W/"1"'},
    )
    assert r.status_code == 422
    r = await client.post(
        f"{URL}/orders/sales-orders/{ID}/amend",
        json={"reason": "x", "changes": {}},
        headers={"If-Match": 'W/"1"'},
    )
    assert r.status_code == 422
    r = await client.post(
        f"{URL}/orders/sales-orders/{ID}/amend",
        json={"reason": "x", "changes": {"currency": "EUR"}},
        headers={"If-Match": 'W/"1"'},
    )
    assert r.status_code == 422  # the currency is not amendable
    assert fake.calls == []


async def test_cost_sheet_put_requires_if_match(client: httpx.AsyncClient, fake: Recorder) -> None:
    body = {"lines": [{"quotation_line_id": str(ID)}]}
    r = await client.put(f"{URL}/orders/quotations/{ID}/cost-sheet", json=body)
    assert r.status_code == 428


async def test_line_cancel_passes_the_line_and_optional_version(
    client: httpx.AsyncClient, fake: Recorder
) -> None:
    line_id = uuid.uuid4()
    r = await client.post(
        f"{URL}/orders/sales-orders/{ID}/lines/{line_id}/cancel",
        json={"qty": "5", "reason": "Short"},
    )
    # The recorder answers None: the response model refuses it, but the call went through.
    assert fake.calls[0][0] == "cancel_line"
    assert fake.calls[0][1][:2] == (ID, line_id)
    assert fake.calls[0][2] == {"expected_version": None}
    assert r.status_code in (200, 500)


async def test_pipeline_and_requirements_pass_their_filters(
    client: httpx.AsyncClient, fake: Recorder
) -> None:
    from app.schemas.sales import Pipeline

    fake.answer = Pipeline(base_currency="USD", as_of="2026-12-01", fx=[], groups=[])  # type: ignore[arg-type]
    customer = uuid.uuid4()
    r = await client.get(
        f"{URL}/orders/pipeline", params={"customer_id": str(customer), "include_closed": "true"}
    )
    assert r.status_code == 200
    assert fake.calls[0][2] == {"customer_id": customer, "include_closed": True}
    bad = await client.get(f"{URL}/orders/sales-orders/{ID}/requirements", params={"mode": "x"})
    assert bad.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"lines": [{"line_id": str(ID), "decision": "counter"}]},
        {"lines": [{"line_id": str(ID), "decision": "accepted", "counter_quantity": "2"}]},
        {"lines": []},
        {"lines": [{"line_id": str(ID), "decision": "maybe"}]},
    ],
)
async def test_response_bodies_are_validated(
    client: httpx.AsyncClient, fake: Recorder, body: dict[str, Any]
) -> None:
    r = await client.post(f"{URL}/orders/quotations/{ID}/responses", json=body)
    assert r.status_code == 422
    assert fake.calls == []


async def test_margin_decision_is_validated(client: httpx.AsyncClient, fake: Recorder) -> None:
    r = await client.post(
        f"{URL}/orders/quotations/{ID}/margin-approval", json={"decision": "maybe"}
    )
    assert r.status_code == 422
