"""Field-level hiding across read paths (ADR 0145): a custom role that hides one class (cost,
margin or supplier) loses exactly that class, on every path that shows it — quotation and order
reads, versions, purchase orders and their board, cost sheets, broker charges, supplier-cost
documents, search, record history and export columns — and its writes never enter or erase what
it can't see."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import PO, QT, SO, Master, line, master
from tests.integration.platform_access.support import (
    API,
    create_role,
    member_with_role,
    ok,
    problem,
    shipment_body,
)
from tests.integration.sales.support import GENERATE, confirmed_order, set_limits, thin_quotation

SALES = ["tenant:read", "master:read", "master:write", "trade:read", "trade:write"]


def _role(*classes: str) -> dict[str, Any]:
    return {
        "name": f"Sales hiding {'+'.join(classes)}",
        "permissions": [*SALES, "documents:write", "audit:read"],
        "hidden_fields": [{"field_class": c} for c in classes],
    }


async def _member(client: httpx.AsyncClient, ws: Workspace, *classes: str) -> dict[str, str]:
    return await member_with_role(client, ws, await create_role(client, ws, _role(*classes)))


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


@pytest.mark.parametrize(
    ("hidden", "cost", "margin", "supplier"),
    [
        (("cost",), False, True, True),
        (("margin",), True, False, True),
        (("supplier",), True, True, False),
    ],
)
async def test_quotation_reads_hide_exactly_the_hidden_class(
    client: httpx.AsyncClient,
    ws: Workspace,
    m: Master,
    hidden: tuple[str, ...],
    cost: bool,
    margin: bool,
    supplier: bool,
) -> None:
    q = await thin_quotation(client, ws, m)
    who = await _member(client, ws, *hidden)
    detail = await ok(await client.get(f"{QT}/{q['id']}", headers=who))
    assert (detail["cost_total"] is not None) is cost
    assert (detail["margin_pct"] is not None) is margin
    assert detail["total_amount"] is not None
    assert set(detail["hidden_fields"]) == set(hidden)
    [ln] = detail["lines"]
    assert (ln["unit_cost"] is not None) is cost
    assert (ln["supplier_id"] is not None) is supplier
    listed = await ok(await client.get(QT, headers=who))
    row = next(i for i in listed["items"] if i["id"] == q["id"])
    assert (row["cost_total"] is not None) is cost
    assert (row["margin_amount"] is not None) is margin
    versions = await ok(await client.get(f"{QT}/{q['id']}/versions", headers=who))
    assert (versions["versions"][0]["margin_pct"] is not None) is margin


async def test_sales_orders_and_purchase_orders_follow_the_policy(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await confirmed_order(client, ws, m)
    split = await ok(
        await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201
    )
    po = split["purchase_orders"][0]
    no_supplier = await _member(client, ws, "supplier")
    detail = await ok(await client.get(f"{SO}/{so['id']}", headers=no_supplier))
    assert detail["lines"][0]["supplier_id"] is None
    assert detail["lines"][0]["unit_cost"] is not None
    assert all(p["supplier_id"] is None for p in detail["purchase_orders"])
    po_read = await ok(await client.get(f"{PO}/{po['id']}", headers=no_supplier))
    assert (po_read["supplier_id"], po_read["supplier_name"]) == (None, None)
    assert po_read["total_amount"] is not None
    board = await client.get(PO, params={"group_by": "supplier"}, headers=no_supplier)
    problem(board, 403, "costs_hidden")
    by_stage = await ok(await client.get(PO, params={"group_by": "stage"}, headers=no_supplier))
    assert all(i["supplier_name"] is None for g in by_stage["groups"] for i in g["items"])
    no_cost = await _member(client, ws, "cost")
    po_read = await ok(await client.get(f"{PO}/{po['id']}", headers=no_cost))
    assert po_read["total_amount"] is None
    assert po_read["costs_visible"] is False
    assert all(ln["unit_price"] is None for ln in po_read["lines"])
    assert po_read["supplier_name"] is not None
    # Writing a purchase order needs to see its costs and its supplier.
    problem(await client.post(f"{SO}/{so['id']}/purchase-orders", headers=no_cost), 403)
    problem(
        await client.post(
            PO,
            json={
                "supplier_id": m.supplier,
                "currency": "USD",
                "lines": [line(m.acetone, "10", "1.0000")],
            },
            headers=no_supplier,
        ),
        403,
        "costs_hidden",
    )


async def test_cost_sheets_and_broker_charges(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await thin_quotation(client, ws, m)
    no_margin = await _member(client, ws, "margin")
    problem(await client.get(f"{QT}/{q['id']}/cost-sheet", headers=no_margin), 403, "costs_hidden")
    assert (await client.get(f"{QT}/{q['id']}/cost-sheet", headers=ws.headers())).status_code == 200
    shipment = await ok(
        await client.post(f"{API}/shipments", json=shipment_body(m.customer), headers=ws.headers()),
        201,
    )
    url = f"{API}/shipments/{shipment['id']}/customs-job"
    charge = {"description": "Broker fee", "currency": "INR", "amount": "2500.0000"}
    saved = await client.put(
        url, json={"charges": [charge]}, headers={**ws.headers(), "If-Match": 'W/"0"'}
    )
    assert saved.status_code == 200, saved.text
    no_cost = await _member(client, ws, "cost")
    job = await ok(await client.get(url, headers=no_cost))
    assert job["charges"] == []
    assert job["charge_totals"] == []
    assert job["costs_visible"] is False
    full = await ok(await client.get(url, headers=ws.headers()))
    assert full["charges"][0]["amount"] == "2500.0000"
    # Saving the job without charges they can't see keeps them.
    etag = saved.headers["ETag"]
    kept = await client.put(
        url, json={"notes": "docs sent", "charges": []}, headers={**no_cost, "If-Match": etag}
    )
    assert kept.status_code == 200, kept.text
    assert len((await ok(await client.get(url, headers=ws.headers())))["charges"]) == 1
    problem(
        await client.put(
            url, json={"charges": [charge]}, headers={**no_cost, "If-Match": kept.headers["ETag"]}
        ),
        403,
        "costs_hidden",
    )


async def test_supplier_cost_documents_vanish_for_roles_that_hide_costs_or_suppliers(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    so = await confirmed_order(client, ws, m)
    split = await ok(
        await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers()), 201
    )
    generated = await ok(
        await client.post(
            GENERATE,
            json={"type": "SUPPLIER_PO", "purchase_order_id": split["purchase_orders"][0]["id"]},
            headers=ws.headers(),
        ),
        201,
    )
    doc = generated["document_id"]
    for hidden in ("cost", "supplier"):
        who = await _member(client, ws, hidden)
        listed = await ok(await client.get(f"{API}/documents", headers=who))
        assert doc not in {d["id"] for d in listed["items"]}
        problem(await client.get(f"{API}/documents/{doc}", headers=who), 403, "costs_hidden")
    margin_only = await _member(client, ws, "margin")
    assert (await client.get(f"{API}/documents/{doc}", headers=margin_only)).status_code == 200


async def test_history_and_export_columns_follow_the_policy(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await thin_quotation(client, ws, m)
    r = await client.patch(
        f"{QT}/{q['id']}",
        json={
            "lines": [line(m.acetone, "1000", "1.0000", unit_cost="0.9000", supplier_id=m.supplier)]
        },
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    params = {"subject_type": "quotation", "subject_id": q["id"]}
    owner_history = await ok(await client.get(f"{API}/audit", params=params, headers=ws.headers()))
    owner_changes = {k: v for e in owner_history["items"] for k, v in e["changes"].items()}
    assert "from" in owner_changes["cost_total"]
    who = await _member(client, ws, "cost", "margin")
    history = await ok(await client.get(f"{API}/audit", params=params, headers=who))
    changes = {k: v for e in history["items"] for k, v in e["changes"].items()}
    assert changes["cost_total"] == {"changed": True}
    assert changes["margin_pct"] == {"changed": True}
    diffs = [d for e in history["items"] for d in e["diffs"] if d["field"] == "cost_total"]
    assert diffs
    assert all(d["masked"] and d["old"] is None and d["new"] is None for d in diffs)
    resources = await ok(await client.get(f"{API}/exports/resources", headers=who))
    quotations = next(r for r in resources if r["resource"] == "quotations")
    keys = {c["key"] for c in quotations["columns"]}
    assert not keys & {"cost_total", "margin_amount", "margin_pct"}
    owner_keys = {
        c["key"]
        for r in await ok(await client.get(f"{API}/exports/resources", headers=ws.headers()))
        if r["resource"] == "quotations"
        for c in r["columns"]
    }
    assert {"cost_total", "margin_pct"} <= owner_keys
    r = await client.post(
        f"{API}/exports",
        json={"resource": "quotations", "columns": ["ref", "cost_total"]},
        headers=who,
    )
    problem(r, 403, "costs_hidden")
    r = await client.post(
        f"{API}/exports",
        json={"resource": "quotations", "columns": ["ref", "cost_total"]},
        headers=ws.headers(),
    )
    assert r.status_code == 202, r.text


async def test_writes_never_enter_or_erase_hidden_costs(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    who = await _member(client, ws, "cost", "margin", "supplier")
    body = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Nhava Sheva",
    }
    problem(
        await client.post(
            QT,
            json={**body, "lines": [line(m.acetone, "10", "1.0000", unit_cost="0.5000")]},
            headers=who,
        ),
        403,
        "costs_hidden",
    )
    created = await ok(
        await client.post(
            QT, json={**body, "lines": [line(m.acetone, "10", "1.0000")]}, headers=who
        ),
        201,
    )
    assert created["cost_total"] is None
    costed = await thin_quotation(client, ws, m)
    r = await client.patch(
        f"{QT}/{costed['id']}",
        json={"lines": [line(m.acetone, "1000", "1.1000")]},
        headers={**who, "If-Match": 'W/"1"'},
    )
    problem(r, 409, "hidden_fields_would_be_lost")
    # Header-only edits still work and keep the costs.
    r = await client.patch(
        f"{QT}/{costed['id']}",
        json={"notes": "Call before shipping"},
        headers={**who, "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    owner_view = await ok(await client.get(f"{QT}/{costed['id']}", headers=ws.headers()))
    assert owner_view["lines"][0]["unit_cost"] == "0.9800"


async def test_fixed_roles_are_unchanged(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await thin_quotation(client, ws, m)
    sales = await ws.add_member(Role.SALES)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await ok(await client.get(f"{QT}/{q['id']}", headers=sales)))["cost_total"] is not None
    hidden = await ok(await client.get(f"{QT}/{q['id']}", headers=viewer))
    assert hidden["cost_total"] is None
    assert hidden["costs_visible"] is False
    assert set(hidden["hidden_fields"]) == {"cost", "margin", "supplier"}


async def test_margins_they_cant_see_are_neither_quoted_nor_signed_off(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await set_limits(client, ws, floor="10")
    q = await thin_quotation(client, ws, m)
    who = await member_with_role(
        client,
        ws,
        await create_role(
            client,
            ws,
            {
                "name": "Approver without margins",
                "permissions": [*SALES, "approvals:decide"],
                "hidden_fields": [{"field_class": "margin"}],
            },
        ),
    )
    # The below-floor refusal doesn't quote the margin to someone who can't see it.
    refused = problem(
        await client.post(f"{QT}/{q['id']}/transitions", json={"to": "sent"}, headers=who),
        409,
        "below_margin_floor",
    )
    assert "margin_pct" not in refused["details"]
    assert "%" not in refused["detail"]
    detail = await ok(await client.get(f"{QT}/{q['id']}", headers=who))
    assert detail["margin_approval"]["floor_pct"] is None
    assert detail["margin_approval"]["required"] is True
    problem(
        await client.post(
            f"{QT}/{q['id']}/margin-approval", json={"decision": "approved"}, headers=who
        ),
        403,
        "costs_hidden",
    )
