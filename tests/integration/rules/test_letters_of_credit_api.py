"""Letters of credit from MT700 text, and MT707 amendments, through the API."""

from __future__ import annotations

import uuid

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.links_support import new_shipment
from tests.integration.rules.helpers import create_lc
from tests.rules.samples import MT700_FULL, MT700_MINIMAL, MT707_EXTEND

URL = "/api/v1/letters-of-credit"


async def test_create_from_mt700(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = str(await new_shipment(client, ws))
    lc = await create_lc(client, ws, shipment_id=shipment)
    assert (lc["lc_number"], lc["currency"], lc["amount"]) == (
        "LC-SYN-2026-0042",
        "USD",
        "125000.5000",
    )
    assert (lc["tolerance_plus_pct"], lc["latest_shipment_date"]) == ("10.0000", "2026-12-15")
    assert lc["partial_shipments"] == "not_allowed"
    assert [d["document_type_code"] for d in lc["documents"]] == [
        "CI",
        "PL",
        "BL",
        "COO",
        "INS",
        "INSP",
        "BC",
    ]
    assert lc["documents"][5]["is_risky"] is True
    assert lc["conditions"][1]["kind"] == "discrepancy_fee"
    assert lc["tags"]["49"] == "CONFIRM"
    assert lc["status"] == "received"
    got = await client.get(f"{URL}/{lc['id']}", headers=ws.headers())
    assert got.headers["etag"] == 'W/"1"'
    assert got.json()["documents"] == lc["documents"]
    listed = await client.get(URL, params={"shipment_id": shipment}, headers=ws.headers())
    assert [x["id"] for x in listed.json()["items"]] == [lc["id"]]
    other = await client.get(URL, params={"shipment_id": str(uuid.uuid4())}, headers=ws.headers())
    assert other.json()["items"] == []
    by_status = await client.get(URL, params={"status": "accepted"}, headers=ws.headers())
    assert by_status.json()["items"] == []


async def test_duplicate_unreadable_and_idempotent(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = {**ws.headers(), "Idempotency-Key": "lc-1"}
    first = await client.post(URL, json={"mt700": MT700_MINIMAL}, headers=h)
    replay = await client.post(URL, json={"mt700": MT700_MINIMAL}, headers=h)
    assert first.status_code == replay.status_code == 201
    assert first.json()["id"] == replay.json()["id"]
    dup = await client.post(URL, json={"mt700": MT700_MINIMAL}, headers=ws.headers())
    assert dup.status_code == 409
    bad = await client.post(URL, json={"mt700": ":20:X\n:32B:USD1,\n"}, headers=ws.headers())
    assert bad.status_code == 422
    assert ":31D:" in bad.json()["detail"]
    assert (await client.post(URL, json={"mt700": "x"}, headers=ws.headers())).status_code == 422
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(URL, json={"mt700": MT700_FULL}, headers=viewer)).status_code == 403
    assert (await client.get(f"{URL}/{uuid.uuid4()}", headers=ws.headers())).status_code == 404


async def test_amendment_is_pending_until_a_person_accepts_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    h = ws.headers()
    r = await client.post(f"{URL}/{lc['id']}/amendments", json={"mt707": MT707_EXTEND}, headers=h)
    assert r.status_code == 201, r.text
    amendment = r.json()
    assert amendment["status"] == "pending"
    assert amendment["amendment_no"] == 1
    assert amendment["changes"]["expiry_date"] == {"from": "2027-01-15", "to": "2027-02-15"}
    assert amendment["changes"]["amount"] == {"from": "125000.5000", "to": "130000.5000"}
    assert amendment["changes"]["transhipment"] == {"from": "allowed", "to": "not_allowed"}
    assert amendment["unsupported_tags"] == ["46B"]
    # Nothing changes until accepted.
    assert (await client.get(f"{URL}/{lc['id']}", headers=h)).json()["expiry_date"] == "2027-01-15"
    r = await client.post(
        f"{URL}/{lc['id']}/amendments/{amendment['id']}/accept", json={"note": "Agreed"}, headers=h
    )
    assert (r.status_code, r.json()["status"]) == (200, "accepted")
    after = (await client.get(f"{URL}/{lc['id']}", headers=h)).json()
    assert (after["expiry_date"], after["amount"], after["presentation_days"]) == (
        "2027-02-15",
        "130000.5000",
        15,
    )
    assert (after["transhipment"], after["tolerance_plus_pct"], after["version"]) == (
        "not_allowed",
        "5.0000",
        2,
    )
    assert after["amendment_count"] == 1
    assert (
        await client.post(f"{URL}/{lc['id']}/amendments/{amendment['id']}/reject", headers=h)
    ).status_code == 409
    dup = await client.post(f"{URL}/{lc['id']}/amendments", json={"mt707": MT707_EXTEND}, headers=h)
    assert dup.status_code == 409
    listed = (await client.get(f"{URL}/{lc['id']}/amendments", headers=h)).json()
    assert [a["amendment_no"] for a in listed] == [1]


async def test_replace_all_documents_reparses_46a_on_accept(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    h = ws.headers()
    text = ":20:LC-SYN-2026-0042\n:46B:/REPALL/+COMMERCIAL INVOICE IN 2 ORIGINALS\n+PHYTOSANITARY CERTIFICATE\n"
    amendment = (
        await client.post(f"{URL}/{lc['id']}/amendments", json={"mt707": text}, headers=h)
    ).json()
    assert amendment["amendment_no"] == 1
    await client.post(f"{URL}/{lc['id']}/amendments/{amendment['id']}/accept", headers=h)
    after = (await client.get(f"{URL}/{lc['id']}", headers=h)).json()
    assert [d["document_type_code"] for d in after["documents"]] == ["CI", "PHYTO"]


async def test_reject_empty_and_unknown_amendments(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    lc = await create_lc(client, ws)
    h = ws.headers()
    r = await client.post(
        f"{URL}/{lc['id']}/amendments", json={"mt707": ":20:X\n:44C:261215\n"}, headers=h
    )
    assert r.status_code == 422  # same latest shipment date: nothing changes
    r = await client.post(
        f"{URL}/{lc['id']}/amendments", json={"mt707": ":20:X\n:44C:2612XX\n"}, headers=h
    )
    assert r.status_code == 422
    a = (
        await client.post(
            f"{URL}/{lc['id']}/amendments", json={"mt707": ":20:X\n:44C:261220\n"}, headers=h
        )
    ).json()
    r = await client.post(
        f"{URL}/{lc['id']}/amendments/{a['id']}/reject", json={"note": "No"}, headers=h
    )
    assert (r.status_code, r.json()["status"]) == (200, "rejected")
    assert (await client.get(f"{URL}/{lc['id']}", headers=h)).json()[
        "latest_shipment_date"
    ] == "2026-12-15"
    assert (
        await client.post(f"{URL}/{lc['id']}/amendments/{uuid.uuid4()}/accept", headers=h)
    ).status_code == 404
    assert (await client.get(f"{URL}/{uuid.uuid4()}/amendments", headers=h)).status_code == 404
    other = await create_lc(client, ws, text=MT700_MINIMAL)
    r = await client.post(f"{URL}/{other['id']}/amendments/{a['id']}/accept", headers=h)
    assert r.status_code == 404
