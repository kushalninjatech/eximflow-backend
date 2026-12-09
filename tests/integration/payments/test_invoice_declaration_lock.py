"""The declaration lock (#650, ADR 0102 "Declaration lock"): once a shipment's export declaration
is filed (India: the shipping bill), its draft export commercial invoice can't be edited or
finalised under a new date, and its generated CI can't be revised, unless the change cites an
amendment recorded on that declaration since the record last changed (once per amendment)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_pdf, get_queue, get_upload_scanner
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.constants import Role
from tests.integration.compose.support import generate, world
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import event, match, sb_body, sb_date
from tests.integration.payments.money_support import finalize, get, rows
from tests.integration.payments.support import (
    API,
    INVOICES,
    customer,
    if_match,
    invoice,
    ok,
    sales_order,
    shipment,
)

DECLARATIONS = f"{API}/customs-declarations"
DOCS = f"{API}/documents"


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    """Generated documents need fake storage, queue, scanner and the HTML-only PDF renderer."""
    storage, queue, pdf = FakeStorage(), FakeTaskQueue(), HtmlOnlyRenderer()
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: pdf
    return app


# ---------------------------------------------------------------- helpers


async def _draft_on_shipment(
    client: httpx.AsyncClient, ws: Workspace, *, buyer: str = "DE", **ship: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A draft export commercial invoice of a shipment."""
    cust = await customer(client, ws, country=buyer)
    so = await sales_order(client, ws, cust)
    s = await shipment(client, ws, cust, so["id"], **ship)
    draft = await invoice(client, ws, so["id"], draft=True, shipment_id=s["id"])
    assert (draft["status"], draft["kind"], draft["trade_direction"]) == (
        "draft",
        "commercial",
        "export",
    )
    return draft, s


async def _sb(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, **overrides: Any
) -> dict[str, Any]:
    return ok(
        await client.post(
            DECLARATIONS, json=sb_body(shipment_id, **overrides), headers=ws.headers()
        ),
        201,
    )


async def _amend(
    client: httpx.AsyncClient, ws: Workspace, declaration_id: str, kind: str = "amendment"
) -> str:
    ref = f"AMD-{uuid.uuid4().hex[:6]}" if kind != "egm" else "EGM-1"
    r = await event(client, ws, declaration_id, kind, ref=ref)
    assert r.status_code == 201, r.text
    body = r.json()
    # The event resource, or the declaration with its events: take the newest of this kind.
    if "events" in body:
        mine = [e["id"] for e in body["events"] if e["kind"] == kind]
        return str(max(mine))  # UUIDv7: the newest
    return str(body["id"])


