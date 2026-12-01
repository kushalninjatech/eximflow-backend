"""Realisation (IN: payment → FIRA → e-BRC) and incentive claims through country packs; a country
without programmes. Filing data is drafted, never filed; broker corrections go to Approvals."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.payments.support import (
    API,
    INCENTIVES,
    NOW,
    PAYMENTS,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    party,
    payment,
    post,
    sales_order,
    shipment,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _action_types(ws: Workspace) -> list[str]:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        rows = await s.execute(text("SELECT action_type FROM approvals ORDER BY created_at"))
        return list(rows.scalars())


async def _paid_shipment(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    p = await payment(client, ws, "12405.00", bank_reference="FT-REAL-1")
    result = await post(
        client,
        f"{PAYMENTS}/{p['id']}/allocate",
        {"lines": [{"invoice_id": inv["id"], "amount": "12405.00", "bank_charges": "45.00"}]},
        ws.headers(),
        200,
    )
    return {"customer": cust, "shipment": ship, "invoice": inv, "result": result}


async def test_realisation_flow_drafts_ebrc_and_files_nothing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _paid_shipment(client, ws)
    (record_id,) = made["result"]["realisation_ids"]
    page = ok(await client.get(REALISATION, headers=ws.headers()))
    (rec,) = page["items"]
    assert rec["id"] == record_id
    assert rec["pack_code"] == "IN"
    assert rec["current_stage"] == "payment_received"
    assert rec["next_stage"] == "bank_advice"
    assert rec["amount"] == "12405.0000"
    assert rec["deadline"] == "2027-09-01"
    assert [s["code"] for s in rec["stages"]] == [
        "payment_received",
        "bank_advice",
        "ebrc_filed",
        "ebrc_issued",
    ]
    assert rec["stages"][0]["done"] is True
    assert rec["stages"][0]["reference"] == "FT-REAL-1"
    assert rec["filing_draft"] is None
    url = f"{REALISATION}/{record_id}/stages"

    r = await client.post(url, json={"stage": "ebrc_filed"}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"] == {"code": "stage_out_of_order", "expected": "bank_advice"}
    r = await client.post(url, json={"stage": "payment_received"}, headers=ws.headers())
    assert r.json()["details"]["code"] == "stage_automatic"
    r = await client.post(url, json={"stage": "made_up"}, headers=ws.headers())
    assert r.status_code == 422

    rec = ok(
        await client.post(
            url,
            json={
                "stage": "bank_advice",
                "reference": "FIRA-SYN-001",
                "declaration_ref": "SB-1234567",
                "declaration_date": "2026-11-20",
            },
            headers=if_match(ws.headers(), 1),
        )
    )
    draft = rec["filing_draft"]
    assert rec["filing_name"] == "e-BRC"
    assert draft["fira_number"] == "FIRA-SYN-001"
    assert draft["shipping_bill_number"] == "SB-1234567"
    assert draft["realised_value"] == "12405.0000"
    assert draft["invoice_number"] == made["invoice"]["ref"]
    stale = await client.post(url, json={"stage": "ebrc_filed"}, headers=if_match(ws.headers(), 1))
    assert stale.status_code == 412
    await post(client, url, {"stage": "ebrc_filed", "reference": "BANK-FILE-9"}, ws.headers(), 200)
    done = await post(
        client, url, {"stage": "ebrc_issued", "reference": "EBRC-77"}, ws.headers(), 200
    )
    assert done["status"] == "complete"
    assert done["next_stage"] is None
    r = await client.post(url, json={"stage": "ebrc_issued"}, headers=ws.headers())
    assert r.status_code == 409
    # Nothing was filed or proposed to a government system.
    assert "government_filing" not in await _action_types(ws)
    complete = ok(
        await client.get(REALISATION, params={"status": "complete"}, headers=ws.headers())
    )
    assert [i["id"] for i in complete["items"]] == [record_id]
    r = await client.post(
        f"{REALISATION}/00000000-0000-0000-0000-000000000000/stages",
        json={"stage": "bank_advice"},
        headers=ws.headers(),
    )
    assert r.status_code == 404


async def test_no_realisation_for_a_country_without_a_scheme(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    made = await _paid_shipment(client, de)
    assert made["result"]["realisation_ids"] == []
    assert ok(await client.get(REALISATION, headers=de.headers()))["items"] == []


async def test_rodtep_blockers_draft_a_correction_to_the_broker(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _paid_shipment(client, ws)
    broker = await party(client, ws, "Shah & Co Synthetic CHA", ["customs_broker"], country="IN")
    body = {
        "shipment_id": made["shipment"]["id"],
        "programme_code": "rodtep",
        "declaration_ref": "SB-1234567",
        "declaration_date": "2026-11-20",
        "declaration_data": {"invoice_value": "12000.00", "invoice_currency": "USD"},
        "currency": "INR",
        "expected_amount": "18500.00",
        "broker_party_id": broker,
    }
    claim = await post(client, INCENTIVES, body, ws.headers())
    assert claim["programme_code"] == "RODTEP"
    assert claim["invoice_id"] == made["invoice"]["id"]
    assert claim["status"] == "blocked"
    assert {b["code"] for b in claim["blockers"]} == {
        "rodtep_declaration_missing",
        "value_mismatch",
    }
    assert all(b["action"] == "amend_declaration" for b in claim["blockers"])
    assert "rodtep_claimed" in claim["declaration_fields"]
    approval = ok(
        await client.get(f"{API}/approvals/{claim['amendment_approval_id']}", headers=ws.headers())
    )
    assert approval["action_type"] == "request_amendment"
    assert approval["automation"] == "collections"
    assert approval["status"] == "pending"
    assert approval["recipient"]["party_id"] == broker
    assert "SB-1234567" in approval["payload"]["subject"]
    assert "RoDTEP" in approval["payload"]["body"]
    assert "Nothing is filed" in approval["reasoning"]["if_approved"]

    r = await client.patch(
        f"{INCENTIVES}/{claim['id']}", json={"status": "claimed"}, headers=if_match(ws.headers(), 1)
    )
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "claim_blocked"
    fixed = ok(
        await client.patch(
            f"{INCENTIVES}/{claim['id']}",
            json={
                "declaration_data": {
                    "invoice_value": "12450.00",
                    "invoice_currency": "USD",
                    "rodtep_claimed": True,
                }
            },
            headers=if_match(ws.headers(), 1),
        )
    )
    assert fixed["status"] == "eligible"
    assert fixed["blockers"] == []
    claimed = ok(
        await client.patch(
            f"{INCENTIVES}/{claim['id']}",
            json={"status": "claimed", "claimed_amount": "18500.00"},
            headers=if_match(ws.headers(), fixed["version"]),
        )
    )
    assert claimed["status"] == "claimed"
    summary = ok(await client.get(f"{PAYMENTS}/summary", headers=ws.headers()))
    assert summary["incentives_due"] == [{"currency": "INR", "amount": "18500.0000", "count": 1}]
    assert "government_filing" not in await _action_types(ws)
    listed = ok(await client.get(INCENTIVES, params={"programme": "rodtep"}, headers=ws.headers()))
    assert [c["id"] for c in listed["items"]] == [claim["id"]]
    # The realisation record picks up the shipping bill from the claim.
    assert ok(await client.get(f"{INCENTIVES}/{claim['id']}", headers=ws.headers()))["version"] == 3


async def test_collections_off_shows_blockers_without_drafting_to_the_broker(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0080: with Collections off the blockers are still computed (pack rules) and shown,
    but no amendment request is drafted to the broker; a person contacts them."""
    made = await _paid_shipment(client, ws)
    broker = await party(client, ws, "Shah & Co Synthetic CHA", ["customs_broker"], country="IN")
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.COLLECTIONS)
    claim = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": made["shipment"]["id"],
            "programme_code": "rodtep",
            "declaration_ref": "SB-1234568",
            "declaration_date": "2026-11-20",
            "declaration_data": {"invoice_value": "12000.00", "invoice_currency": "USD"},
            "currency": "INR",
            "expected_amount": "18500.00",
            "broker_party_id": broker,
        },
        ws.headers(),
    )
    assert claim["status"] == "blocked"
    assert {b["code"] for b in claim["blockers"]} == {
        "rodtep_declaration_missing",
        "value_mismatch",
    }
    assert claim["amendment_approval_id"] is None
    assert "request_amendment" not in await _action_types(ws)


