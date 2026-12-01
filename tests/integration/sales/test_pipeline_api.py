"""The sales pipeline (SAL-01, ADR 0089): counts and values by stage, per currency and in the base
currency with the recorded rate noted; unconverted currencies, closed stages, the customer filter,
archived drafts and superseded revisions left out."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    QT,
    SO,
    Master,
    create_quotation,
    if_match,
    line,
    master,
    requirement,
    sent_quotation,
)
from tests.integration.sales.support import PIPELINE, ok, record_rate


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


def _group(pipeline: dict[str, Any], kind: str) -> dict[str, Any]:
    return next(g for g in pipeline["groups"] if g["kind"] == kind)


def _stage(pipeline: dict[str, Any], kind: str, status: str) -> dict[str, Any]:
    return next(s for s in _group(pipeline, kind)["stages"] if s["status"] == status)


def _today() -> str:
    return clock.now().date().isoformat()


async def test_values_by_stage_in_the_base_currency(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    # Base currency INR (the workspace fixture). 1 USD = 83.25 INR recorded today.
    await record_rate(client, ws, "USD", "INR", "83.25", _today())
    await create_quotation(client, ws, m.customer, [line(m.acetone, "1000", "1.2500")])
    await create_quotation(client, ws, m.customer, [line(m.toluene, "100", "2.0000")])
    await create_quotation(client, ws, m.customer, [line(m.cumin, "10", "5.0000")], currency="EUR")
    await sent_quotation(client, ws, m.customer, [line(m.acetone, "200", "1.0000")])
    await requirement(
        client,
        ws,
        m.customer,
        currency="USD",
        lines=[
            {"description": "Acetone", "quantity": "1000", "unit": "KGM", "target_price": "1.1"},
            {"description": "No target", "quantity": "10", "unit": "KGM"},
        ],
    )
    p = await ok(await client.get(PIPELINE, headers=ws.headers()))
    assert p["base_currency"] == "INR"
    assert p["as_of"] == _today()
    assert [f["currency"] for f in p["fx"]] == ["USD"]
    assert p["fx"][0]["rate"] == "83.25"

    drafts = _stage(p, "quotation", "draft")
    assert drafts["count"] == 3
    assert drafts["totals"] == [
        {"currency": "EUR", "amount": "50.0000"},
        {"currency": "USD", "amount": "1450.0000"},
    ]
    # USD 1,450.00 x 83.25 = INR 120,712.50; EUR has no rate.
    assert drafts["value_base"] == "120712.5000"
    assert drafts["unconverted"] == ["EUR"]
    sent = _stage(p, "quotation", "sent")
    assert (sent["count"], sent["value_base"]) == (1, "16650.0000")
    group = _group(p, "quotation")
    assert group["count"] == 4
    assert Decimal(group["value_base"]) == Decimal("137362.50")
    assert group["unconverted"] == ["EUR"]

    enquiries = _stage(p, "requirement", "new")
    assert enquiries["count"] == 1
    assert enquiries["totals"] == [{"currency": "USD", "amount": "1100.0000"}]
    assert enquiries["value_base"] == "91575.0000"
    # Open stages only by default.
    assert [s["status"] for s in _group(p, "sales_order")["stages"]] == [
        "draft",
        "pi_issued",
        "confirmed",
        "partially_shipped",
        "shipped",
    ]
    assert _stage(p, "sales_order", "draft")["value_base"] is None


async def test_closed_stages_customer_filter_and_what_never_counts(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    v1 = await sent_quotation(client, ws, m.customer, [line(m.acetone, "100", "1.0000")])
    await ok(await client.post(f"{QT}/{v1['id']}/revise", headers=ws.headers()), 201)
    archived = await create_quotation(client, ws, m.customer, [line(m.acetone)])
    r = await client.delete(f"{QT}/{archived['id']}", headers=if_match(ws, archived["version"]))
    assert r.status_code == 204
    other = await sent_quotation(client, ws, m.customer2, [line(m.toluene, "10", "1.0000")])
    accepted = await ok(await client.post(f"{QT}/{other['id']}/accept", headers=ws.headers()), 201)
    p = await ok(await client.get(PIPELINE, headers=ws.headers()))
    # v1 superseded (never counted), v2 draft, the archived draft left out.
    assert _stage(p, "quotation", "draft")["count"] == 1
    assert _stage(p, "quotation", "sent")["count"] == 0
    assert "accepted" not in [s["status"] for s in _group(p, "quotation")["stages"]]
    so_stage = _stage(p, "sales_order", accepted["sales_order"]["status"])
    assert so_stage["count"] == 1

    closed = await ok(
        await client.get(PIPELINE, params={"include_closed": "true"}, headers=ws.headers())
    )
    assert _stage(closed, "quotation", "accepted")["count"] == 1
    assert "superseded" not in [s["status"] for s in _group(closed, "quotation")["stages"]]

    mine = await ok(
        await client.get(PIPELINE, params={"customer_id": m.customer2}, headers=ws.headers())
    )
    assert _group(mine, "quotation")["count"] == 0
    assert _group(mine, "sales_order")["count"] == 1


async def test_viewers_see_the_pipeline_and_tenants_are_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    await create_quotation(client, ws, m.customer, [line(m.acetone)])
    viewer = await ws.add_member(Role.VIEWER)
    seen = await ok(await client.get(PIPELINE, headers=viewer))
    assert _group(seen, "quotation")["count"] == 1
    theirs = await ok(await client.get(PIPELINE, headers=other_ws.headers()))
    assert all(g["count"] == 0 for g in theirs["groups"])
    assert theirs["base_currency"] == "EUR"


async def test_orders_are_valued_in_the_base_currency(
    client: httpx.AsyncClient, make_workspace: Any
) -> None:
    usd = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    m = await master(client, usd)
    body = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Houston",
        "lines": [line(m.acetone, "100", "2.5000")],
    }
    await ok(await client.post(SO, json=body, headers=usd.headers()), 201)
    p = await ok(await client.get(PIPELINE, headers=usd.headers()))
    draft = _stage(p, "sales_order", "draft")
    assert (draft["count"], draft["value_base"], draft["unconverted"]) == (1, "250.0000", [])
    assert p["fx"] == []
