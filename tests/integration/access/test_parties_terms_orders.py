"""Parties (tax ids by pack, terms, board, summary), the payment-terms catalogue, payment-term
snapshots on quotations and orders, the margin floor and the receiving account of payments
(ADR 0078)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import update

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.shipment import Shipment
from tests.access_support import DE_VAT, GSTIN, IN_ACCOUNT
from tests.integration import orders_support as o
from tests.integration.access.conftest import API, add_member, if_match
from tests.integration.conftest import Workspace
from tests.integration.payments import support as pay

TERMS = f"{API}/payment-terms"
PARTIES = f"{API}/parties"
THIRTY_SEVENTY = {
    "name": "30% advance, 70% 60 days BL",
    "components": [
        {"kind": "advance", "percent": "30"},
        {"kind": "open_account", "percent": "70", "days": 60, "trigger": "bl_date"},
    ],
}


async def term(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    r = await client.post(TERMS, json=body or THIRTY_SEVENTY, headers=ws.headers())
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


# ---------------------------------------------------------------- parties


async def test_party_tax_ids_are_validated_by_the_country_pack(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    base = {"legal_name": "Gujarat Solvents Synthetic", "roles": ["supplier"], "country": "IN"}
    ok = await client.post(
        PARTIES,
        json={**base, "tax_ids": [{"type": "gstin", "value": GSTIN.lower()}]},
        headers=ws.headers(),
    )
    assert ok.status_code == 201
    assert [(t["type"], t["value"], t["status"]) for t in ok.json()["tax_ids"]] == [
        ("GSTIN", GSTIN, "verified")
    ]
    bad = await client.post(
        PARTIES,
        json={**base, "tax_ids": [{"type": "GSTIN", "value": "27AAPFU0939F1ZX"}]},
        headers=ws.headers(),
    )
    assert bad.status_code == 422
    assert bad.json()["details"]["code"] == "tax_id_invalid"
    wrong = await client.post(
        PARTIES, json={**base, "tax_ids": [{"type": "VAT", "value": DE_VAT}]}, headers=ws.headers()
    )
    assert wrong.status_code == 422
    assert wrong.json()["details"]["code"] == "tax_id_type_unknown"
    # Moving the party to Germany re-checks its ids with the German pack.
    pid = ok.json()["id"]
    moved = await client.patch(
        f"{PARTIES}/{pid}", json={"country": "DE"}, headers=if_match(ws.headers(), 1)
    )
    assert moved.status_code == 422
    de = await client.patch(
        f"{PARTIES}/{pid}", json={"country": "DE", "tax_ids": [{"type": "VAT", "value": DE_VAT}]},
        headers=if_match(ws.headers(), 1),
    )  # fmt: skip
    assert de.status_code == 200
    assert de.json()["tax_ids"][0]["value"] == DE_VAT


async def test_party_terms_fields(client: httpx.AsyncClient, ws: Workspace) -> None:
    t = await term(client, ws)
    body = {"legal_name": "Rhein Chemie Synthetic", "roles": ["customer"], "country": "DE",
            "default_incoterm": "CIF", "default_incoterm_place": "Hamburg",
            "payment_term_id": t["id"], "language": "de"}  # fmt: skip
    r = await client.post(PARTIES, json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["default_incoterm"], p["default_incoterm_place"], p["payment_term_id"]) == (
        "CIF",
        "Hamburg",
        t["id"],
    )
    bad = await client.post(PARTIES, json={**body, "default_incoterm": "XYZ"}, headers=ws.headers())
    assert bad.status_code == 422
    missing = await client.post(
        PARTIES,
        json={**body, "payment_term_id": "00000000-0000-7000-8000-000000000000"},
        headers=ws.headers(),
    )
    assert missing.status_code == 422
    # A term parties use can't be archived.
    in_use = await client.delete(f"{TERMS}/{t['id']}", headers=if_match(ws.headers(), 1))
    assert in_use.status_code == 409
    details = in_use.json()["details"]
    assert details["code"] == "has_dependents"
    [parties] = details["dependents"]
    assert parties["subject_type"] == "party"
    assert parties["count"] == 1
    assert parties["refs"] == [body["legal_name"]]


async def test_party_board(client: httpx.AsyncClient, ws: Workspace) -> None:
    for name, roles, country in (
        ("Alpha Synthetic", ["customer"], "DE"),
        ("Beta Synthetic", ["customer", "consignee"], "DE"),
        ("Gamma Synthetic", ["supplier"], "IN"),
    ):
        await client.post(
            PARTIES,
            json={"legal_name": name, "roles": roles, "country": country},
            headers=ws.headers(),
        )
    board = (await client.get(PARTIES, params={"group_by": "role"}, headers=ws.headers())).json()
    groups = {g["key"]: g for g in board["groups"]}
    assert board["group_by"] == "role"
    assert groups["customer"]["count"] == 2
    assert groups["consignee"]["count"] == 1
    assert [p["legal_name"] for p in groups["customer"]["items"]] == [
        "Alpha Synthetic",
        "Beta Synthetic",
    ]
    by_country = (
        await client.get(PARTIES, params={"group_by": "country"}, headers=ws.headers())
    ).json()
    assert {g["key"]: g["count"] for g in by_country["groups"]} == {"DE": 2, "IN": 1}
    assert next(g for g in by_country["groups"] if g["key"] == "DE")["label"] == "Germany"
    empty = (
        await client.get(
            PARTIES, params={"group_by": "role", "show_empty": "true"}, headers=ws.headers()
        )
    ).json()
    assert "bank" in {g["key"] for g in empty["groups"]}
    status = (
        await client.get(
            PARTIES, params={"group_by": "status", "role": "supplier"}, headers=ws.headers()
        )
    ).json()
    assert [(g["key"], g["count"]) for g in status["groups"]] == [("active", 1)]
    assert (
        await client.get(PARTIES, params={"group_by": "role", "cursor": "x"}, headers=ws.headers())
    ).status_code == 400
    assert (
        await client.get(PARTIES, params={"group_by": "colour"}, headers=ws.headers())
    ).status_code == 422


async def test_party_summary_on_seeded_data(client: httpx.AsyncClient, ws: Workspace) -> None:
    with clock.frozen_at(pay.NOW):
        customer = await pay.customer(client, ws)
        so = await pay.sales_order(client, ws, customer)
        await pay.sales_order(client, ws, customer, status="draft", currency="EUR")
        ship = await pay.shipment(client, ws, customer, so["id"])
        await pay.shipment(client, ws, customer, None)
        inv = await pay.invoice(client, ws, so["id"])
        await o.create_quotation(client, ws, customer, [o.line(None)])
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        # Sailed (ADR 0071): operations moved on, so the board phase is in transit.
        await s.execute(
            update(Shipment)
            .where(Shipment.id == ship["id"])
            .values(ops_state="sailed", phase="in_transit")
        )
    with clock.frozen_at(pay.NOW + timedelta(days=60)):
        s1 = (await client.get(f"{PARTIES}/{customer}/summary", headers=ws.headers())).json()
    assert s1["open_quotations"] == 1
    assert s1["open_sales_orders"] == 2
    assert {v["currency"] for v in s1["open_sales_order_value"]} == {"USD", "EUR"}
    assert (s1["active_shipments"], s1["shipments_in_transit"]) == (2, 1)
    assert s1["open_invoices"] == 1
    assert s1["overdue_invoices"] == 1
    (usd,) = s1["receivables"]
    assert usd["currency"] == inv["currency"]
    assert usd["amount"] == inv["outstanding_amount"]
    assert usd["overdue_amount"] == inv["outstanding_amount"]
    assert s1["receivables_visible"] is True
    assert s1["last_contact_at"] is None
    sales = await add_member(client, ws, Role.SALES)
    s2 = (await client.get(f"{PARTIES}/{customer}/summary", headers=sales.headers)).json()
    assert s2["receivables"] == []
    assert s2["receivables_visible"] is False
    assert s2["open_invoices"] == 1
    other = await add_member(client, ws, Role.VIEWER)
    assert (
        await client.get(f"{PARTIES}/{customer}/summary", headers=other.headers)
    ).status_code == 200
    assert (
        await client.get(
            f"{PARTIES}/00000000-0000-7000-8000-000000000000/summary", headers=ws.headers()
        )
    ).status_code == 404


# ---------------------------------------------------------------- payment terms


async def test_payment_term_catalogue(client: httpx.AsyncClient, ws: Workspace) -> None:
    t = await term(client, ws)
    assert t["description"] == "30% advance; 70% open account 60 days from BL date"
    assert (t["advance_percent"], t["credit_days"]) == ("30", 60)
    dup = await client.post(
        TERMS, json={**THIRTY_SEVENTY, "name": THIRTY_SEVENTY["name"].upper()}, headers=ws.headers()
    )
    assert dup.status_code == 409
    bad = await client.post(
        TERMS,
        json={"name": "x", "components": [{"kind": "advance", "percent": "40"}]},
        headers=ws.headers(),
    )
    assert bad.status_code == 422
    url = f"{TERMS}/{t['id']}"
    r = await client.patch(
        url, json={"description": "As agreed"}, headers=if_match(ws.headers(), 1)
    )
    assert r.status_code == 200
    assert r.json()["description"] == "As agreed"
    assert (
        await client.patch(url, json={"name": "y"}, headers=if_match(ws.headers(), 1))
    ).status_code == 412
    page = (await client.get(TERMS, params={"q": "advance"}, headers=ws.headers())).json()
    assert [x["id"] for x in page["items"]] == [t["id"]]
    assert (await client.delete(url, headers=if_match(ws.headers(), 2))).status_code == 204
    assert (await client.get(url, headers=ws.headers())).status_code == 404


async def test_payment_term_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    t = await term(client, ws)
    for role, write in (
        (Role.ADMIN, 201),
        (Role.FINANCE, 201),
        (Role.SALES, 403),
        (Role.VIEWER, 403),
    ):
        m = await add_member(client, ws, role)
        assert (await client.get(TERMS, headers=m.headers)).status_code == 200
        body = {**THIRTY_SEVENTY, "name": f"Term by {role.value}"}
        assert (await client.post(TERMS, json=body, headers=m.headers)).status_code == write, role
    assert (await client.get(f"{TERMS}/{t['id']}", headers=other_ws.headers())).status_code == 404


async def test_quotation_and_order_keep_a_snapshot_of_the_term(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await o.master(client, ws)
    t = await term(client, ws)
    q = await o.create_quotation(
        client, ws, m.customer, [o.line(m.acetone)], payment_term_id=t["id"]
    )
    assert q["payment_term_id"] == t["id"]
    assert q["payment_term_snapshot"]["description"] == t["description"]
    assert q["payment_terms"] == t["description"]
    # Editing the catalogue changes neither the quotation nor the order made from it.
    await client.patch(
        f"{TERMS}/{t['id']}",
        json={"components": [{"kind": "lc_sight", "percent": "100"}]},
        headers=if_match(ws.headers(), 1),
    )
    q2 = (await client.get(f"{o.QT}/{q['id']}", headers=ws.headers())).json()
    assert (
        q2["payment_term_snapshot"]["description"]
        == "30% advance; 70% open account 60 days from BL date"
    )
    assert q2["payment_term_snapshot"]["version"] == 1
    await o.transition(client, ws, f"{o.QT}/{q['id']}", "sent")
    accepted = await client.post(
        f"{o.QT}/{q['id']}/accept", json={"issue_pi": False}, headers=ws.headers()
    )
    assert accepted.status_code in (200, 201), accepted.text
    so_id = accepted.json()["sales_order"]["id"]
    so = (await client.get(f"{o.SO}/{so_id}", headers=ws.headers())).json()
    assert so["payment_term_snapshot"]["version"] == 1
    assert so["payment_term_id"] == t["id"]
    # Setting the (changed) term again takes a new snapshot.
    r = await client.patch(
        f"{o.SO}/{so_id}",
        json={"payment_term_id": t["id"], "payment_terms": None},
        headers=if_match(ws.headers(), so["version"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["payment_term_snapshot"]["description"] == "100% LC at sight"


async def test_new_quotation_takes_the_customer_default_term(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    t = await term(client, ws)
    customer = await o.party(
        client, ws, "Rhein Chemie Synthetic", ["customer"], payment_term_id=t["id"]
    )
    product = await o.product(client, ws, "ACE-T1", "Acetone (synthetic)")
    q = await o.create_quotation(client, ws, customer, [o.line(product)])
    assert q["payment_term_id"] == t["id"]
    own_words = await o.create_quotation(
        client, ws, customer, [o.line(product)], payment_terms="Net 30"
    )
    assert own_words["payment_term_id"] is None
    assert own_words["payment_terms"] == "Net 30"


async def test_margin_floor_stops_sending_a_thin_quotation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await o.master(client, ws)
    thin = await o.create_quotation(
        client,
        ws,
        m.customer,
        [o.line(m.acetone, price="1.0000", unit_cost="0.9800", supplier_id=m.supplier)],
    )
    assert thin["margin_pct"] is not None
    put = await client.put(
        f"{API}/settings/approval-limits",
        json={"margin_floor_pct": "10"},
        headers=if_match(ws.headers(), 0),
    )
    assert put.status_code == 200
    r = await o.transition(client, ws, f"{o.QT}/{thin['id']}", "sent")
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "below_margin_floor"
    fat = await o.create_quotation(
        client,
        ws,
        m.customer,
        [o.line(m.acetone, price="1.5000", unit_cost="0.9800", supplier_id=m.supplier)],
    )
    assert (await o.transition(client, ws, f"{o.QT}/{fat['id']}", "sent")).status_code == 200


async def test_payments_land_in_the_default_account_of_their_currency(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    acc = await client.post(
        f"{API}/bank-accounts",
        json={"label": "USD EEFC", "kind": "eefc", "currency": "USD", "country": "IN",
              "account_holder": "Synthetic Exports", "bank_name": "Synthetic Bank", "account_number": IN_ACCOUNT},
        headers=ws.headers(),
    )  # fmt: skip
    assert acc.status_code == 201
    body = {"amount": "1000.00", "currency": "USD", "value_date": "2026-11-30"}
    p = await client.post(f"{API}/payments", json=body, headers=ws.headers())
    assert p.status_code == 201, p.text
    assert p.json()["bank_account_id"] == acc.json()["id"]
    eur = await client.post(
        f"{API}/payments",
        json={**body, "currency": "EUR", "bank_reference": "X1"},
        headers=ws.headers(),
    )
    assert eur.json()["bank_account_id"] is None
    wrong = await client.post(
        f"{API}/payments",
        json={
            **body,
            "currency": "EUR",
            "bank_reference": "X2",
            "bank_account_id": acc.json()["id"],
        },
        headers=ws.headers(),
    )
    assert wrong.status_code == 422