async def test_incentive_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _paid_shipment(client, ws)
    ship = made["shipment"]["id"]
    customer_id = made["customer"]
    base = {"shipment_id": ship, "programme_code": "IGST_REFUND"}
    cases: list[tuple[dict[str, Any], int]] = [
        ({**base, "programme_code": "NOPE"}, 422),
        ({**base, "broker_party_id": customer_id}, 422),
        ({**base, "expected_amount": "10"}, 422),
        ({**base, "declaration_data": {"nested": {"a": 1}}}, 422),
        ({**base, "declaration_data": {"invoice_value": 1.5}}, 422),
        ({**base, "shipment_id": "00000000-0000-0000-0000-000000000000"}, 404),
    ]
    for body, code in cases:
        r = await client.post(INCENTIVES, json=body, headers=ws.headers())
        assert r.status_code == code, (body, r.text)
    claim = await post(client, INCENTIVES, base, ws.headers())
    # No shipping bill yet: blocked, but no broker on file so nothing is drafted.
    assert [b["code"] for b in claim["blockers"]] == ["declaration_missing"]
    assert claim["amendment_approval_id"] is None
    dup = await client.post(INCENTIVES, json=base, headers=ws.headers())
    assert dup.status_code == 409
    r = await client.patch(f"{INCENTIVES}/{claim['id']}", json={}, headers=ws.headers())
    assert r.status_code == 428
    r = await client.patch(
        f"{INCENTIVES}/{claim['id']}",
        json={"status": "eligible"},
        headers=if_match(ws.headers(), 1),
    )
    assert r.status_code == 409
    egm = ok(
        await client.patch(
            f"{INCENTIVES}/{claim['id']}",
            json={"declaration_ref": "SB-7654321", "declaration_data": {"egm_filed": False}},
            headers=if_match(ws.headers(), 1),
        )
    )
    assert [b["code"] for b in egm["blockers"]] == ["egm_pending"]
    assert egm["blockers"][0]["action"] == "none"


async def test_country_without_programmes(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    br = await make_workspace(country="BR", currency="BRL", fiscal_year_start_month=1)
    cust = await customer(client, br)
    ship = await shipment(client, br, cust, None)
    r = await client.post(
        INCENTIVES,
        json={"shipment_id": ship["id"], "programme_code": "RODTEP"},
        headers=br.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "no_programmes"
