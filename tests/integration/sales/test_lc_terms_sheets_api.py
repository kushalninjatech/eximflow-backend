"""LC terms sheets over HTTP (LC-07, LC-03c; ADR 0137): prepared from the order, rule packs and UCP
600 defaults with the source of every clause, generated through compose, edited as a draft,
marked sent, revised; and a received LC compared with it, its deviations flagged in scrutiny.
Refusals, If-Match, idempotency, permissions and isolation."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage
from app.clients.storage.base import ObjectStorage
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import (
    QT,
    SO,
    Master,
    create_quotation,
    line,
    master,
    transition,
)
from tests.integration.sales.support import ok, problem

API = "/api/v1"
LCS = f"{API}/letters-of-credit"
TODAY = clock.now().date()
SHIP_BY = TODAY + timedelta(days=60)


@pytest.fixture
def storage() -> ObjectStorage:
    return FakeStorage()


@pytest.fixture
def app(app: FastAPI, storage: ObjectStorage) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: storage
    return app


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Master:
    return await master(client, ws)


def url(order: dict[str, Any]) -> str:
    return f"{SO}/{order['id']}/lc-terms-sheets"


def match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def lc_order(client: httpx.AsyncClient, ws: Workspace, m: Master) -> dict[str, Any]:
    """CIF Hamburg, 16 t acetone at USD 1.25, paid by sight LC, shipment within 60 days."""
    q = await create_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, "16000", "1.2500")],
        incoterm="CIF",
        incoterm_place="Hamburg",
        freight_amount="1200.00",
        insurance_amount="40.00",
        payment_terms="100% by irrevocable LC at sight",
    )
    await ok(await transition(client, ws, f"{QT}/{q['id']}", "sent"))
    accepted = await ok(
        await client.post(
            f"{QT}/{q['id']}/accept",
            json={"payment_method": "lc_sight", "latest_ship_date": SHIP_BY.isoformat()},
            headers=ws.headers(),
        ),
        201,
    )
    return dict(accepted["sales_order"])


async def prepare(
    client: httpx.AsyncClient, ws: Workspace, order: dict[str, Any], **kw: Any
) -> dict[str, Any]:
    return await ok(await client.post(url(order), json=kw, headers=ws.headers()), 201)


async def test_terms_sheet_from_the_order_with_sources_and_a_document(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await lc_order(client, ws, m)
    sheet = await prepare(client, ws, order, port_of_discharge="Hamburg")
    terms = sheet["terms"]
    assert sheet["ref"].startswith("LTS/")
    assert (sheet["revision_no"], sheet["status"]) == (1, "draft")
    assert (terms["currency"], terms["amount"]) == ("USD", order["total_amount"])
    assert terms["tolerance_plus_pct"] == "5"
    assert terms["latest_shipment_date"] == SHIP_BY.isoformat()
    assert terms["expiry_date"] == (SHIP_BY + timedelta(days=21)).isoformat()
    assert terms["presentation_days"] == 21
    assert terms["expiry_place"].startswith("In India")
    assert terms["port_of_discharge"] == "Hamburg"
    assert terms["port_of_loading"] == "Any port in India"
    assert [d["code"] for d in terms["documents"]][:4] == ["CI", "PL", "BL", "INS"]
    assert order["pi_number"] in terms["goods_description"]
    assert sheet["sources"]["48"] == "ucp_600"
    assert sheet["sources"]["32B"] == "order"
    assert sheet["sources"]["44F"] == "order"
    assert {c["tag"] for c in sheet["clauses"]} >= {"32B", "39A", "31D", "44C", "48", "45A"}
    # Generated through compose and proposed for finalising like every generated document.
    assert sheet["document_id"]
    assert sheet["document"]["document_type_code"] == "LC_TERMS"
    assert sheet["document"]["doc_number"] == sheet["ref"]
    assert sheet["document"]["status"] in ("proposed", "blocked")
    doc = await ok(
        await client.get(f"{API}/documents/{sheet['document_id']}", headers=ws.headers())
    )
    assert doc["document_type_code"] == "LC_TERMS"
    got = await client.get(f"{url(order)}/{sheet['id']}", headers=ws.headers())
    assert got.headers["ETag"] == 'W/"1"'


async def test_edit_send_and_revise(client: httpx.AsyncClient, ws: Workspace, m: Master) -> None:
    order = await lc_order(client, ws, m)
    sheet = await prepare(client, ws, order)
    item = f"{url(order)}/{sheet['id']}"
    terms = {**sheet["terms"], "presentation_days": 30, "confirmation": "Without"}
    problem(await client.patch(item, json={"terms": terms}, headers=ws.headers()), 428)
    problem(
        await client.patch(item, json={"terms": terms}, headers={**ws.headers(), **match(9)}), 412
    )
    bad = {**terms, "expiry_date": SHIP_BY.isoformat()}
    problem(
        await client.patch(item, json={"terms": bad}, headers={**ws.headers(), **match(1)}),
        422,
        "expiry_before_shipment",
    )
    edited = await ok(
        await client.patch(
            item,
            json={"terms": terms, "notes": "Per buyer call"},
            headers={**ws.headers(), **match(1)},
        )
    )
    assert (
        edited["terms"]["presentation_days"],
        edited["sources"]["48"],
        edited["sources"]["49"],
    ) == (
        30,
        "person",
        "person",
    )
    assert edited["sources"]["32B"] == "order"
    assert edited["document"]["document_version"] == 2

    sent = await ok(
        await client.post(
            f"{item}/mark-sent", json={}, headers={**ws.headers(), **match(edited["version"])}
        )
    )
    assert (sent["status"], sent["sent_at"] is not None) == ("sent", True)
    problem(
        await client.post(f"{item}/mark-sent", json={}, headers=ws.headers()), 409, "already_sent"
    )
    problem(
        await client.patch(
            item, json={"notes": "x"}, headers={**ws.headers(), **match(sent["version"])}
        ),
        409,
        "terms_sheet_not_draft",
    )
    revised = await prepare(client, ws, order)
    assert (revised["ref"], revised["revision_no"], revised["status"]) == (sheet["ref"], 2, "draft")
    listed = await ok(await client.get(url(order), headers=ws.headers()))
    assert [(s["revision_no"], s["status"]) for s in listed] == [(2, "draft"), (1, "superseded")]
    problem(
        await client.post(f"{item}/mark-sent", json={}, headers=ws.headers()),
        409,
        "terms_sheet_superseded",
    )
    future = (clock.now() + timedelta(days=1)).isoformat()
    problem(
        await client.post(
            f"{url(order)}/{revised['id']}/mark-sent",
            json={"sent_at": future},
            headers=ws.headers(),
        ),
        422,
        "sent_at_invalid",
    )
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "sales_order", "subject_id": order["id"]},
            headers=ws.headers(),
        )
    )
    fields = {d["field"] for e in history["items"] for d in e.get("diffs") or []}
    assert {"lc_terms.presentation_days", "lc_terms_sheet.status"} <= fields


async def test_refusals_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    unpriced = await ok(
        await client.post(
            SO,
            json={
                "customer_id": m.customer,
                "currency": "USD",
                "incoterm": "FOB",
                "lines": [line(m.acetone, "100", None)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    problem(
        await client.post(url(unpriced), json={}, headers=ws.headers()), 409, "order_not_priced"
    )
    problem(
        await client.post(f"{SO}/{uuid.uuid4()}/lc-terms-sheets", json={}, headers=ws.headers()),
        404,
    )
    order = await lc_order(client, ws, m)
    key = {"Idempotency-Key": f"lts-{uuid.uuid4()}"}
    first = await client.post(url(order), json={}, headers={**ws.headers(), **key})
    again = await client.post(url(order), json={}, headers={**ws.headers(), **key})
    assert first.status_code == again.status_code == 201
    assert first.json()["id"] == again.json()["id"]
    viewer = await ws.add_member(Role.VIEWER)
    assert len(await ok(await client.get(url(order), headers=viewer))) == 1
    problem(await client.post(url(order), json={}, headers=viewer), 403)
    problem(await client.get(url(order), headers=other_ws.headers()), 404)
    problem(await client.get(f"{url(order)}/{first.json()['id']}", headers=other_ws.headers()), 404)
    problem(await client.get(f"{url(order)}/{uuid.uuid4()}", headers=ws.headers()), 404)
    await ok(await transition(client, ws, f"{SO}/{order['id']}", "cancelled", reason="Lost"))
    problem(await client.post(url(order), json={}, headers=ws.headers()), 409, "order_closed")


async def received_lc(
    client: httpx.AsyncClient,
    ws: Workspace,
    order: dict[str, Any],
    sheet: dict[str, Any],
    **change: Any,
) -> dict[str, Any]:
    terms = sheet["terms"]
    body: dict[str, Any] = {
        "lc_number": f"SYNLC{uuid.uuid4().hex[:8].upper()}",
        "currency": terms["currency"],
        "amount": terms["amount"],
        "tolerance_plus_pct": "5",
        "tolerance_minus_pct": "5",
        "expiry_date": terms["expiry_date"],
        "expiry_place": "INDIA",
        "latest_shipment_date": terms["latest_shipment_date"],
        "presentation_days": 21,
        "partial_shipments": "allowed",
        "transhipment": "allowed",
        "port_of_loading": "ANY PORT IN INDIA",
        "port_of_discharge": "HAMBURG",
        "draft_terms": "AT SIGHT",
        "documents_required_text": "+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS\n+PACKING LIST\n+FULL SET OF CLEAN ON BOARD BILLS OF LADING",
        "sales_order_id": order["id"],
    }
    body.update(change)
    return await ok(await client.post(LCS, json=body, headers=ws.headers()), 201)


async def test_a_received_lc_is_compared_and_deviations_are_flagged_in_scrutiny(
    client: httpx.AsyncClient, ws: Workspace, m: Master
) -> None:
    order = await lc_order(client, ws, m)
    sheet = await prepare(client, ws, order, port_of_discharge="Hamburg")
    await ok(
        await client.post(f"{url(order)}/{sheet['id']}/mark-sent", json={}, headers=ws.headers())
    )

    as_asked = await received_lc(client, ws, order, sheet)
    clean = await ok(await client.get(f"{LCS}/{as_asked['id']}/scrutiny", headers=ws.headers()))
    assert clean["terms_sheet"]["id"] == sheet["id"]
    assert clean["summary"]["deviations"] == 0
    assert not any(i["deviations"] for i in clean["items"])

    short = await received_lc(
        client,
        ws,
        order,
        sheet,
        presentation_days=14,
        documents_required_text=(
            "+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS\n+PHYTOSANITARY CERTIFICATE"
        ),
        tolerance_plus_pct=None,
        tolerance_minus_pct=None,
    )
    scrutiny = await ok(await client.get(f"{LCS}/{short['id']}/scrutiny", headers=ws.headers()))
    items = {i["clause_key"]: i for i in scrutiny["items"]}
    assert "terms_sheet_deviation" in items["48"]["flags"]
    assert items["48"]["deviations"][0]["expected"] == "21"
    assert items["48"]["deviations"][0]["found"] == "14"
    assert "not_in_terms_sheet" in items["46A.2"]["flags"]
    assert items["46A.1"]["deviations"] == []
    # The LC has no 39A clause at all: the deviation is listed apart.
    assert [d["clause_key"] for d in scrutiny["other_deviations"]] == ["39A"]
    assert scrutiny["summary"]["deviations"] == 3
    comparison = await ok(
        await client.get(f"{LCS}/{short['id']}/terms-sheet-comparison", headers=ws.headers())
    )
    assert comparison["terms_sheet"]["sales_order_ref"] == order["ref"]
    assert sorted(d["clause_key"] for d in comparison["deviations"]) == ["39A", "46A.2", "48"]
    assert all(d["message"] for d in comparison["deviations"])


async def test_an_lc_without_a_terms_sheet_compares_with_nothing(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Master
) -> None:
    order = await lc_order(client, ws, m)
    lc = await ok(
        await client.post(
            LCS,
            json={
                "lc_number": f"SYNLC{uuid.uuid4().hex[:8].upper()}",
                "currency": "USD",
                "amount": "21240",
                "expiry_date": (SHIP_BY + timedelta(days=21)).isoformat(),
                "sales_order_id": order["id"],
            },
            headers=ws.headers(),
        ),
        201,
    )
    comparison = await ok(
        await client.get(f"{LCS}/{lc['id']}/terms-sheet-comparison", headers=ws.headers())
    )
    assert (comparison["terms_sheet"], comparison["deviations"]) == (None, [])
    scrutiny = await ok(await client.get(f"{LCS}/{lc['id']}/scrutiny", headers=ws.headers()))
    assert scrutiny["terms_sheet"] is None
    problem(
        await client.get(f"{LCS}/{lc['id']}/terms-sheet-comparison", headers=other_ws.headers()),
        404,
    )
    problem(
        await client.get(f"{LCS}/{uuid.uuid4()}/terms-sheet-comparison", headers=ws.headers()), 404
    )
