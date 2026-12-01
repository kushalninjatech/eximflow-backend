"""Required documents per shipment through the API (ADR 0041): materialised from the rule packs,
recomputed deterministically when the facts change (M4 acceptance), status from the documents,
waivers, the docs -> customs guard; POL/POD lookups; a shipment from a sales order."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.document import Document
from tests.integration.conftest import Workspace
from tests.integration.links_support import new_sales_order
from tests.integration.orders_support import QT, line, master, sent_quotation
from tests.integration.shipments.conftest import (
    URL,
    add_booking,
    add_line,
    make_party,
    make_shipment,
    shipment_body,
    transition,
    waive_all,
)


async def requirements(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    r = await client.get(f"{URL}/{sid}/requirements", headers=ws.headers())
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def codes(req: dict[str, Any]) -> list[str]:
    return [d["document_type_code"] for d in req["documents"]]


async def test_a_new_shipment_has_its_required_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    req = await requirements(client, ws, s["id"])
    assert req["rules_source"] == "starter"
    assert {"CI", "PL", "BL", "ENS"} <= set(codes(req))
    ci = next(d for d in req["documents"] if d["document_type_code"] == "CI")
    assert ci["status"] == "missing"
    assert ci["status_label"] == "Missing"
    assert ci["blocks_customs"] is True
    assert ci["reasons"][0]["rule_key"] == "global.ci"
    bl = next(d for d in req["documents"] if d["document_type_code"] == "BL")
    assert bl["blocks_customs"] is False  # needed at sea, not before customs
    assert req["counts"]["missing"] == len(req["documents"])
    assert "CI" in req["outstanding_for_customs"]


async def test_changing_destination_payment_or_incoterm_recomputes_deterministically(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    to_eu = codes(await requirements(client, ws, sid))

    async def patch(body: dict[str, Any]) -> dict[str, Any]:
        current = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
        r = await client.patch(
            f"{URL}/{sid}",
            json=body,
            headers={**ws.headers(), "If-Match": f'"{current["version"]}"'},
        )
        assert r.status_code == 200, r.text
        return await requirements(client, ws, sid)

    to_us = codes(await patch({"destination_country": "US", "pod": "USNYC"}))
    assert "ENS" not in to_us
    assert set(to_us) != set(to_eu)
    back = codes(await patch({"destination_country": "DE", "pod": "DEHAM"}))
    assert back == to_eu  # same facts, same list, same order

    open_account = codes(await patch({"payment_method": "open_account"}))
    lc_sight = codes(await patch({"payment_method": "lc_sight"}))
    assert lc_sight == to_eu
    fob = codes(await patch({"incoterm": "FOB", "incoterm_place": "Nhava Sheva"}))
    assert "INS" not in fob  # the buyer insures under FOB
    assert "INS" in to_eu
    assert open_account is not None

    async with tenant_session(
        TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM), ws.sessions
    ) as db:
        events = (
            (
                await db.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == uuid.UUID(sid),
                        DomainEvent.type == "shipment.updated",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert any("required_documents" in e.payload for e in events)


async def test_a_document_counts_once_it_is_approved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as db:
        doc = Document(
            tenant_id=ws.tenant_id,
            lineage_id=uuid.uuid4(),
            document_type_code="CI",
            source="received",
            status="in_review",
            shipment_id=uuid.UUID(sid),
            storage_key="k",
            sha256="0" * 64,
            mime_type="application/pdf",
            size_bytes=10,
            original_filename="ci.pdf",
        )
        doc.lineage_id = doc.id = uuid.uuid4()
        db.add(doc)
    ci = next(
        d
        for d in (await requirements(client, ws, sid))["documents"]
        if d["document_type_code"] == "CI"
    )
    assert (ci["status"], ci["current_document_id"]) == ("in_review", str(doc.id))

    r = await client.post(
        f"/api/v1/documents/{doc.id}/review", json={"decision": "approve"}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    req = await requirements(client, ws, sid)
    ci = next(d for d in req["documents"] if d["document_type_code"] == "CI")
    assert (ci["status"], ci["blocks_customs"]) == ("approved", False)
    assert "CI" not in req["outstanding_for_customs"]

    r = await client.post(
        f"/api/v1/documents/{doc.id}/review", json={"decision": "reject"}, headers=ws.headers()
    )
    assert r.status_code == 400  # a reason is needed
    r = await client.post(
        f"/api/v1/documents/{doc.id}/review",
        json={"decision": "reject", "reason": "Wrong consignee"},
        headers=ws.headers(),
    )
    assert r.json()["status"] == "rejected"
    ci = next(
        d
        for d in (await requirements(client, ws, sid))["documents"]
        if d["document_type_code"] == "CI"
    )
    assert ci["status"] == "missing"


async def test_waive_and_unwaive(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    r = await client.post(
        f"{URL}/{sid}/requirements/ci/waive", json={"reason": "  "}, headers=ws.headers()
    )
    assert r.status_code == 400
    r = await client.post(
        f"{URL}/{sid}/requirements/CI/waive",
        json={"reason": "Buyer takes the invoice by courier"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    ci = next(d for d in r.json()["documents"] if d["document_type_code"] == "CI")
    assert (ci["status"], ci["waived_reason"]) == ("waived", "Buyer takes the invoice by courier")
    assert ci["waived_by"] is not None
    assert "CI" not in r.json()["outstanding_for_customs"]

    r = await client.delete(f"{URL}/{sid}/requirements/CI/waive", headers=ws.headers())
    ci = next(d for d in r.json()["documents"] if d["document_type_code"] == "CI")
    assert (ci["status"], ci["waived_reason"]) == ("missing", None)

    r = await client.post(
        f"{URL}/{sid}/requirements/NOPE/waive", json={"reason": "x"}, headers=ws.headers()
    )
    assert r.status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(
        f"{URL}/{sid}/requirements/CI/waive", json={"reason": "x"}, headers=viewer
    )
    assert r.status_code == 403


async def test_refresh_and_requirements_of_unknown_or_foreign_shipments(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    r = await client.post(f"{URL}/{s['id']}/requirements/refresh", headers=ws.headers())
    assert r.status_code == 200
    assert (
        await client.get(f"{URL}/{uuid.uuid4()}/requirements", headers=ws.headers())
    ).status_code == 404
    r = await client.get(f"{URL}/{s['id']}/requirements", headers=other_ws.headers())
    assert r.status_code == 404


async def test_customs_filing_waits_for_mandatory_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    await add_line(client, ws, sid)
    booking = await add_booking(client, ws, sid)
    r = await client.post(
        f"{URL}/{sid}/bookings/{booking['id']}/confirm",
        json={"booking_number": "SYN-REQ-1"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert (await transition(client, ws, sid, "documents", "in_progress")).status_code == 200
    r = await transition(client, ws, sid, "regulatory", "filed")
    assert r.status_code == 409
    details = r.json()["details"]
    assert details["code"] == "guard_failed"
    assert {m.split(":", 1)[1] for m in details["missing"]} == set(
        (await requirements(client, ws, sid))["outstanding_for_customs"]
    )
    assert "approved or waived" in r.json()["detail"]
    await waive_all(client, ws, sid)
    assert (await transition(client, ws, sid, "regulatory", "filed")).status_code == 200


async def test_reviewing_documents_moves_the_documents_track(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Uploading a required document starts the documents track, and approving or waiving the
    last mandatory one approves it, without any other shipment change (ADR 0071)."""
    from tests.synthetic_documents import pdf

    s = await make_shipment(client, ws)
    sid = s["id"]
    r = await client.post(
        "/api/v1/documents",
        files={"file": ("ci.pdf", pdf([("Commercial invoice",)]), "application/pdf")},
        data={"document_type_code": "CI", "shipment_id": sid},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    doc_id = r.json()["document"]["id"]
    d = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert d["tracks"]["documents"]["state"] == "in_progress"
    history = (await client.get(f"{URL}/{sid}/track-changes", headers=ws.headers())).json()
    assert history["items"][0]["evidence"] == ["documents_started"]
    assert history["items"][0]["proposal"] == "tracks_refresh"

    waivers = [
        x["document_type_code"]
        for x in (await requirements(client, ws, sid))["documents"]
        if x["level"] == "mandatory" and x["document_type_code"] != "CI"
    ]
    for code in waivers:
        w = await client.post(
            f"{URL}/{sid}/requirements/{code}/waive",
            json={"reason": "Synthetic"},
            headers=ws.headers(),
        )
        assert w.status_code == 200, w.text
    assert (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()["tracks"]["documents"][
        "state"
    ] == "in_progress"
    r = await client.post(
        f"/api/v1/documents/{doc_id}/review", json={"decision": "approve"}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    d = (await client.get(f"{URL}/{sid}", headers=ws.headers())).json()
    assert d["tracks"]["documents"]["state"] == "approved"


# ---------------------------------------------------------------- ports


@pytest.mark.parametrize("field", ["pol", "pod"])
async def test_unknown_ports_are_422(client: httpx.AsyncClient, ws: Workspace, field: str) -> None:
    customer = await make_party(client, ws)

    r = await client.post(
        URL, json=shipment_body(customer, **{field: "INZZ9"}), headers=ws.headers()
    )
    assert r.status_code == 422
    assert r.json()["details"] == {"code": "port_unknown", "unlocode": "INZZ9"}
    s = await make_shipment(client, ws, customer)
    r = await client.patch(
        f"{URL}/{s['id']}",
        json={field: "INZZ9"},
        headers={**ws.headers(), "If-Match": f'"{s["version"]}"'},
    )
    assert r.status_code == 422


async def test_known_ports_put_the_shipment_on_the_map(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await make_shipment(client, ws, pol="INNSA", pod="USNYC")
    lanes = (await client.get(f"{URL}/map", headers=ws.headers())).json()["lanes"]
    lane = next(x for x in lanes if x["pod"]["unlocode"] == "USNYC")
    assert lane["pol"]["latitude"] is not None
    assert lane["pod"]["longitude"] is not None


async def test_links_to_unknown_orders_or_lcs_are_422(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    customer = await make_party(client, ws)

    for field, code in (("sales_order_id", "sales_order_not_found"), ("lc_id", "lc_not_found")):
        r = await client.post(
            URL, json=shipment_body(customer, **{field: str(uuid.uuid4())}), headers=ws.headers()
        )
        assert r.status_code == 422, field
        assert r.json()["details"]["code"] == code


# ---------------------------------------------------------------- from a sales order


async def confirmed_order(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    m = await master(client, ws)
    q = await sent_quotation(
        client,
        ws,
        m.customer,
        [line(m.acetone, qty="16000", price="1.2500"), line(m.toluene, qty="2000", price="0.9000")],
        incoterm="CIF",
        incoterm_place="Hamburg",
        freight_amount="1500.00",
        insurance_amount="120.00",
    )
    r = await client.post(
        f"{QT}/{q['id']}/accept", json={"payment_method": "lc_sight"}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    so = r.json()["sales_order"]
    so_url = f"/api/v1/orders/sales-orders/{so['id']}"
    r = await client.post(f"{so_url}/transitions", json={"to": "confirmed"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    return so["id"], m.customer


async def test_shipment_from_a_confirmed_sales_order(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    so_id, customer = await confirmed_order(client, ws)
    r = await client.post(
        f"/api/v1/sales-orders/{so_id}/shipments",
        json={"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN"},
        headers={**ws.headers(), "Idempotency-Key": "ship-1"},
    )
    assert r.status_code == 201, r.text
    s = r.json()
    assert (s["sales_order_id"], s["customer_id"], s["destination_country"]) == (
        so_id,
        customer,
        "DE",
    )
    assert (s["incoterm"], s["incoterm_place"], s["payment_method"]) == (
        "CIF",
        "Hamburg",
        "lc_sight",
    )
    assert (s["value_currency"], s["value_amount"]) == ("USD", "21800.0000")
    lines = (await client.get(f"{URL}/{s['id']}/lines", headers=ws.headers())).json()
    assert [ln["quantity"] for ln in lines] == ["16000.0000", "2000.0000"]
    assert all(ln["sales_order_line_id"] for ln in lines)
    assert codes(await requirements(client, ws, s["id"]))
    again = await client.post(
        f"/api/v1/sales-orders/{so_id}/shipments",
        json={"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN"},
        headers={**ws.headers(), "Idempotency-Key": "ship-1"},
    )
    assert again.json()["id"] == s["id"]


async def test_draft_or_unknown_orders_cannot_be_shipped(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft = await new_sales_order(client, ws)
    r = await client.post(f"/api/v1/sales-orders/{draft}/shipments", json={}, headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "sales_order_not_confirmed"
    r = await client.post(
        f"/api/v1/sales-orders/{uuid.uuid4()}/shipments", json={}, headers=ws.headers()
    )
    assert r.status_code == 404
