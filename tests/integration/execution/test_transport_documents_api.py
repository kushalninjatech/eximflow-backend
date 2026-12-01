"""Transport documents (SHP-14, ADR 0090): draft -> approved -> issued -> released, as facts for
the checklist and the documents track; lookups by number lead to the shipment."""

from __future__ import annotations

from typing import Any

import httpx

from app.clients.storage.fake import FakeStorage
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import T0, URL, booked, call, iso

TD = "transport-documents"


async def bl_status(client: httpx.AsyncClient, ws: Workspace, sid: str) -> str:
    data = await call(client, ws, "GET", f"{URL}/{sid}/requirements")
    return str(next(d for d in data["documents"] if d["document_type_code"] == "BL")["status"])


async def upload(client: httpx.AsyncClient, ws: Workspace, sid: str, code: str) -> str:
    r = await client.post(
        "/api/v1/documents",
        data={"shipment_id": sid, "document_type_code": code},
        files={"file": (f"{code}.pdf", b"%PDF-1.4\n% synthetic " + code.encode() + b"\n%%EOF")},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def test_bl_from_draft_to_release(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws, freight_terms="prepaid")
    sid = w["id"]
    assert await bl_status(client, ws, sid) == "missing"
    draft_file = await upload(client, ws, sid, "BL_DRAFT")
    r = await client.post(
        f"{URL}/{sid}/{TD}",
        json={
            "number": "SYNL0001234",
            "issuer_id": w["booking"]["carrier_id"],
            "bl_form": "order",
            "originals_count": 3,
            "draft_document_id": draft_file,
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    bl: dict[str, Any] = r.json()
    assert bl["status"] == "draft"
    assert bl["status_label"] == "Draft received"
    assert bl["document_type_name"] == "Bill of lading"
    assert bl["booking_id"] == w["booking"]["id"]
    assert bl["freight_terms"] == "prepaid"  # from the shipment
    assert await bl_status(client, ws, sid) == "in_review"
    detail = await call(client, ws, "GET", f"{URL}/{sid}")
    assert detail["tracks"]["documents"]["state"] == "in_progress"
    one = f"{URL}/{sid}/{TD}/{bl['id']}"
    approved = await call(client, ws, "POST", f"{one}/approve-draft")
    assert approved["status"] == "draft_approved"
    assert approved["draft_approved_by"]
    # A change to what the carrier prints needs approving again; a note doesn't.
    noted = await call(client, ws, "PATCH", one, {"notes": "Checked against the LC"})
    assert noted["status"] == "draft_approved"
    reset = await call(client, ws, "PATCH", one, {"originals_count": 2})
    assert reset["status"] == "draft"
    assert reset["draft_approved_at"] is None
    await call(client, ws, "POST", f"{one}/approve-draft")
    # Issue needs the date; the number was given.
    r = await client.post(f"{one}/issue", json={}, headers=ws.headers())
    assert r.status_code == 422
    issued = await call(
        client,
        ws,
        "POST",
        f"{one}/issue",
        {"issue_date": "2026-12-05", "on_board_date": "2026-12-05", "place_of_issue": "Mumbai"},
    )
    assert issued["status"] == "issued"
    assert issued["issued_at"]
    assert await bl_status(client, ws, sid) == "approved"
    # Once issued only notes and the issued copy change.
    r = await client.patch(one, json={"number": "OTHER"}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "transport_document_issued"
    copy_file = await upload(client, ws, sid, "BL")
    assert (await call(client, ws, "PATCH", one, {"document_id": copy_file}))["document_id"] == (
        copy_file
    )
    released = await call(
        client,
        ws,
        "POST",
        f"{one}/release",
        {"method": "telex_release", "reference": "TLX-77", "released_at": iso(T0)},
    )
    assert released["status"] == "released"
    assert released["release_method"] == "telex_release"
    # The numbers lead to the shipment.
    hits = await call(client, ws, "GET", "/api/v1/lookup?ref=synl0001234")
    match = next(h for h in hits["matches"] if h["subject_id"] == sid)
    assert match["subject_type"] == "shipment"
    assert match["matched_on"] == "transport_document_number"
    assert match["matched_on_label"] == "BL / AWB number"
    listed = await call(client, ws, "GET", f"{URL}/{sid}/{TD}")
    assert [x["id"] for x in listed] == [bl["id"]]
    events = (await call(client, ws, "GET", f"{URL}/{sid}/timeline"))["items"]
    kinds = {e["type"] for e in events}
    assert {
        "shipment.transport_document_recorded",
        "shipment.transport_document_draft_approved",
        "shipment.transport_document_issued",
        "shipment.transport_document_released",
    } <= kinds


async def test_one_step_at_a_time(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    bl = await call(client, ws, "POST", f"{URL}/{sid}/{TD}", {}, code=201)
    one = f"{URL}/{sid}/{TD}/{bl['id']}"
    for path, body in (
        ("issue", {"issue_date": "2026-12-05"}),
        ("release", {"method": "sea_waybill"}),
    ):
        r = await client.post(f"{one}/{path}", json=body, headers=ws.headers())
        assert r.status_code == 409, r.text
        assert r.json()["details"] == {
            "code": "illegal_transition",
            "from": "draft",
            "to": "issued" if path == "issue" else "released",
        }
    await call(client, ws, "POST", f"{one}/approve-draft")
    r = await client.post(f"{one}/approve-draft", headers=ws.headers())
    assert r.status_code == 409
    # No number yet: issuing needs one.
    r = await client.post(f"{one}/issue", json={"issue_date": "2026-12-05"}, headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "number_required"


async def test_transport_document_guards(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, storage: FakeStorage
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    url = f"{URL}/{sid}/{TD}"
    await call(client, ws, "POST", url, {"number": "SYN-1"}, code=201)
    r = await client.post(url, json={"number": "syn-1"}, headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "transport_document_number_taken"
    # An AWB can share the number; a BL form only on bills of lading.
    await call(client, ws, "POST", url, {"number": "SYN-1", "document_type_code": "AWB"}, code=201)
    other = await booked(client, ws)
    foreign = await upload(client, ws, other["id"], "BL_DRAFT")
    r = await client.post(url, json={"draft_document_id": foreign}, headers=ws.headers())
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "document_not_on_shipment"
    r = await client.post(
        url, json={"issuer_id": "01936f1e-0000-7000-8000-000000000000"}, headers=ws.headers()
    )
    assert r.status_code == 400
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(url, json={}, headers=viewer)).status_code == 403
    assert (await client.get(url, headers=viewer)).status_code == 200
    assert (await client.get(url, headers=other_ws.headers())).status_code == 404
    missing = f"{url}/01936f1e-0000-7000-8000-000000000000"
    assert (await client.get(missing, headers=ws.headers())).status_code == 404
    assert (await client.patch(missing, json={}, headers=ws.headers())).status_code == 404
    key = {**ws.headers(), "Idempotency-Key": "bl-create-1"}
    a = await client.post(url, json={"number": "SYN-2"}, headers=key)
    b = await client.post(url, json={"number": "SYN-2"}, headers=key)
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] == b.json()["id"]


async def test_corrections_on_a_draft(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    url = f"{URL}/{sid}/{TD}"
    awb = await call(client, ws, "POST", url, {"document_type_code": "AWB"}, code=201)
    bl = await call(client, ws, "POST", url, {"number": "SYN-9"}, code=201)
    one = f"{url}/{bl['id']}"
    r = await client.patch(f"{url}/{awb['id']}", json={"bl_form": "order"}, headers=ws.headers())
    assert r.status_code == 400
    r = await client.patch(
        one, json={"booking_id": "01936f1e-0000-7000-8000-000000000000"}, headers=ws.headers()
    )
    assert r.status_code == 404
    r = await client.patch(f"{url}/{awb['id']}", json={"number": "SYN-9"}, headers=ws.headers())
    assert r.status_code == 200  # an AWB may share a BL's number
    other_bl = await call(client, ws, "POST", url, {"number": "SYN-10"}, code=201)
    r = await client.patch(
        f"{url}/{other_bl['id']}", json={"number": "SYN-9"}, headers=ws.headers()
    )
    assert r.status_code == 409
    changed = await call(
        client,
        ws,
        "PATCH",
        one,
        {
            "booking_id": w["booking"]["id"],
            "level": "house",
            "freight_terms": "collect",
            "bl_form": "sea_waybill",
            "amendment_notes": "Consignee to read TO ORDER",
        },
    )
    assert (changed["level"], changed["bl_form"]) == ("house", "sea_waybill")
    same = await call(client, ws, "PATCH", one, {"level": "house"})
    assert same["updated_at"] == changed["updated_at"]
    await call(client, ws, "POST", f"{one}/approve-draft")
    await call(client, ws, "POST", f"{one}/issue", {"issue_date": "2026-12-05"})
    r = await client.post(
        f"{one}/release",
        json={"method": "originals_couriered", "released_at": "2099-01-01T00:00:00Z"},
        headers=ws.headers(),
    )
    assert r.status_code == 400
