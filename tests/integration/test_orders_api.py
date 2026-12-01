"""Orders end to end through the API: requirements -> quotations -> sales orders / PIs -> purchase
orders. Arithmetic, numbering, status machines, last-price lookup, boards with sums, If-Match,
idempotency, permissions and cost visibility, tenant isolation, audit and events."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    PO,
    QT,
    REQ,
    SO,
    Master,
    create_quotation,
    if_match,
    line,
    master,
    requirement,
    sent_quotation,
    transition,
)

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


def cif_lines(m: Master) -> list[dict[str, Any]]:
    return [
        line(m.acetone, "16000", "1.2500", unit_cost="0.9800", supplier_id=m.supplier),
        line(
            m.toluene,
            "2000",
            "0.8875",
            discount_pct="2",
            unit_cost="0.7000",
            supplier_id=m.supplier2,
            description="Toluene, 180 kg drums",
        ),
        line(m.cumin, "500", "3.3333", unit_cost="2.5000", description="Cumin seeds, 25 kg bags"),
    ]


def cif_charges() -> dict[str, Any]:
    return {
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
        "freight_amount": "1850",
        "insurance_rate_pct": "0.15",
    }


# ---------------------------------------------------------------- requirements


async def test_requirement_create_and_get(
    client: httpx.AsyncClient, ws: Workspace, m: Master, frozen: None
) -> None:
    body = await requirement(
        client,
        ws,
        m.customer,
        source_message_id=str(uuid.uuid4()),
        delivery_from="2027-01-10",
        delivery_to="2027-01-31",
        analysis={
            "quantity": {
                "status": "stated",
                "confidence": "0.97",
                "evidence": [{"source": "message", "quote": "16 MT acetone"}],
            },
            "payment_terms": {"status": "not_stated"},
        },
        lines=[
            {
                "description": "Acetone 99.5% min",
                "product_id": m.acetone,
                "grade": "Technical",
                "quantity": "16000",
                "unit": "kgm",
                "packing": "160 kg drums",
                "target_price": "1.20",
                "analysis": {"grade": {"status": "inferred", "confidence": "0.6"}},
            },
            {"description": "Something else, quantity not stated"},
        ],
    )
    assert body["ref"] == "RFQ-0001"
    assert body["status"] == "new"
    assert body["customer_name"].startswith("Rhein Chemie")
    assert body["received_at"].startswith("2026-12-01T09:30")
    assert body["analysis"]["quantity"]["confidence"] == "0.9700"
    assert body["analysis"]["payment_terms"] == {
        "status": "not_stated",
        "confidence": None,
        "evidence": [],
    }
    assert [ln["line_no"] for ln in body["lines"]] == [1, 2]
    assert body["lines"][0]["unit"] == "KGM"
    assert body["lines"][0]["quantity"] == "16000.0000"
    assert body["lines"][1]["quantity"] is None
    assert body["documents_requested"] == ["Certificate of analysis", "Certificate of origin"]
    r = await client.get(f"{REQ}/{body['id']}", headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"1"'
    assert r.json()["lines"][0]["analysis"]["grade"]["status"] == "inferred"


async def test_requirement_without_customer_is_allowed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = await requirement(client, ws, None)
    assert body["customer_id"] is None
    assert body["customer_name"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"lines": [{"description": "x", "quantity": "10"}]},
        {"lines": [{"description": "x", "quantity": 10.5, "unit": "KGM"}]},
        {"lines": [{"description": "x", "quantity": "0", "unit": "KGM"}]},
        {"delivery_from": "2027-02-01", "delivery_to": "2027-01-01"},
        {"destination_port": "Hamburg"},
        {"currency": "XAU"},
        {"incoterm": "CNF"},
        {"source_channel": "fax"},
        {"analysis": {"quantity": {"status": "maybe"}}},
        {"analysis": {"colour": {"status": "stated"}}},
        {"analysis": {"quantity": {"status": "stated", "confidence": "1.5"}}},
        {"unexpected": True},
    ],
)
async def test_requirement_validation(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any]
) -> None:
    body = {"source_channel": "email", "lines": [], **overrides}
    r = await client.post(REQ, json=body, headers=ws.headers())
    assert r.status_code == 422, r.text


async def test_requirement_counterparties_are_checked(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    r = await client.post(REQ, json={"customer_id": m.supplier}, headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"] == {"code": "not_a_customer"}
    other = await master(client, other_ws)
    r = await client.post(REQ, json={"customer_id": other.customer}, headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"] == {"code": "customer_not_found"}
    r = await client.post(
        REQ,
        json={"lines": [{"description": "x", "product_id": other.acetone}]},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"] == {"code": "product_not_found"}


async def test_requirement_update_needs_if_match_and_replaces_lines(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    req = await requirement(client, ws, m.customer)
    url = f"{REQ}/{req['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    r = await client.patch(
        url,
        json={
            "notes": "Buyer asked for retest period",
            "lines": [
                {"description": "Toluene", "quantity": "5", "unit": "TNE"},
                {"description": "Acetone", "quantity": "10", "unit": "TNE"},
            ],
        },
        headers=if_match(ws, 1),
    )
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"2"'
    assert [ln["description"] for ln in r.json()["lines"]] == ["Toluene", "Acetone"]
    r = await client.patch(url, json={"notes": "again"}, headers=if_match(ws, 1))
    assert r.status_code == 412
    assert r.json()["details"] == {"current_version": 2}
    r = await client.patch(url, json={"delivery_from": "2027-03-01"}, headers=if_match(ws, 2))
    assert r.status_code == 200
    r = await client.patch(url, json={"delivery_to": "2027-02-01"}, headers=if_match(ws, 3))
    assert r.status_code == 409


async def test_requirement_transitions(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    req = await requirement(client, ws, m.customer)
    url = f"{REQ}/{req['id']}"
    r = await transition(client, ws, url, "analysing")
    assert r.status_code == 200
    assert r.json()["status"] == "analysing"
    assert (await transition(client, ws, url, "won")).status_code == 409
    r = await transition(client, ws, url, "lost")
    assert r.status_code == 409
    assert "reason" in r.json()["detail"].lower()
    r = await transition(client, ws, url, "lost", reason="Went with a local supplier")
    assert r.json()["status"] == "lost"
    r = await client.post(f"{url}/transitions", json={"to": "new"}, headers=if_match(ws, 1))
    assert r.status_code == 412
    r = await transition(client, ws, url, "new")
    assert r.json()["status"] == "new"
    await transition(client, ws, url, "cancelled", reason="Duplicate")
    r = await client.patch(url, json={"notes": "x"}, headers=if_match(ws, 5))
    assert r.status_code == 409


# ---------------------------------------------------------------- quotation drafts and prices


async def test_quotation_draft_copies_requirement(
    client: httpx.AsyncClient, ws: Workspace, m: Master, frozen: None
) -> None:
    req = await requirement(
        client,
        ws,
        m.customer,
        lines=[
            {
                "description": "Acetone",
                "product_id": m.acetone,
                "grade": "99.5% min",
                "quantity": "16000",
                "unit": "KGM",
                "packing": "drums",
            },
            {"description": "Unmatched solvent", "quantity": "2", "unit": "TNE"},
        ],
    )
    r = await client.post(f"{REQ}/{req['id']}/quotation-draft", headers=ws.headers())
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["ref"] == "QT-26-001"
    assert q["revision"] == 1
    assert q["status"] == "draft"
    assert q["requirement_id"] == req["id"]
    # No currency on the requirement: the customer's default currency.
    assert q["currency"] == "EUR"
    assert q["incoterm"] == "CIF"
    assert q["incoterm_place"] == "Hamburg"
    assert q["payment_terms"] == "30% advance, 70% against BL copy"
    assert q["valid_until"] == (NOW.date() + timedelta(days=30)).isoformat()
    assert q["pricing_status"] == "incomplete"
    assert q["pricing_missing"] == ["price:1", "price:2", "freight", "insurance"]
    assert q["total_amount"] is None
    first = q["lines"][0]
    assert first["description"] == "Acetone, 99.5% min"
    assert first["price_source"] == "none"
    assert first["quantity"] == "16000.0000"
    assert first["packing"] == "drums"
    assert first["requirement_line_id"] == req["lines"][0]["id"]
    detail = (await client.get(f"{REQ}/{req['id']}", headers=ws.headers())).json()
    assert [x["id"] for x in detail["quotations"]] == [q["id"]]


async def test_quotation_draft_guards(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    no_customer = await requirement(client, ws, None)
    r = await client.post(f"{REQ}/{no_customer['id']}/quotation-draft", headers=ws.headers())
    assert r.status_code == 409
    no_lines = await requirement(client, ws, m.customer, lines=[])
    r = await client.post(f"{REQ}/{no_lines['id']}/quotation-draft", headers=ws.headers())
    assert r.status_code == 409
    no_qty = await requirement(
        client,
        ws,
        m.customer,
        lines=[{"description": "a", "quantity": "1", "unit": "KGM"}, {"description": "b"}],
    )
    r = await client.post(f"{REQ}/{no_qty['id']}/quotation-draft", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"] == {"lines": [2]}
    assert (
        await client.post(f"{REQ}/{uuid.uuid4()}/quotation-draft", headers=ws.headers())
    ).status_code == 404


async def test_last_price_and_supplier_cost_lookup(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    # Prices this customer saw: an older FOB quotation and a newer CIF order.
    await sent_quotation(client, ws, m.customer, [line(m.acetone, price="1.1000")], incoterm="FOB")
    so = await client.post(
        SO,
        json={
            "customer_id": m.customer,
            "currency": "USD",
            "incoterm": "CIF",
            "freight_amount": "100",
            "insurance_amount": "5",
            "lines": [line(m.acetone, price="1.3100"), line(m.toluene, price="0.9000")],
        },
        headers=ws.headers(),
    )
    assert so.status_code == 201, so.text
    # Ignored: a draft, another customer, another currency.
    await create_quotation(client, ws, m.customer, [line(m.acetone, price="9.9999")])
    await sent_quotation(client, ws, m.customer2, [line(m.acetone, price="8.8888")])
    await sent_quotation(client, ws, m.customer, [line(m.acetone, price="7.7777")], currency="EUR")
    # Supplier cost: from an issued purchase order (drafts don't count).
    po = await client.post(
        PO,
        json={
            "supplier_id": m.supplier,
            "currency": "USD",
            "lines": [line(m.acetone, price="0.9500")],
        },
        headers=ws.headers(),
    )
    await transition(client, ws, f"{PO}/{po.json()['id']}", "issued")
    await client.post(
        PO,
        json={
            "supplier_id": m.supplier2,
            "currency": "USD",
            "lines": [line(m.acetone, price="0.1000")],
        },
        headers=ws.headers(),
    )

    lines = [
        {"description": "Acetone", "product_id": m.acetone, "quantity": "100", "unit": "KGM"},
        {"description": "Toluene", "product_id": m.toluene, "quantity": "100", "unit": "KGM"},
        {"description": "Cumin", "product_id": m.cumin, "quantity": "100", "unit": "KGM"},
    ]
    cif = await requirement(client, ws, m.customer, currency="USD", lines=lines)
    q = (await client.post(f"{REQ}/{cif['id']}/quotation-draft", headers=ws.headers())).json()
    acetone, toluene, cumin = q["lines"]
    assert acetone["unit_price"] == "1.3100"
    assert acetone["price_source"] == "last_sales_order"
    assert acetone["price_source_ref"].startswith(so.json()["ref"])
    assert " · CIF · " in acetone["price_source_ref"]
    assert acetone["unit_cost"] == "0.9500"
    assert acetone["cost_source"] == "purchase_order"
    assert acetone["supplier_id"] == m.supplier
    assert toluene["unit_price"] == "0.9000"
    assert toluene["unit_cost"] is None
    assert cumin["unit_price"] is None
    assert cumin["price_source"] == "none"

    # Same Incoterm wins over a more recent price on other terms.
    fob = await requirement(client, ws, m.customer, currency="USD", incoterm="FOB", lines=lines[:1])
    q = (await client.post(f"{REQ}/{fob['id']}/quotation-draft", headers=ws.headers())).json()
    assert q["lines"][0]["unit_price"] == "1.1000"
    assert q["lines"][0]["price_source"] == "last_quotation"
    assert " r1 · FOB · " in q["lines"][0]["price_source_ref"]
    assert q["pricing_status"] == "complete"
    assert q["total_amount"] == "110.0000"
    # Options override the requirement.
    r = await client.post(
        f"{REQ}/{fob['id']}/quotation-draft", json={"currency": "EUR"}, headers=ws.headers()
    )
    assert r.json()["lines"][0]["unit_price"] == "7.7777"


# ---------------------------------------------------------------- arithmetic and the full flow


async def test_full_flow_quote_accept_pi_and_purchase_orders(
    client: httpx.AsyncClient, ws: Workspace, m: Master, frozen: None
) -> None:
    req = await requirement(client, ws, m.customer, currency="USD")
    q = await create_quotation(
        client, ws, m.customer, cif_lines(m), requirement_id=req["id"], **cif_charges()
    )
    assert q["pricing_status"] == "complete"
    assert [ln["line_total"] for ln in q["lines"]] == ["20000.0000", "1739.5000", "1666.6500"]
    assert q["lines"][1]["line_discount"] == "35.5000"
    assert q["subtotal_amount"] == "23406.1500"
    assert q["goods_amount"] == "23406.1500"
    assert q["insurance_total"] == "41.7400"
    assert q["total_amount"] == "25297.8900"
    assert q["cost_total"] == "18330.0000"
    assert q["margin_amount"] == "5076.1500"
    assert q["margin_pct"] == "21.6900"
    assert q["minor_units"] == 2
    assert q["costs_visible"] is True

    r = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "sent"
    assert r.json()["sent_at"].startswith("2026-12-01")
    assert (await client.get(f"{REQ}/{req['id']}", headers=ws.headers())).json()[
        "status"
    ] == "quoted"
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        timer = (
            await s.execute(
                text("SELECT kind, due_at, status FROM timers WHERE subject_id = :id"),
                {"id": q["id"]},
            )
        ).one()
    assert timer[0] == "quotation.expire"
    assert timer[1] == datetime(2026, 12, 31, 0, 0, tzinfo=UTC) + timedelta(days=1)
    assert timer[2] == "pending"

    r = await client.post(
        f"{QT}/{q['id']}/accept",
        json={"customer_po_number": "PO-SYN-778", "advance_pct": "30", "payment_method": "advance"},
        headers=if_match(ws, 2),
    )
    assert r.status_code == 201, r.text
    result = r.json()
    assert result["quotation"]["status"] == "accepted"
    so = result["sales_order"]
    assert so["ref"] == "SO/26-27/0001"
    assert so["pi_number"] == "PI/26-27/001"
    assert so["pi_date"] == "2026-12-01"
    assert so["status"] == "pi_issued"
    assert so["quotation_id"] == q["id"]
    assert so["requirement_id"] == req["id"]
    assert so["total_amount"] == "25297.8900"
    assert so["advance_amount"] == "7589.3700"
    assert so["balance_amount"] == "17708.5200"
    assert so["customer_po_number"] == "PO-SYN-778"
    assert [ln["line_total"] for ln in so["lines"]] == ["20000.0000", "1739.5000", "1666.6500"]
    assert all(ln["quotation_line_id"] for ln in so["lines"])
    assert (await client.get(f"{REQ}/{req['id']}", headers=ws.headers())).json()["status"] == "won"
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        status = (
            await s.execute(
                text("SELECT status FROM timers WHERE subject_id = :id"), {"id": q["id"]}
            )
        ).scalar_one()
    assert status == "cancelled"
    detail = (await client.get(f"{QT}/{q['id']}", headers=ws.headers())).json()
    assert detail["sales_order_id"] == so["id"]

    # Suppliers are ordered only once the buyer has confirmed.
    po_url = f"{SO}/{so['id']}/purchase-orders"
    assert (await client.post(po_url, headers=ws.headers())).status_code == 409
    r = await transition(client, ws, f"{SO}/{so['id']}", "confirmed")
    assert r.json()["confirmed_at"].startswith("2026-12-01")
    r = await client.post(po_url, json={"cargo_ready_date": "2027-01-05"}, headers=ws.headers())
    assert r.status_code == 201, r.text
    split = r.json()
    assert len(split["purchase_orders"]) == 2
    by_supplier = {p["supplier_id"]: p for p in split["purchase_orders"]}
    acetone_po = by_supplier[m.supplier]
    assert acetone_po["ref"].startswith("PO/26-27/")
    assert acetone_po["sales_order_id"] == so["id"]
    assert acetone_po["currency"] == "USD"
    assert acetone_po["status"] == "draft"
    assert acetone_po["cargo_ready_date"] == "2027-01-05"
    assert acetone_po["total_amount"] == "15680.0000"
    assert acetone_po["lines"][0]["unit_price"] == "0.9800"
    assert acetone_po["lines"][0]["sales_order_line_id"] == so["lines"][0]["id"]
    assert by_supplier[m.supplier2]["total_amount"] == "1400.0000"
    assert split["skipped"] == [
        {"line_id": so["lines"][2]["id"], "line_no": 3, "reason": "no_supplier"}
    ]
    # Running it again orders nothing twice.
    r = await client.post(po_url, headers=ws.headers())
    assert r.status_code == 409
    so_detail = (await client.get(f"{SO}/{so['id']}", headers=ws.headers())).json()
    assert {p["id"] for p in so_detail["purchase_orders"]} == {
        p["id"] for p in split["purchase_orders"]
    }
    listed = (
        await client.get(PO, params={"sales_order_id": so["id"]}, headers=ws.headers())
    ).json()
    assert len(listed["items"]) == 2


async def test_purchase_orders_for_selected_suppliers_only(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, cif_lines(m)[:2], **cif_charges())
    so = (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).json()["sales_order"]
    await transition(client, ws, f"{SO}/{so['id']}", "confirmed")
    url = f"{SO}/{so['id']}/purchase-orders"
    r = await client.post(url, json={"supplier_ids": [m.supplier2]}, headers=ws.headers())
    assert [p["supplier_id"] for p in r.json()["purchase_orders"]] == [m.supplier2]
    assert r.json()["skipped"][0]["reason"] == "not_selected"
    r = await client.post(url, headers=ws.headers())
    assert [p["supplier_id"] for p in r.json()["purchase_orders"]] == [m.supplier]
    assert r.json()["skipped"][0]["reason"] == "already_ordered"


async def test_purchase_orders_need_costs(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(
        client, ws, m.customer, [line(m.acetone, supplier_id=m.supplier)], incoterm="FOB"
    )
    so = (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).json()["sales_order"]
    await transition(client, ws, f"{SO}/{so['id']}", "confirmed")
    r = await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"] == {"lines": [1]}


@pytest.mark.parametrize(
    ("currency", "total", "minor"),
    [("JPY", "9.0000", 0), ("KWD", "8.6420", 3), ("USD", "8.6400", 2)],
)
async def test_minor_units_per_currency(
    client: httpx.AsyncClient, ws: Workspace, m: Master, currency: str, total: str, minor: int
) -> None:
    # 7 x 1.2345 = 8.6415, rounded half up once, to the currency's minor unit.
    body = {
        "customer_id": m.customer,
        "currency": currency,
        "incoterm": "EXW",
        "lines": [line(m.acetone, "7", "1.2345")],
    }
    r = await client.post(QT, json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    assert r.json()["minor_units"] == minor
    assert r.json()["total_amount"] == total
    assert r.json()["lines"][0]["unit_price"] == "1.2345"


async def test_jpy_amounts_must_be_whole(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    r = await client.post(
        QT,
        json={
            "customer_id": m.customer,
            "currency": "JPY",
            "incoterm": "CFR",
            "freight_amount": "1500.5",
            "lines": [line(m.acetone)],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"] == {"code": "too_precise"}


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"incoterm": "FOB", "freight_amount": "100"}, "freight_not_allowed"),
        ({"incoterm": "EXW", "insurance_rate_pct": "0.2"}, "insurance_not_allowed"),
        (
            {"incoterm": "CFR", "freight_amount": "100", "insurance_amount": "1"},
            "insurance_not_allowed",
        ),
        ({"incoterm": "CFR", "freight_amount": "0"}, "freight_required"),
        ({"discount_pct": "5", "discount_amount": "1"}, "discount_both"),
        ({"discount_amount": "999999"}, "discount_exceeds_subtotal"),
        (
            {
                "incoterm": "CIF",
                "freight_amount": "1",
                "insurance_amount": "1",
                "insurance_rate_pct": "1",
            },
            "insurance_both",
        ),
        ({"lines": [line(None, currency="EUR")]}, "currency_mismatch"),
    ],
)
async def test_pricing_rules_are_422(
    client: httpx.AsyncClient, ws: Workspace, m: Master, overrides: dict[str, Any], code: str
) -> None:
    body = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "lines": [line(m.acetone)],
    }
    body.update(overrides)
    r = await client.post(QT, json=body, headers=ws.headers())
    assert r.status_code == 422, r.text
    assert r.json()["details"] == {"code": code}


@pytest.mark.parametrize(
    "overrides",
    [
        {"currency": "usdx"},
        {"incoterm": None},
        {"lines": []},
        {"lines": [line(None, price=1.25)]},
        {"lines": [line(None, qty="-1")]},
        {"lines": [line(None, discount_pct="120")]},
        {"insurance_cover_pct": "90"},
        {"insurance_rate_pct": "0"},
        {"valid_until": "soon"},
    ],
)
async def test_quotation_schema_validation(
    client: httpx.AsyncClient, ws: Workspace, m: Master, overrides: dict[str, Any]
) -> None:
    body = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "lines": [line(m.acetone)],
    }
    body.update(overrides)
    assert (await client.post(QT, json=body, headers=ws.headers())).status_code == 422


# ---------------------------------------------------------------- quotation status machine


async def test_send_needs_complete_pricing_and_validity(
    client: httpx.AsyncClient, ws: Workspace, m: Master, frozen: None
) -> None:
    q = await create_quotation(
        client, ws, m.customer, [line(m.acetone, price=None)], incoterm="CIF"
    )
    r = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    assert r.status_code == 409
    assert r.json()["details"]["missing"] == ["price:1", "freight", "insurance"]
    assert "the price on line 1" in r.json()["detail"]
    r = await client.patch(
        f"{QT}/{q['id']}",
        json={
            "freight_amount": "200",
            "insurance_amount": "12.5",
            "valid_until": "2026-11-30",
            "lines": [line(m.acetone, price="1.5")],
        },
        headers=if_match(ws, 1),
    )
    assert r.status_code == 200, r.text
    assert r.json()["pricing_status"] == "complete"
    assert r.json()["total_amount"] == "1712.5000"
    assert r.json()["lines"][0]["price_source"] == "manual"
    r = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    assert r.status_code == 409  # validity already passed
    await client.patch(
        f"{QT}/{q['id']}", json={"valid_until": "2026-12-01"}, headers=if_match(ws, 2)
    )
    assert (await transition(client, ws, f"{QT}/{q['id']}", "sent")).status_code == 200
    # Sent quotations are frozen.
    r = await client.patch(f"{QT}/{q['id']}", json={"notes": "x"}, headers=if_match(ws, 4))
    assert r.status_code == 409


async def test_send_needs_a_named_place(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await create_quotation(client, ws, m.customer, [line(m.acetone)], incoterm_place=None)
    r = await transition(client, ws, f"{QT}/{q['id']}", "sent")
    assert r.status_code == 409
    assert r.json()["details"] == {"code": "incoterm.place_required"}
    assert "named place" in r.json()["detail"]


async def test_accept_after_validity_is_refused(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    with clock.frozen_at(NOW):
        q = await sent_quotation(
            client, ws, m.customer, [line(m.acetone)], valid_until="2026-12-01"
        )
    with clock.frozen_at(NOW + timedelta(days=1)):
        r = await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())
    assert r.status_code == 409
    assert "expired on 2026-12-01" in r.json()["detail"]


async def test_accept_needs_catalogued_products(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone), line(None)])
    r = await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"] == {"lines": [2]}


async def test_accept_without_pi_and_with_fixed_advance(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    r = await client.post(
        f"{QT}/{q['id']}/accept",
        json={"issue_pi": False, "advance_amount": "250.00"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    so = r.json()["sales_order"]
    assert so["status"] == "draft"
    assert so["pi_number"] is None
    assert so["advance_amount"] == "250.0000"
    assert so["balance_amount"] == "1000.0000"
    # Accepting twice is a conflict, not a second order.
    assert (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).status_code == 409
    r = await client.post(
        f"{QT}/{q['id']}/accept",
        json={"advance_amount": "1", "advance_pct": "1"},
        headers=ws.headers(),
    )
    assert r.status_code == 422


async def test_advance_cannot_exceed_total(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    r = await client.post(
        f"{QT}/{q['id']}/accept", json={"advance_amount": "5000"}, headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"] == {"code": "advance_too_large"}
    assert (await client.get(f"{QT}/{q['id']}", headers=ws.headers())).json()["status"] == "sent"


async def test_revise_supersedes_and_keeps_the_ref(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone, unit_cost="1")])
    r = await client.post(f"{QT}/{q['id']}/revise", headers=if_match(ws, 2))
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["ref"] == q["ref"]
    assert new["revision"] == 2
    assert new["status"] == "draft"
    assert new["supersedes_id"] == q["id"]
    assert new["lines"][0]["unit_price"] == "1.2500"
    assert new["lines"][0]["unit_cost"] == "1.0000"
    assert [(x["revision"], x["status"]) for x in new["revisions"]] == [
        (1, "superseded"),
        (2, "draft"),
    ]
    old = (await client.get(f"{QT}/{q['id']}", headers=ws.headers())).json()
    assert old["status"] == "superseded"
    # Only the live revision is listed unless superseded ones are asked for.
    listed = (await client.get(QT, headers=ws.headers())).json()["items"]
    assert [x["id"] for x in listed] == [new["id"]]
    superseded = (
        await client.get(QT, params={"status": "superseded"}, headers=ws.headers())
    ).json()
    assert [x["id"] for x in superseded["items"]] == [q["id"]]
    assert (await client.post(f"{QT}/{q['id']}/revise", headers=ws.headers())).status_code == 409
    assert (await client.post(f"{QT}/{new['id']}/revise", headers=ws.headers())).status_code == 409
    # Revise the new revision after it's sent and rejected.
    await transition(client, ws, f"{QT}/{new['id']}", "sent")
    r = await client.post(
        f"{QT}/{new['id']}/reject", json={"reason": "Price too high"}, headers=ws.headers()
    )
    assert r.json()["status"] == "rejected"
    assert r.json()["decision_reason"] == "Price too high"
    r = await client.post(f"{QT}/{new['id']}/revise", headers=ws.headers())
    assert r.json()["revision"] == 3


async def test_reject_and_expire(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    url = f"{QT}/{q['id']}"
    assert (await client.post(f"{url}/reject", json={}, headers=ws.headers())).status_code == 422
    assert (await transition(client, ws, url, "rejected")).status_code == 409
    assert (await transition(client, ws, url, "accepted")).status_code == 409
    assert (await transition(client, ws, url, "superseded")).status_code == 409
    assert (await transition(client, ws, url, "draft")).status_code == 409
    r = await transition(client, ws, url, "expired")
    assert r.json()["status"] == "expired"
    assert (await client.post(f"{url}/accept", headers=ws.headers())).status_code == 409
    q2 = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    r = await transition(client, ws, f"{QT}/{q2['id']}", "rejected", reason="Buyer cancelled")
    assert r.json()["status"] == "rejected"
    assert r.json()["decided_at"] is not None


async def test_stale_if_match_on_actions(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    for path in ("accept", "revise"):
        r = await client.post(f"{QT}/{q['id']}/{path}", headers=if_match(ws, 1))
        assert r.status_code == 412, path
    r = await client.post(f"{QT}/{q['id']}/reject", json={"reason": "x"}, headers=if_match(ws, 1))
    assert r.status_code == 412
    r = await client.post(
        f"{QT}/{q['id']}/accept", headers={**ws.headers(), "If-Match": "nonsense"}
    )
    assert r.status_code == 412


# ---------------------------------------------------------------- sales orders and purchase orders


async def test_sales_order_manual_create_pi_and_edit_rules(
    client: httpx.AsyncClient, ws: Workspace, m: Master, frozen: None
) -> None:
    r = await client.post(
        SO,
        json={
            "customer_id": m.customer,
            "currency": "EUR",
            "incoterm": "DAP",
            "incoterm_place": "Hamburg warehouse",
            "freight_amount": "900",
            "advance_pct": "20",
            "customer_po_number": "PO-SYN-1",
            "lines": [line(m.acetone, "100", "10")],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    so = r.json()
    assert so["status"] == "draft"
    assert so["total_amount"] == "1900.0000"
    assert so["advance_amount"] == "380.0000"
    url = f"{SO}/{so['id']}"
    r = await client.patch(
        url, json={"lines": [line(m.acetone, "200", "10")]}, headers=if_match(ws, 1)
    )
    assert r.json()["total_amount"] == "2900.0000"
    assert r.json()["advance_amount"] == "580.0000"
    r = await client.post(f"{url}/proforma", json={"pi_date": "2026-11-30"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["pi_number"] == "PI/26-27/001"
    assert r.json()["pi_date"] == "2026-11-30"
    assert r.json()["status"] == "pi_issued"
    assert (await client.post(f"{url}/proforma", headers=ws.headers())).status_code == 409
    version = r.json()["version"]
    r = await client.patch(url, json={"freight_amount": "1"}, headers=if_match(ws, version))
    assert r.status_code == 409
    r = await client.patch(
        url,
        json={"customer_po_date": "2026-11-29", "notes": "Signed PI received"},
        headers=if_match(ws, version),
    )
    assert r.status_code == 200
    assert (await transition(client, ws, url, "cancelled")).status_code == 409
    r = await transition(client, ws, url, "cancelled", reason="Buyer withdrew")
    assert r.json()["status"] == "cancelled"
    assert r.json()["status_reason"] == "Buyer withdrew"
    r = await client.patch(url, json={"notes": "x"}, headers=if_match(ws, r.json()["version"]))
    assert r.status_code == 409


async def test_sales_order_pipeline_and_pi_via_transition(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    r = await client.post(
        SO,
        json={
            "customer_id": m.customer,
            "currency": "USD",
            "incoterm": "FOB",
            "lines": [line(m.acetone)],
        },
        headers=ws.headers(),
    )
    url = f"{SO}/{r.json()['id']}"
    # A PI states the Incoterm with its named place.
    r = await transition(client, ws, url, "pi_issued")
    assert r.status_code == 409
    assert r.json()["details"] == {"code": "incoterm.place_required"}
    r = await client.patch(url, json={"incoterm_place": "Nhava Sheva"}, headers=if_match(ws, 1))
    assert r.status_code == 200, r.text
    r = await transition(client, ws, url, "pi_issued")
    assert r.status_code == 200, r.text
    assert r.json()["pi_number"] is not None
    for target in ("confirmed", "partially_shipped", "shipped", "closed"):
        r = await transition(client, ws, url, target)
        assert r.status_code == 200, (target, r.text)
    assert (await transition(client, ws, url, "confirmed")).status_code == 409


async def test_sales_order_validation(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    base = {
        "customer_id": m.customer,
        "currency": "USD",
        "incoterm": "FOB",
        "lines": [line(m.acetone)],
    }
    bad = [
        {"lines": [line(None)]},
        {"advance_pct": "10", "advance_amount": "5"},
        {"advance_pct": "110"},
        {"customer_id": m.supplier},
        {"lines": [line(m.acetone, supplier_id=m.customer)]},
    ]
    for overrides in bad:
        r = await client.post(SO, json={**base, **overrides}, headers=ws.headers())
        assert r.status_code == 422, overrides


async def test_purchase_order_manual_and_transitions(
    client: httpx.AsyncClient, ws: Workspace, m: Master, frozen: None
) -> None:
    r = await client.post(
        PO,
        json={
            "supplier_id": m.supplier,
            "currency": "INR",
            "lines": [line(m.acetone, "16000", "82.5", discount_pct="1")],
            "freight_amount": "4500",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    po = r.json()
    assert po["order_date"] == "2026-12-01"
    assert po["incoterm"] is None
    assert po["total_amount"] == "1311300.0000"  # 1,320,000 - 13,200 + 4,500
    assert po["supplier_name"].startswith("Gujarat Solvents")
    url = f"{PO}/{po['id']}"
    assert (
        await client.post(
            PO,
            json={**{"supplier_id": m.customer, "currency": "INR", "lines": [line(m.acetone)]}},
            headers=ws.headers(),
        )
    ).status_code == 422
    r = await transition(client, ws, url, "issued")
    assert r.json()["status"] == "issued"
    v = r.json()["version"]
    assert (
        await client.patch(url, json={"lines": [line(m.acetone)]}, headers=if_match(ws, v))
    ).status_code == 409
    r = await client.patch(url, json={"cargo_ready_date": "2027-01-15"}, headers=if_match(ws, v))
    assert r.status_code == 200
    for target in ("acknowledged", "in_production", "ready", "dispatched", "closed"):
        r = await transition(client, ws, url, target)
        assert r.status_code == 200, target
    assert (await transition(client, ws, url, "cancelled", reason="x")).status_code == 409


# ---------------------------------------------------------------- lists, filters, boards


async def _board_fixture(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> list[dict[str, Any]]:
    made = [
        await create_quotation(client, ws, m.customer, [line(m.acetone, "100", "10")]),
        await create_quotation(client, ws, m.customer, [line(m.acetone, "100", "2.5")]),
        await create_quotation(
            client, ws, m.customer2, [line(m.acetone, "10", "1")], currency="EUR"
        ),
        await sent_quotation(
            client, ws, m.customer2, [line(m.toluene, "1", "99.99", description="Toluene sample")]
        ),
        await create_quotation(
            client, ws, m.customer2, [line(m.acetone, price=None)], incoterm="CIF"
        ),
    ]
    return made


async def test_board_by_stage_with_counts_and_sums(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await _board_fixture(client, ws, m)
    r = await client.get(QT, params={"group_by": "stage"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    board = r.json()
    assert board["group_by"] == "stage"
    groups = {g["key"]: g for g in board["groups"]}
    assert list(groups) == ["draft", "sent"]
    draft = groups["draft"]
    assert draft["label"] == "Draft"
    assert draft["count"] == 4
    assert draft["totals"] == [
        {"currency": "EUR", "amount": "10.0000"},
        {"currency": "USD", "amount": "1250.0000"},
    ]
    assert len(draft["items"]) == 4
    assert draft["next_cursor"] is None
    assert groups["sent"]["totals"] == [{"currency": "USD", "amount": "99.9900"}]

    r = await client.get(
        QT, params={"group_by": "stage", "show_empty": "true"}, headers=ws.headers()
    )
    keys = [g["key"] for g in r.json()["groups"]]
    assert keys == ["draft", "sent", "accepted", "rejected", "expired"]
    assert r.json()["groups"][2] == {
        "key": "accepted",
        "label": "Accepted",
        "count": 0,
        "totals": [],
        "items": [],
        "next_cursor": None,
    }


async def test_board_pages_within_a_group(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    await _board_fixture(client, ws, m)
    r = await client.get(QT, params={"group_by": "stage", "limit": 3}, headers=ws.headers())
    draft = r.json()["groups"][0]
    assert draft["count"] == 4
    assert len(draft["items"]) == 3
    assert draft["next_cursor"]
    rest = await client.get(
        QT,
        params={"status": "draft", "cursor": draft["next_cursor"], "limit": 3},
        headers=ws.headers(),
    )
    assert len(rest.json()["items"]) == 1
    seen = {x["id"] for x in draft["items"]} | {x["id"] for x in rest.json()["items"]}
    assert len(seen) == 4
    bad = await client.get(
        QT, params={"group_by": "stage", "cursor": draft["next_cursor"]}, headers=ws.headers()
    )
    assert bad.status_code == 400


async def test_board_by_customer(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    await _board_fixture(client, ws, m)
    r = await client.get(QT, params={"group_by": "customer"}, headers=ws.headers())
    groups = r.json()["groups"]
    assert [g["key"] for g in groups] == [m.customer2, m.customer]  # Busan before Rhein
    assert groups[0]["label"].startswith("Busan Textile")
    assert groups[0]["count"] == 3
    assert groups[0]["totals"] == [
        {"currency": "EUR", "amount": "10.0000"},
        {"currency": "USD", "amount": "99.9900"},
    ]
    assert groups[1]["totals"] == [{"currency": "USD", "amount": "1250.0000"}]


async def test_requirement_board_and_filters(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    a = await requirement(client, ws, m.customer)
    await requirement(client, ws, m.customer2, lines=[{"description": "Cotton yarn Ne 30/1"}])
    await requirement(client, ws, None)
    await transition(client, ws, f"{REQ}/{a['id']}", "analysing")
    r = await client.get(REQ, params={"group_by": "stage"}, headers=ws.headers())
    groups = {g["key"]: g for g in r.json()["groups"]}
    assert groups["new"]["count"] == 2
    assert groups["analysing"]["count"] == 1
    assert groups["new"]["totals"] == []
    r = await client.get(REQ, params={"group_by": "customer"}, headers=ws.headers())
    assert [g["key"] for g in r.json()["groups"]][-1] == "none"
    assert r.json()["groups"][-1]["label"] == "No customer"

    def refs(resp: httpx.Response) -> set[str]:
        return {x["ref"] for x in resp.json()["items"]}

    h = ws.headers()
    assert refs(await client.get(REQ, params={"q": "yarn"}, headers=h)) == {"RFQ-0002"}
    assert refs(await client.get(REQ, params={"q": "busan"}, headers=h)) == {"RFQ-0002"}
    assert refs(await client.get(REQ, params={"q": "RFQ-0003"}, headers=h)) == {"RFQ-0003"}
    assert refs(await client.get(REQ, params={"q": "100%"}, headers=h)) == set()
    assert refs(await client.get(REQ, params={"customer_id": m.customer}, headers=h)) == {
        "RFQ-0001"
    }
    both = await client.get(REQ, params=[("status", "new"), ("status", "analysing")], headers=h)
    assert len(both.json()["items"]) == 3
    assert refs(await client.get(REQ, params={"status": "analysing"}, headers=h)) == {"RFQ-0001"}
    assert (await client.get(REQ, params={"status": "bogus"}, headers=h)).status_code == 422
    assert (await client.get(REQ, params={"group_by": "supplier"}, headers=h)).status_code == 422


async def test_cursor_pagination_newest_first(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = [await requirement(client, ws, None) for _ in range(5)]
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get(REQ, params=params, headers=ws.headers())).json()
        seen += [x["id"] for x in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [x["id"] for x in reversed(made)]
    assert (
        await client.get(REQ, params={"cursor": "garbage"}, headers=ws.headers())
    ).status_code == 400


async def test_sales_and_purchase_order_boards(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, cif_lines(m)[:2], **cif_charges())
    so = (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).json()["sales_order"]
    await transition(client, ws, f"{SO}/{so['id']}", "confirmed")
    await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers())
    r = await client.get(SO, params={"group_by": "customer"}, headers=ws.headers())
    assert r.json()["groups"][0]["totals"] == [{"currency": "USD", "amount": so["total_amount"]}]
    r = await client.get(PO, params={"group_by": "supplier"}, headers=ws.headers())
    totals = {g["key"]: g["totals"] for g in r.json()["groups"]}
    assert totals[m.supplier] == [{"currency": "USD", "amount": "15680.0000"}]
    r = await client.get(PO, params={"group_by": "stage"}, headers=ws.headers())
    assert r.json()["groups"][0]["key"] == "draft"
    assert r.json()["groups"][0]["count"] == 2
    assert (
        await client.get(PO, params={"group_by": "customer"}, headers=ws.headers())
    ).status_code == 422


# ---------------------------------------------------------------- idempotency


async def test_idempotent_creates_and_actions(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    body = {"customer_id": m.customer, "notes": "from the phone"}
    h = {**ws.headers(), "Idempotency-Key": "req-1"}
    first = await client.post(REQ, json=body, headers=h)
    again = await client.post(REQ, json=body, headers=h)
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]
    assert (
        await client.post(REQ, json={**body, "notes": "different"}, headers=h)
    ).status_code == 409

    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    h = {**ws.headers(), "Idempotency-Key": "accept-1"}
    a = await client.post(f"{QT}/{q['id']}/accept", json={"advance_pct": "10"}, headers=h)
    b = await client.post(f"{QT}/{q['id']}/accept", json={"advance_pct": "10"}, headers=h)
    assert a.status_code == b.status_code == 201
    assert a.json()["sales_order"]["id"] == b.json()["sales_order"]["id"]
    listed = (await client.get(SO, headers=ws.headers())).json()["items"]
    assert len(listed) == 1

    req = await requirement(client, ws, m.customer)
    h = {**ws.headers(), "Idempotency-Key": "draft-1"}
    d1 = await client.post(f"{REQ}/{req['id']}/quotation-draft", headers=h)
    d2 = await client.post(f"{REQ}/{req['id']}/quotation-draft", headers=h)
    assert d1.json()["id"] == d2.json()["id"]


# ---------------------------------------------------------------- permissions and cost visibility


async def test_viewer_reads_prices_but_not_costs(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await sent_quotation(client, ws, m.customer, cif_lines(m)[:2], **cif_charges())
    so = (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).json()["sales_order"]
    await transition(client, ws, f"{SO}/{so['id']}", "confirmed")
    pos = (await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers())).json()
    viewer = await ws.add_member(Role.VIEWER)

    vq = (await client.get(f"{QT}/{q['id']}", headers=viewer)).json()
    assert vq["costs_visible"] is False
    assert vq["total_amount"] == q["total_amount"]
    assert vq["lines"][0]["unit_price"] == "1.2500"
    assert vq["margin_amount"] is None
    assert vq["margin_pct"] is None
    assert vq["cost_total"] is None
    assert vq["lines"][0]["unit_cost"] is None
    assert vq["lines"][0]["supplier_id"] is None
    assert vq["lines"][0]["cost_source"] is None

    vso = (await client.get(f"{SO}/{so['id']}", headers=viewer)).json()
    assert vso["margin_amount"] is None
    assert vso["lines"][0]["unit_cost"] is None
    assert all(p["supplier_id"] is None for p in vso["purchase_orders"])

    po_id = pos["purchase_orders"][0]["id"]
    vpo = (await client.get(f"{PO}/{po_id}", headers=viewer)).json()
    assert vpo["costs_visible"] is False
    assert vpo["total_amount"] is None
    assert vpo["lines"][0]["unit_price"] is None
    assert vpo["lines"][0]["line_total"] is None
    board = (await client.get(PO, params={"group_by": "stage"}, headers=viewer)).json()
    assert board["groups"][0]["count"] == 2
    assert board["groups"][0]["totals"] == []
    listed = (await client.get(QT, params={"status": "accepted"}, headers=viewer)).json()
    assert listed["items"][0]["margin_amount"] is None

    # Viewers can't write anything.
    assert (await client.post(REQ, json={}, headers=viewer)).status_code == 403
    assert (await client.post(f"{QT}/{q['id']}/revise", headers=viewer)).status_code == 403
    assert (
        await transition(client, ws, f"{PO}/{po_id}", "issued", headers=viewer)
    ).status_code == 403


async def test_finance_and_ops_see_costs(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    q = await create_quotation(client, ws, m.customer, cif_lines(m)[:1], **cif_charges())
    finance = await ws.add_member(Role.FINANCE)
    ops = await ws.add_member(Role.OPS)
    for headers in (finance, ops):
        body = (await client.get(f"{QT}/{q['id']}", headers=headers)).json()
        assert body["costs_visible"] is True
        assert body["margin_amount"] is not None
        assert body["lines"][0]["unit_cost"] == "0.9800"
    # Finance reads trade but doesn't write it.
    assert (await client.post(f"{REQ}", json={}, headers=finance)).status_code == 403
    assert (await client.post(f"{REQ}", json={}, headers=ops)).status_code == 201


async def test_requires_authentication(client: httpx.AsyncClient) -> None:
    for url in (REQ, QT, SO, PO):
        assert (await client.get(url)).status_code == 401


# ---------------------------------------------------------------- tenant isolation


async def test_other_tenants_see_nothing(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    req = await requirement(client, ws, m.customer)
    q = await sent_quotation(client, ws, m.customer, cif_lines(m)[:1], **cif_charges())
    so = (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).json()["sales_order"]
    await transition(client, ws, f"{SO}/{so['id']}", "confirmed")
    po = (await client.post(f"{SO}/{so['id']}/purchase-orders", headers=ws.headers())).json()
    po_id = po["purchase_orders"][0]["id"]
    oh = other_ws.headers()
    targets = {
        f"{REQ}/{req['id']}": "cancelled",
        f"{QT}/{q['id']}": "expired",
        f"{SO}/{so['id']}": "cancelled",
        f"{PO}/{po_id}": "cancelled",
    }
    stale = {**oh, "If-Match": 'W/"1"'}
    for url, target in targets.items():
        assert (await client.get(url, headers=oh)).status_code == 404, url
        assert (await client.patch(url, json={"notes": "x"}, headers=stale)).status_code == 404
        r = await transition(client, other_ws, url, target, reason="x")
        assert r.status_code == 404, url
    assert (await client.post(f"{QT}/{q['id']}/revise", headers=oh)).status_code == 404
    assert (await client.post(f"{REQ}/{req['id']}/quotation-draft", headers=oh)).status_code == 404
    assert (await client.post(f"{SO}/{so['id']}/purchase-orders", headers=oh)).status_code == 404
    for url in (REQ, QT, SO, PO):
        assert (await client.get(url, headers=oh)).json()["items"] == []
        board = (await client.get(url, params={"group_by": "stage"}, headers=oh)).json()
        assert board["groups"] == []
    # Another tenant's records can't be linked by id either.
    other = await master(client, other_ws)
    r = await client.post(
        QT,
        json={
            "customer_id": other.customer,
            "requirement_id": req["id"],
            "currency": "EUR",
            "incoterm": "FOB",
            "lines": [line(other.acetone)],
        },
        headers=oh,
    )
    assert r.status_code == 404
    r = await client.post(
        PO,
        json={
            "supplier_id": other.supplier,
            "sales_order_id": so["id"],
            "currency": "EUR",
            "lines": [line(other.acetone)],
        },
        headers=oh,
    )
    assert r.status_code == 404


# ---------------------------------------------------------------- audit and events


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def test_every_write_is_audited_with_an_event(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    req = await requirement(
        client,
        ws,
        m.customer,
        currency="USD",
        lines=[
            {"description": "Acetone", "product_id": m.acetone, "quantity": "10", "unit": "KGM"}
        ],
    )
    q = (await client.post(f"{REQ}/{req['id']}/quotation-draft", headers=ws.headers())).json()
    await client.patch(
        f"{QT}/{q['id']}",
        json={
            "freight_amount": "10",
            "insurance_amount": "1",
            "lines": [line(m.acetone, "10", "5")],
        },
        headers=if_match(ws, 1),
    )
    await transition(client, ws, f"{QT}/{q['id']}", "sent")
    so = (await client.post(f"{QT}/{q['id']}/accept", headers=ws.headers())).json()["sales_order"]
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        events = [
            r[0]
            for r in (
                await s.execute(text("SELECT type FROM domain_events ORDER BY created_at, id"))
            ).all()
        ]
        audits = (
            await s.execute(
                text(
                    "SELECT subject_type, action, changes FROM audit_log WHERE subject_id = :id ORDER BY created_at"
                ),
                {"id": q["id"]},
            )
        ).all()
        payloads = [
            r[0] for r in (await s.execute(text("SELECT payload::text FROM domain_events"))).all()
        ]
    for expected in (
        "requirement.created",
        "quotation.drafted",
        "quotation.updated",
        "quotation.sent",
        "requirement.status_changed",
        "sales_order.created",
        "sales_order.pi_issued",
        "quotation.accepted",
    ):
        assert expected in events, expected
    assert [a[1] for a in audits] == ["create", "update", "update", "approve"]
    assert audits[1][2]["freight_amount"] == {"from": None, "to": "10.0000"}
    assert audits[1][2]["lines"] == {"changed": True}
    # Events are visible to every reader: they never carry costs or margins.
    assert not any("margin" in p or "unit_cost" in p for p in payloads)
    assert so["pi_number"]
