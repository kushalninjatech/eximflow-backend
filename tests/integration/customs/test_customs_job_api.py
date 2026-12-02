"""The customs broker's job and checklist review (CUS-02/03, ADR 0098), over HTTP."""

from __future__ import annotations

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import (
    API,
    add_checklist,
    broker,
    code,
    make_party,
    make_shipment,
    match,
    ok,
    today,
    upload,
)

pytestmark = pytest.mark.asyncio


def job_url(shipment_id: str) -> str:
    return f"{API}/shipments/{shipment_id}/customs-job"


async def test_job_is_empty_until_saved(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    r = await client.get(job_url(sid), headers=ws.headers())
    job = await ok(r)
    assert r.headers["ETag"] == 'W/"0"'
    assert job["exists"] is False
    assert job["version"] == 0
    assert job["checklists"] == []
    assert job["declarations"] == []


async def test_put_creates_then_updates_with_if_match(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    cha = await broker(client, ws)
    doc = await upload(client, ws, sid)
    body = {
        "broker_id": cha,
        "broker_job_ref": "JOB-77",
        "documents_sent": [{"document_id": doc["id"], "sent_on": today().isoformat()}],
        "charges": [
            {"description": "Agency", "currency": "INR", "amount": "3500", "tax_amount": "630"},
            {"description": "Transport", "currency": "INR", "amount": "1200.50"},
            {"description": "Courier", "currency": "USD", "amount": "40"},
        ],
        "notes": "Synthetic job",
    }
    assert (await client.put(job_url(sid), json=body, headers=ws.headers())).status_code == 428
    r = await client.put(job_url(sid), json=body, headers={**ws.headers(), **match(0)})
    job = await ok(r)
    assert r.headers["ETag"] == 'W/"1"'
    assert job["exists"] is True
    assert job["broker_name"] == "Synthetic CHA"
    assert job["documents_sent"][0]["via"] == "email"
    assert job["documents_sent"][0]["file_name"] == "doc.pdf"
    totals = {t["currency"]: t for t in job["charge_totals"]}
    assert totals["INR"]["amount"] == "4700.5000"
    assert totals["INR"]["tax_amount"] == "630.0000"
    assert totals["USD"]["amount"] == "40.0000"
    stale = await client.put(job_url(sid), json=body, headers={**ws.headers(), **match(0)})
    assert stale.status_code == 412
    body["charges"] = []
    again = await ok(
        await client.put(job_url(sid), json=body, headers={**ws.headers(), **match(1)})
    )
    assert again["version"] == 2
    assert again["charges"] == []
    assert again["charge_totals"] == []
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "shipment", "subject_id": sid},
            headers=ws.headers(),
        )
    )
    summaries = [e["summary"] for e in history["items"]]
    assert any("customs broker job saved" in s for s in summaries)


