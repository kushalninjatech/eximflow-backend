"""C4 exit (SCOPE_OF_WORK §8): "SB and LEO recorded; an LC presentation tracked to acceptance" —
by hand, with every AI feature off, over HTTP.

shipment → customs job → checklist v1 returned with corrections → v2 approved → shipping bill
recorded (IN pack validation; an invalid one refused) → LEO and EGM → regulatory track cleared;
LC created by hand → linked to the sales order and the shipment → scrutiny recorded → bank
submission under the LC → discrepancy recorded → resolved → accepted with maturity → utilisation
shows the drawing and the balance.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    API,
    BS_URL,
    LC_URL,
    add_checklist,
    bank,
    broker,
    lc_body,
    make_party,
    make_shipment,
    match,
    ok,
    sb_body,
    sb_date,
    shipment_states,
    today,
    upload,
    waive_all,
)
from tests.integration.links_support import new_sales_order
from tests.integration.records.conftest import ctx_for

pytestmark = pytest.mark.asyncio


async def _ai_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False


async def test_c4_customs_and_lc_presentation_by_hand(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _ai_off(client, ws)
    h = ws.headers()

    # ---- the shipment, its documents and the customs broker's job
    buyer = await make_party(client, ws, name="Synthetic Buyer GmbH", country="DE")
    so = str(await new_sales_order(client, ws))
    shipment = await make_shipment(client, ws, buyer)
    sid = shipment["id"]
    await waive_all(client, ws, sid)  # pre-shipment documents settled by hand
    invoice = await upload(client, ws, sid, text="Commercial invoice INV/26-27/0042")
    cha = await broker(client, ws, "Synthetic Customs Brokers LLP")
    job = await ok(
        await client.put(
            f"{API}/shipments/{sid}/customs-job",
            json={
                "broker_id": cha,
                "broker_job_ref": "CHA-JOB-0042",
                "documents_sent": [{"document_id": invoice["id"], "sent_on": str(sb_date())}],
                "charges": [{"description": "Agency", "currency": "INR", "amount": "3500"}],
            },
            headers={**h, **match(0)},
        )
    )
    assert job["broker_name"] == "Synthetic Customs Brokers LLP"

    v1 = await ok(await add_checklist(client, ws, sid, "Checklist v1: FOB 44000"), 201)
    returned = await ok(
        await client.post(
            f"{API}/shipments/{sid}/customs-job/checklists/{v1['version_no']}/decision",
            json={
                "decision": "return",
                "corrections": [
                    {"field": "FOB value", "found": "44000.00", "expected": "45000.50"},
                    {"field": "RoDTEP", "note": "Claim RoDTEP on item 1"},
                ],
            },
            headers=h,
        )
    )
    assert returned["status"] == "returned"
    v2 = await ok(await add_checklist(client, ws, sid, "Checklist v2: FOB 45000.50"), 201)
    approved = await ok(
        await client.post(
            f"{API}/shipments/{sid}/customs-job/checklists/{v2['version_no']}/decision",
            json={"decision": "approve"},
            headers=h,
        )
    )
    assert approved["status"] == "approved"

    # ---- the shipping bill: the IN pack refuses an invalid one, records the valid one
    invalid = await client.post(
        f"{API}/customs-declarations",
        json=sb_body(sid, data={"sb_type": "drawback", "igst_status": "lut"}),
        headers=h,
    )
    assert invalid.status_code == 422
    assert {i["code"] for i in invalid.json()["details"]["issues"]} == {"lut_arn_required"}
    sb = await ok(
        await client.post(f"{API}/customs-declarations", json=sb_body(sid), headers=h), 201
    )
    assert sb["status"] == "filed"
    assert sb["base_value"] == "3784542.0500"
    assert (await shipment_states(client, ws, sid))["regulatory"] == "filed"

    leo = await ok(
        await client.post(
            f"{API}/customs-declarations/{sb['id']}/events",
            json={"kind": "leo", "date": str(sb_date() + timedelta(days=1))},
            headers=h,
        ),
        201,
    )
    assert leo["status"] == "cleared"
    assert (await shipment_states(client, ws, sid))["regulatory"] == "cleared"
    egm = await ok(
        await client.post(
            f"{API}/customs-declarations/{sb['id']}/events",
            json={"kind": "egm", "date": str(sb_date() + timedelta(days=2)), "ref": "EGM-5521"},
            headers=h,
        ),
        201,
    )
    assert egm["status"] == "completed"
    assert egm["facts"]["egm_filed"] is True
    register = await ok(
        await client.get(f"{API}/customs-declarations", params={"shipment_id": sid}, headers=h)
    )
    assert [d["exit_ref"] for d in register["items"]] == ["EGM-5521"]
    job = await ok(await client.get(f"{API}/shipments/{sid}/customs-job", headers=h))
    assert job["checklist_status"] == "approved"
    assert [d["status"] for d in job["declarations"]] == ["completed"]

    # ---- the LC by hand, linked, scrutinised
    lc = await ok(
        await client.post(LC_URL, json=lc_body(draft_terms="60 DAYS SIGHT"), headers=h), 201
    )
    assert lc["source"] == "manual"
    for subject_type, subject_id in (("sales_order", so), ("shipment", sid)):
        await ok(
            await client.post(
                f"{LC_URL}/{lc['id']}/links",
                json={"subject_type": subject_type, "subject_id": subject_id},
                headers=h,
            ),
            201,
        )
    scrutiny = await ok(await client.get(f"{LC_URL}/{lc['id']}/scrutiny", headers=h))
    decisions: list[dict[str, Any]] = []
    for item in scrutiny["items"]:
        if "soft_clause" in item["flags"] or item["clause_key"] == "46A.3":
            decisions.append(
                {
                    "clause_key": item["clause_key"],
                    "decision": "amend",
                    "proposed_text": "INSPECTION CERTIFICATE BY AN INDEPENDENT SURVEYOR",
                }
            )
        elif item["flags"]:
            decisions.append(
                {
                    "clause_key": item["clause_key"],
                    "decision": "accept_risk",
                    "comment": "Checked with the carrier",
                }
            )
        else:
            decisions.append({"clause_key": item["clause_key"], "decision": "ok"})
    saved = await ok(
        await client.put(
            f"{LC_URL}/{lc['id']}/scrutiny",
            json={"items": decisions},
            headers={**h, **match(scrutiny["version"])},
        )
    )
    assert saved["complete"] is True
    assert saved["summary"]["amend"] >= 1

    # ---- the presentation under the LC: submitted, a discrepancy resolved, accepted
    bank_id = await bank(client, ws, "Synthetic Trade Bank, Mumbai")
    sub = await ok(
        await client.post(
            BS_URL,
            json={
                "route": "lc",
                "lc_id": lc["id"],
                "bank_id": bank_id,
                "drawee_id": buyer,
                "currency": "USD",
                "amount": "45000.50",
                "tenor_days": 60,
                "tenor_text": "60 days sight",
                "shipment_ids": [sid],
                "documents": [{"document_id": invoice["id"], "originals": 3}],
            },
            headers={**h, "Idempotency-Key": f"bs-{sid}"},
        ),
        201,
    )
    sub = await ok(
        await client.post(
            f"{BS_URL}/{sub['id']}/transitions",
            json={"to": "submitted", "date": str(today()), "reference": "FBN0099887"},
            headers={**h, **match(sub["version"])},
        )
    )
    assert sub["status"] == "submitted"
    disc = await ok(
        await client.post(
            f"{BS_URL}/{sub['id']}/discrepancies",
            json={
                "raised_on": str(today()),
                "description": "Invoice doesn't show the LC number",
                "document_type_code": "CI",
            },
            headers=h,
        ),
        201,
    )
    acceptance = {
        "date": str(today()),
        "maturity": str(today() + timedelta(days=60)),
        "ref": "ACC-SYN-1",
    }
    blocked = await client.post(
        f"{BS_URL}/{sub['id']}/acceptance", json=acceptance, headers={**h, **match(sub["version"])}
    )
    assert blocked.status_code == 409
    resolved = await ok(
        await client.patch(
            f"{BS_URL}/{sub['id']}/discrepancies/{disc['id']}",
            json={"status": "waived", "resolution_note": "Applicant waived the discrepancy"},
            headers={**h, **match(disc["version"])},
        )
    )
    assert resolved["status"] == "waived"
    accepted = await ok(
        await client.post(
            f"{BS_URL}/{sub['id']}/acceptance",
            json=acceptance,
            headers={**h, **match(sub["version"])},
        )
    )
    assert accepted["status"] == "accepted"
    assert accepted["maturity_date"] == str(today() + timedelta(days=60))
    assert accepted["days_to_maturity"] == 60

    # ---- utilisation: the drawing and what is left within the tolerance
    u = await ok(await client.get(f"{LC_URL}/{lc['id']}/utilisation", headers=h))
    assert [(d["ref"], d["status"], d["amount"]) for d in u["drawings"]] == [
        (sub["ref"], "accepted", "45000.5000")
    ]
    assert u["drawn_amount"] == "45000.5000"
    assert u["maximum_amount"] == "105000.0000"
    assert u["balance"] == "59999.5000"
    assert {link["subject_type"] for link in u["links"]} == {"sales_order", "shipment"}

    # ---- nothing called a model
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        runs = (await s.execute(text("SELECT count(*) FROM ai_runs"))).scalar_one()
    assert runs == 0
