# ruff: noqa: F811
"""Draft with AI for the order kinds (#96, ADR 0456): `sales_order` from a buyer's PO and the
quotation it accepts, `purchase_order` from a supplier's offer and our sales order. Real database,
fake model: ids, terms and prices come from records, AI off, tenant isolation and permissions."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx

from app.core.constants import Role
from app.schemas.orders import PurchaseOrderCreate, SalesOrderCreate
from tests.integration.conftest import Workspace
from tests.integration.orders_support import PO, SO, Master, line, master, sent_quotation
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.sales.support import confirmed_order, ok, problem
from tests.integration.test_ai_drafts_api import (  # noqa: F401 - fixtures
    API,
    TASK,
    URL,
    FakeLLMProvider,
    FakeStorage,
    app,
    by_path,
    deployment,
    document,
    draft,
    drafts_of,
    fake_llm,
    fld,
    m,
    missing_of,
    output,
    storage,
    validates,
)

TEXT_PO = (
    "PO 4500-7781 dated 3 Dec 2026. Please ship 18000 KGM Acetone 99.5% (synthetic) in 250 kg "
    "drums latest 20 Jan 2027. Price USD 1.10/kg as per your offer. Payment 30 days net."
)
TEXT_OFFER = (
    "Offer dated 5 Dec 2026: 18000 KGM Acetone 99.5% (synthetic), price USD 0.50/kg, "
    "cargo ready 15 Jan 2027, CIF Hamburg."
)


def so_output() -> dict[str, Any]:
    return output(
        fld("customer_po_number", "4500-7781", "PO 4500-7781", "text"),
        fld("customer_po_date", "3 Dec 2026", "dated 3 Dec 2026", "text"),
        fld("latest_ship_date", "20 Jan 2027", "latest 20 Jan 2027", "text"),
        fld("currency", "USD", "Price USD 1.10/kg", "text"),
        fld("lines.0.product", "Acetone 99.5% (synthetic)", "Acetone 99.5% (synthetic)", "text"),
        fld("lines.0.quantity", "18000", "18000 KGM", "text"),
        fld("lines.0.unit", "KGM", "18000 KGM", "text"),
        fld("lines.0.packing", "250 kg drums", "250 kg drums", "text"),
    )


def po_output() -> dict[str, Any]:
    return output(
        fld("order_date", "5 Dec 2026", "dated 5 Dec 2026", "text"),
        fld("cargo_ready_date", "15 Jan 2027", "cargo ready 15 Jan 2027", "text"),
        fld("lines.0.product", "Acetone 99.5% (synthetic)", "Acetone 99.5% (synthetic)", "text"),
        fld("lines.0.quantity", "18000", "18000 KGM", "text"),
        fld("lines.0.unit", "KGM", "18000 KGM", "text"),
    )


# ---------------------------------------------------------------- AC5


async def test_ac5_kinds_listed(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(f"{URL}/kinds", headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    by_kind = {k["kind"]: [f["path"] for f in k["fields"]] for k in body}
    assert by_kind["sales_order"] == [
        "customer_id",
        "customer_po_number",
        "customer_po_date",
        "latest_ship_date",
        "currency",
        "incoterm",
        "incoterm_place",
        "payment_terms",
        "lines.*.product_id",
        "lines.*.description",
        "lines.*.quantity",
        "lines.*.unit",
        "lines.*.packing",
        "lines.*.unit_price",
    ]
    assert by_kind["purchase_order"] == [
        "supplier_id",
        "sales_order_id",
        "order_date",
        "cargo_ready_date",
        "currency",
        "incoterm",
        "incoterm_place",
        "payment_terms",
        "lines.*.product_id",
        "lines.*.description",
        "lines.*.quantity",
        "lines.*.unit",
        "lines.*.packing",
        "lines.*.unit_price",
    ]


# ---------------------------------------------------------------- AC1, AC2


async def test_ac1_sales_order_from_po_and_quotation(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider, m: Master
) -> None:
    q = await sent_quotation(
        client, ws, m.customer, [line(m.acetone, "18000", "1.0800")], currency="EUR"
    )
    fake_llm.push(TASK, so_output())
    current: dict[str, Any] = {"lines": []}
    r = await draft(
        client,
        ws,
        {
            "kind": "sales_order",
            "subject": {"type": "quotation", "id": q["id"]},
            "source": {"text": TEXT_PO},
            "current": current,
        },
    )
    body = await ok(r)
    f = by_path(body)
    assert f["customer_po_number"]["value"] == "4500-7781"
    assert f["customer_po_number"]["evidence"][0]["kind"] == "text"
    assert f["latest_ship_date"]["value"] == "2027-01-20"
    assert f["customer_id"]["value"] == m.customer
    assert f["customer_id"]["evidence"][0]["record_type"] == "quotation"
    assert f["currency"]["value"] == "EUR"  # the quotation's, not the PO's USD
    assert f["lines.0.product_id"]["value"] == m.acetone
    assert Decimal(f["lines.0.unit_price"]["value"]) == Decimal("1.08")
    assert f["lines.0.unit_price"]["evidence"][0]["record_id"] == q["id"]
    assert Decimal(f["lines.0.quantity"]["value"]) == Decimal(18000)
    validates(SalesOrderCreate, current, body)
    assert len(await drafts_of(ws)) == 1


async def test_ac2_purchase_order_prices_from_costs(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider, m: Master
) -> None:
    so = await confirmed_order(client, ws, m, qty="18000")  # unit_cost 0.98 USD, m.supplier
    base: dict[str, Any] = {
        "kind": "purchase_order",
        "subject": {"type": "sales_order", "id": so["id"]},
        "source": {"text": TEXT_OFFER},
    }
    current = {"supplier_id": m.supplier, "currency": "USD", "lines": []}
    fake_llm.push(TASK, po_output())
    body = await ok(await draft(client, ws, {**base, "current": current}))
    f = by_path(body)
    assert f["sales_order_id"]["value"] == so["id"]
    assert f["order_date"]["value"] == "2026-12-05"
    assert f["lines.0.product_id"]["value"] == m.acetone
    assert Decimal(f["lines.0.unit_price"]["value"]) == Decimal("0.98")  # not the offer's 0.50
    assert f["lines.0.unit_price"]["evidence"][0]["record_type"] == "sales_order"
    assert "supplier_id" not in f
    validates(PurchaseOrderCreate, current, body)

    # Another supplier: the line's cost is for ours.
    fake_llm.push(TASK, po_output())
    other = {**current, "supplier_id": m.supplier2}
    body = await ok(await draft(client, ws, {**base, "current": other}))
    assert "lines.0.unit_price" not in by_path(body)
    assert missing_of(body)["lines.0.unit_price"] == "no_cost_price"

    # No supplier picked and no party subject.
    fake_llm.push(TASK, po_output())
    body = await ok(await draft(client, ws, {**base, "current": {"currency": "USD"}}))
    assert missing_of(body)["supplier_id"] == "supplier_required"

    # A member who may not see costs gets no cost price (ADR 0145).
    who = await member_with_role(client, ws, await create_role(client, ws))
    fake_llm.push(TASK, po_output())
    r = await client.post(URL, json={**base, "current": current}, headers=who)
    body = await ok(r)
    assert "lines.0.unit_price" not in by_path(body)
    assert missing_of(body)["lines.0.unit_price"] == "no_cost_price"
    assert "0.98" not in r.text


# ---------------------------------------------------------------- AC6


async def test_ac6_ai_off(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider, m: Master
) -> None:
    feature = f"{API}/ai/features/form_drafts"
    await ok(await client.put(feature, json={"enabled": False}, headers=ws.headers()))
    for kind in ("sales_order", "purchase_order"):
        r = await draft(client, ws, {"kind": kind, "source": {"text": TEXT_PO}})
        problem(r, 409, "ai_feature_disabled")
    assert fake_llm.calls == []
    assert await drafts_of(ws) == []
    # The manual twins still work.
    so = await client.post(
        SO,
        json={
            "customer_id": m.customer,
            "currency": "USD",
            "incoterm": "FOB",
            "lines": [line(m.acetone)],
        },
        headers=ws.headers(),
    )
    assert so.status_code == 201, so.text
    po = await client.post(
        PO,
        json={"supplier_id": m.supplier, "currency": "USD", "lines": [line(m.acetone)]},
        headers=ws.headers(),
    )
    assert po.status_code == 201, po.text


# ---------------------------------------------------------------- AC7


async def test_ac7_other_tenant_404(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    storage: FakeStorage,
    fake_llm: FakeLLMProvider,
) -> None:
    theirs = await master(client, other_ws)
    their_q = await sent_quotation(client, other_ws, theirs.customer, [line(theirs.acetone)])
    their_so = await confirmed_order(client, other_ws, theirs)
    their_doc = await document(client, other_ws, storage, ["PO 4500-7781"])
    for body in (
        {
            "kind": "sales_order",
            "subject": {"type": "quotation", "id": their_q["id"]},
            "source": {"text": TEXT_PO},
        },
        {
            "kind": "purchase_order",
            "subject": {"type": "sales_order", "id": their_so["id"]},
            "source": {"text": TEXT_OFFER},
        },
        {"kind": "sales_order", "source": {"document_id": their_doc}},
        {"kind": "purchase_order", "source": {"document_id": their_doc}},
        {
            "kind": "sales_order",
            "source": {"text": TEXT_PO},
            "current": {"customer_id": theirs.customer},
        },
        {
            "kind": "purchase_order",
            "source": {"text": TEXT_OFFER},
            "current": {"supplier_id": theirs.supplier},
        },
    ):
        assert (await draft(client, ws, body)).status_code == 404, body
    assert fake_llm.calls == []
    assert await drafts_of(ws) == []


async def test_subjects_of_the_wrong_kind_are_refused(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    r = await draft(
        client,
        ws,
        {
            "kind": "purchase_order",
            "subject": {"type": "quotation", "id": q["id"]},
            "source": {"text": TEXT_OFFER},
        },
    )
    problem(r, 422, "draft_subject_unsupported")
    assert fake_llm.calls == []


# ---------------------------------------------------------------- AC8


async def test_ac8_no_trade_write_403(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    for kind in ("sales_order", "purchase_order"):
        r = await client.post(URL, json={"kind": kind, "source": {"text": TEXT_PO}}, headers=viewer)
        assert r.status_code == 403, r.text
    assert fake_llm.calls == []