async def _patch(
    client: httpx.AsyncClient,
    ws: Workspace,
    inv: dict[str, Any],
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.patch(
        f"{INVOICES}/{inv['id']}",
        json=body,
        headers=if_match(headers or ws.headers(), inv["version"]),
    )


def _code(r: httpx.Response) -> str | None:
    details = r.json().get("details") or {}
    value = details.get("code")
    return str(value) if value is not None else None


async def _invoice(client: httpx.AsyncClient, ws: Workspace, invoice_id: str) -> dict[str, Any]:
    return await get(client, f"{INVOICES}/{invoice_id}", ws.headers())


# ---------------------------------------------------------------- AC1


async def test_ac1_filing_locks_the_draft_invoice(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft, s = await _draft_on_shipment(client, ws)
    # A draft shipping bill (no number yet) doesn't lock.
    sb = await _sb(client, ws, s["id"], number=None, declaration_date=None)
    assert sb["status"] == "draft"
    before = ok(await _patch(client, ws, draft, {"buyer_reference": "Before filing"}))
    assert before["buyer_reference"] == "Before filing"
    assert before["declaration_lock"] is None

    number = f"{uuid.uuid4().int % 10_000_000:07d}"
    filed = ok(
        await client.patch(
            f"{DECLARATIONS}/{sb['id']}",
            json={"number": number, "declaration_date": sb_date().isoformat()},
            headers={**ws.headers(), **match(sb["version"])},
        )
    )
    assert filed["status"] == "filed"

    r = await _patch(client, ws, before, {"buyer_reference": "After filing", "amount": "100.00"})
    assert r.status_code == 409, r.text
    problem = r.json()
    assert problem["details"] == {
        "code": "invoice_locked_by_declaration",
        "declaration_id": sb["id"],
        "declaration_number": number,
    }
    assert number in problem["detail"]
    after = await _invoice(client, ws, draft["id"])
    assert (after["buyer_reference"], after["total_amount"], after["version"]) == (
        "Before filing",
        before["total_amount"],
        before["version"],
    )
    assert after["declaration_lock"] == {
        "declaration_id": sb["id"],
        "number": number,
        "type_code": "SHIPPING_BILL",
        "status": "filed",
        "href": f"/shipments/{s['id']}/customs",
    }


# ---------------------------------------------------------------- AC2


async def test_ac2_finalise_date_and_ci_revision(client: httpx.AsyncClient, ws: Workspace) -> None:
    # Finalise: with the drafted date (or none) it goes through; a new date is refused.
    draft, s = await _draft_on_shipment(client, ws)
    sb = await _sb(client, ws, s["id"])
    other = draft["issue_date"][:8] + ("01" if draft["issue_date"][8:] != "01" else "02")
    r = await client.post(
        f"{INVOICES}/{draft['id']}/finalize",
        json={"issue_date": other},
        headers=if_match(ws.headers(), draft["version"]),
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "invoice_locked_by_declaration"
    assert r.json()["details"]["declaration_id"] == sb["id"]
    issued = await finalize(client, ws, draft, {"issue_date": draft["issue_date"]})
    assert issued["status"] == "open"
    assert issued["issue_date"] == draft["issue_date"]
    assert issued["declaration_lock"]["declaration_id"] == sb["id"]  # shown on issued ones too

    draft2, s2 = await _draft_on_shipment(client, ws)
    await _sb(client, ws, s2["id"])
    assert (await finalize(client, ws, draft2))["status"] == "open"  # no date: allowed

    # The CI of a locked shipment can't be revised; its packing list still can.
    w = await world(client, ws)
    sid = w.shipment["id"]
    ci = await generate(client, ws, "CI", shipment_id=sid)
    pl = await generate(client, ws, "PL", shipment_id=sid)
    for gen in (ci, pl):
        done = await client.post(f"{DOCS}/{gen['document_id']}/finalize", headers=ws.headers())
        assert done.status_code == 200, done.text
    wsb = await _sb(client, ws, sid)
    r = await client.post(
        f"{DOCS}/{ci['document_id']}/revise", json={"reason": "Buyer PO"}, headers=ws.headers()
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"] == {
        "code": "document_locked_by_declaration",
        "declaration_id": wsb["id"],
        "declaration_number": wsb["number"],
    }
    r = await client.post(
        f"{DOCS}/{pl['document_id']}/revise", json={"reason": "Marks"}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text


# ---------------------------------------------------------------- AC3


async def test_ac3_amendment_unlocks_one_edit(client: httpx.AsyncClient, ws: Workspace) -> None:
    draft, s = await _draft_on_shipment(client, ws)
    sb = await _sb(client, ws, s["id"])
    leo = await _amend(client, ws, sb["id"], "leo")
    # An amendment of another declaration (another shipment's shipping bill).
    _, other_ship = await _draft_on_shipment(client, ws)
    other_sb = await _sb(client, ws, other_ship["id"])
    foreign = await _amend(client, ws, other_sb["id"])
    amendment = await _amend(client, ws, sb["id"])

    for bad in (leo, foreign, str(uuid.uuid4())):
        r = await _patch(
            client, ws, draft, {"buyer_reference": "x", "declaration_amendment_event_id": bad}
        )
        assert r.status_code == 422, r.text
        assert r.json()["details"] == {
            "code": "declaration_amendment_invalid",
            "field": "declaration_amendment_event_id",
        }

    changed = ok(
        await _patch(
            client,
            ws,
            draft,
            {"buyer_reference": "Per SB amendment", "declaration_amendment_event_id": amendment},
        )
    )
    assert changed["buyer_reference"] == "Per SB amendment"
    assert changed["version"] == draft["version"] + 1
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id AND action = 'update'",
        id=draft["id"],
    )
    assert any(
        (a[0] or {}).get("declaration_amendment_event_id") == {"from": None, "to": amendment}
        for a in audit
    )
    events = await rows(
        ws,
        "SELECT payload FROM domain_events WHERE subject_id = :id AND type = 'invoice.updated'",
        id=draft["id"],
    )
    assert [e[0].get("declaration_amendment_event_id") for e in events] == [amendment]

    # The same amendment twice: refused; a new one allows the next round.
    again = await _patch(
        client,
        ws,
        changed,
        {"buyer_reference": "Again", "declaration_amendment_event_id": amendment},
    )
    assert again.status_code == 422, again.text
    assert _code(again) == "declaration_amendment_invalid"
    second = await _amend(client, ws, sb["id"])
    assert (
        ok(
            await _patch(
                client,
                ws,
                changed,
                {"buyer_reference": "Again", "declaration_amendment_event_id": second},
            )
        )["buyer_reference"]
        == "Again"
    )

    # Same for the CI revise.
    w = await world(client, ws)
    sid = w.shipment["id"]
    ci = await generate(client, ws, "CI", shipment_id=sid)
    assert (
        await client.post(f"{DOCS}/{ci['document_id']}/finalize", headers=ws.headers())
    ).status_code == 200
    wsb = await _sb(client, ws, sid)
    wleo = await _amend(client, ws, wsb["id"], "leo")
    wamend = await _amend(client, ws, wsb["id"])
    for bad in (wleo, foreign, str(uuid.uuid4())):
        r = await client.post(
            f"{DOCS}/{ci['document_id']}/revise",
            json={"reason": "SB amended", "declaration_amendment_event_id": bad},
            headers=ws.headers(),
        )
        assert r.status_code == 422, r.text
        assert _code(r) == "declaration_amendment_invalid"
    r = await client.post(
        f"{DOCS}/{ci['document_id']}/revise",
        json={"reason": "SB amended", "declaration_amendment_event_id": wamend},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    revised = r.json()
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id",
        id=revised["generated_document"]["id"],
    )
    assert any(
        (a[0] or {}).get("declaration_amendment_event_id") == {"from": None, "to": wamend}
        for a in audit
    )
    v2 = revised["document"]["id"]
    assert (await client.post(f"{DOCS}/{v2}/finalize", headers=ws.headers())).status_code == 200
    twice = await client.post(
        f"{DOCS}/{v2}/revise",
        json={"reason": "Again", "declaration_amendment_event_id": wamend},
        headers=ws.headers(),
    )
    assert twice.status_code == 422, twice.text
    assert _code(twice) == "declaration_amendment_invalid"


async def test_ac3_finalise_with_a_new_date_cites_an_amendment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    draft, s = await _draft_on_shipment(client, ws)
    sb = await _sb(client, ws, s["id"])
    amendment = await _amend(client, ws, sb["id"])
    other = draft["issue_date"][:8] + ("01" if draft["issue_date"][8:] != "01" else "02")
    issued = await finalize(
        client,
        ws,
        draft,
        {"issue_date": other, "declaration_amendment_event_id": amendment},
    )
    assert (issued["status"], issued["issue_date"]) == ("open", other)
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id AND action = 'update'",
        id=draft["id"],
    )
    assert any(
        (a[0] or {}).get("declaration_amendment_event_id") == {"from": None, "to": amendment}
        for a in audit
    )
    events = await rows(
        ws,
        "SELECT payload FROM domain_events WHERE subject_id = :id AND type = 'invoice.issued'",
        id=draft["id"],
    )
    assert [e[0].get("declaration_amendment_event_id") for e in events] == [amendment]


async def test_ac3_moving_a_draft_onto_a_locked_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    locked = await shipment(client, ws, cust, so["id"])
    sb = await _sb(client, ws, locked["id"])
    draft = await invoice(client, ws, so["id"], draft=True)
    assert draft["shipment_id"] is None
    r = await _patch(client, ws, draft, {"shipment_id": locked["id"]})
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "invoice_locked_by_declaration"
    assert r.json()["details"]["declaration_id"] == sb["id"]
    amendment = await _amend(client, ws, sb["id"])
    moved = ok(
        await _patch(
            client,
            ws,
            draft,
            {"shipment_id": locked["id"], "declaration_amendment_event_id": amendment},
        )
    )
    assert moved["shipment_id"] == locked["id"]
    assert moved["declaration_lock"]["declaration_id"] == sb["id"]


# ---------------------------------------------------------------- AC4


async def test_ac4_cancelled_proforma_import_and_other_packs(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    # Cancelling the shipping bill lifts the lock.
    draft, s = await _draft_on_shipment(client, ws)
    sb = await _sb(client, ws, s["id"])
    assert (await _patch(client, ws, draft, {"buyer_reference": "x"})).status_code == 409
    ok(
        await client.post(
            f"{DECLARATIONS}/{sb['id']}/transitions",
            json={"to": "cancelled", "reason": "Filed against the wrong invoice"},
            headers={**ws.headers(), **match(sb["version"])},
        )
    )
    unlocked = ok(await _patch(client, ws, draft, {"buyer_reference": "After cancelling"}))
    assert unlocked["declaration_lock"] is None
    # A cited id on an unlocked invoice is accepted and ignored.
    ignored = ok(
        await _patch(
            client,
            ws,
            unlocked,
            {"buyer_reference": "Ignored id", "declaration_amendment_event_id": str(uuid.uuid4())},
        )
    )
    assert ignored["buyer_reference"] == "Ignored id"

    # A proforma invoice of a locked shipment is never locked.
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    proforma = await invoice(
        client, ws, so["id"], draft=True, kind="proforma", shipment_id=ship["id"]
    )
    commercial = await invoice(
        client, ws, so["id"], draft=True, shipment_id=ship["id"], amount="6000.00"
    )
    await _sb(client, ws, ship["id"])
    assert proforma["kind"] == "proforma"
    assert (
        ok(await _patch(client, ws, proforma, {"buyer_reference": "Proforma"}))["declaration_lock"]
        is None
    )
    assert (await _patch(client, ws, commercial, {"buyer_reference": "x"})).status_code == 409

    # An invoice with no shipment is never locked.
    loose = await invoice(client, ws, so["id"], draft=True, amount="6000.00")
    assert loose["shipment_id"] is None
    assert (
        ok(await _patch(client, ws, loose, {"buyer_reference": "Loose"}))["buyer_reference"]
        == "Loose"
    )

    # An import invoice: stored as such, it isn't an export commercial invoice (the lock reads
    # the invoice's own direction, so it stays editable).
    imp_draft, imp_ship = await _draft_on_shipment(client, ws)
    await _sb(client, ws, imp_ship["id"])
    await rows(
        ws,
        "UPDATE invoices SET trade_direction = 'import' WHERE id = :id RETURNING id",
        id=imp_draft["id"],
    )
    imported = ok(await _patch(client, ws, imp_draft, {"buyer_reference": "Import"}))
    assert (imported["trade_direction"], imported["declaration_lock"]) == ("import", None)

    # A DE workspace: its export declaration's schema doesn't lock the invoice.
    de_draft, de_ship = await _draft_on_shipment(
        client, other_ws, buyer="US", origin_country="DE", destination_country="US"
    )
    mrn = f"26DE{uuid.uuid4().int % 10**12:012d}E8"
    de = ok(
        await client.post(
            DECLARATIONS,
            json={
                "shipment_id": de_ship["id"],
                "type_code": "EXPORT_DECLARATION",
                "number": mrn,
                "declaration_date": sb_date().isoformat(),
                "customs_office": "DE004851",
                "currency": "USD",
                "value": "12450.00",
                "exchange_rate": "0.92",
                "lines": [
                    {
                        "description": "Acetone 99.5% min, 160 kg drums",
                        "tariff_code": "29141100",
                        "quantity": "1000",
                        "quantity_unit": "KGM",
                        "value": "12450.00",
                    }
                ],
            },
            headers=other_ws.headers(),
        ),
        201,
    )
    assert de["status"] == "filed"
    de_changed = ok(await _patch(client, other_ws, de_draft, {"buyer_reference": "Not locked"}))
    assert (de_changed["buyer_reference"], de_changed["declaration_lock"]) == ("Not locked", None)


# ---------------------------------------------------------------- AC5


async def test_ac5_tenant_and_permission(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    draft, s = await _draft_on_shipment(client, ws)
    await _sb(client, ws, s["id"])
    tenant_b = await make_workspace()  # another Indian workspace
    # Tenant B can't see tenant A's invoice.
    r = await _patch(client, tenant_b, draft, {"buyer_reference": "x"})
    assert r.status_code == 404, r.text
    # An amendment that exists only in tenant B is "invalid" for tenant A.
    _, b_ship = await _draft_on_shipment(client, tenant_b)
    b_sb = await _sb(client, tenant_b, b_ship["id"])
    theirs = await _amend(client, tenant_b, b_sb["id"])
    r = await _patch(
        client, ws, draft, {"buyer_reference": "x", "declaration_amendment_event_id": theirs}
    )
    assert r.status_code == 422, r.text
    assert _code(r) == "declaration_amendment_invalid"
    # Without finance:write: 403, unchanged.
    sales = await ws.add_member(Role.SALES)
    r = await _patch(client, ws, draft, {"buyer_reference": "x"}, headers=sales)
    assert r.status_code == 403, r.text
    after = await _invoice(client, ws, draft["id"])
    assert (after["version"], after["buyer_reference"]) == (
        draft["version"],
        draft["buyer_reference"],
    )