@pytest.mark.parametrize("problem", ["no_role", "unknown_party", "unknown_document"])
async def test_put_validates_references(
    client: httpx.AsyncClient, ws: Workspace, problem: str
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    body: dict[str, object] = {}
    if problem == "no_role":
        body["broker_id"] = await make_party(client, ws, name="Not a broker")
    elif problem == "unknown_party":
        body["broker_id"] = "01937000-0000-7000-8000-000000000001"
    else:
        body["documents_sent"] = [
            {"document_id": "01937000-0000-7000-8000-000000000002", "sent_on": "2026-11-01"}
        ]
    r = await client.put(job_url(sid), json=body, headers={**ws.headers(), **match(0)})
    assert r.status_code == 422
    expected = {
        "no_role": "broker_role",
        "unknown_party": "broker_not_found",
        "unknown_document": "document_not_found",
    }[problem]
    assert code(r) == expected


async def test_roles_and_tenants(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    assert (await client.get(job_url(sid), headers=viewer)).status_code == 200
    for headers in (viewer, finance):
        r = await client.put(job_url(sid), json={}, headers={**headers, **match(0)})
        assert r.status_code == 403
        assert (await add_checklist(client, ws, sid, "x", headers=headers)).status_code == 403
    # Another workspace can't see the shipment at all.
    assert (await client.get(job_url(sid), headers=other_ws.headers())).status_code == 404
    r = await client.put(job_url(sid), json={}, headers={**other_ws.headers(), **match(0)})
    assert r.status_code == 404


async def test_checklist_versions_returned_then_approved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    v1 = await ok(await add_checklist(client, ws, sid, "Checklist v1", note="first draft"), 201)
    assert v1["version_no"] == 1
    assert v1["status"] == "pending"
    assert v1["note"] == "first draft"
    doc = await ok(await client.get(f"{API}/documents/{v1['document_id']}", headers=ws.headers()))
    assert doc["document_type_code"] == "CUSTOMS_CHECKLIST"
    decide = f"{job_url(sid)}/checklists/1/decision"
    empty = await client.post(decide, json={"decision": "return"}, headers=ws.headers())
    assert empty.status_code == 422
    returned = await ok(
        await client.post(
            decide,
            json={
                "decision": "return",
                "corrections": [
                    {"field": "FOB value", "found": "44000", "expected": "45000.50"},
                    {"field": "RoDTEP", "note": "Claim RoDTEP on item 1"},
                ],
                "note": "Two fixes",
            },
            headers=ws.headers(),
        )
    )
    assert returned["status"] == "returned"
    assert len(returned["corrections"]) == 2
    assert returned["decided_by"] is not None
    again = await client.post(decide, json={"decision": "approve"}, headers=ws.headers())
    assert again.status_code == 409
    assert code(again) == "checklist_decided"

    v2 = await ok(await add_checklist(client, ws, sid, "Checklist v2"), 201)
    assert v2["version_no"] == 2
    approved = await ok(
        await client.post(
            f"{job_url(sid)}/checklists/2/decision",
            json={"decision": "approve"},
            headers=ws.headers(),
        )
    )
    assert approved["status"] == "approved"
    job = await ok(await client.get(job_url(sid), headers=ws.headers()))
    assert job["exists"] is True
    assert [c["status"] for c in job["checklists"]] == ["returned", "approved"]
    assert job["checklist_status"] == "approved"
    assert job["checklists"][1]["file_name"] == "checklist.pdf"


async def test_a_new_version_supersedes_a_pending_one(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = (await make_shipment(client, ws))["id"]
    await ok(await add_checklist(client, ws, sid, "draft A"), 201)
    await ok(await add_checklist(client, ws, sid, "draft B"), 201)
    job = await ok(await client.get(job_url(sid), headers=ws.headers()))
    assert [c["status"] for c in job["checklists"]] == ["superseded", "pending"]
    r = await client.post(
        f"{job_url(sid)}/checklists/1/decision", json={"decision": "approve"}, headers=ws.headers()
    )
    assert r.status_code == 409
    assert code(r) == "checklist_not_latest"
    missing = await client.post(
        f"{job_url(sid)}/checklists/9/decision", json={"decision": "approve"}, headers=ws.headers()
    )
    assert missing.status_code == 404


async def test_checklist_source_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    neither = await add_checklist(client, ws, sid)
    assert neither.status_code == 422
    assert code(neither) == "checklist_source"
    held = await upload(client, ws, text="saved from an email")
    both = await add_checklist(client, ws, sid, "file", document_id=held["id"])
    assert both.status_code == 422
    by_id = await ok(await add_checklist(client, ws, sid, document_id=held["id"]), 201)
    assert by_id["document_id"] == held["id"]
    dup = await add_checklist(client, ws, sid, document_id=held["id"])
    assert dup.status_code == 409
    assert code(dup) == "checklist_duplicate"
    unknown = await add_checklist(
        client, ws, sid, document_id="01937000-0000-7000-8000-000000000003"
    )
    assert unknown.status_code == 422
    assert code(unknown) == "document_not_found"


async def test_closed_shipments_refuse_job_writes(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = (await make_shipment(client, ws))["id"]
    r = await client.post(
        f"{API}/shipments/{sid}/transitions",
        json={"track": "shipment", "to": "cancelled", "reason": "Synthetic: order lost"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    put = await client.put(job_url(sid), json={}, headers={**ws.headers(), **match(0)})
    assert put.status_code == 409
    assert code(put) == "shipment_closed"
    assert (await add_checklist(client, ws, sid, "late")).status_code == 409
    assert (await client.get(job_url(sid), headers=ws.headers())).status_code == 200
