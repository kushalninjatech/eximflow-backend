"""Removing containers and re-allocating cargo (SHP-09, SHP-10; ADRs 0074, 0090)."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import URL, add_line, booked, call, container, stuff

NUM_A, NUM_B = "CSQU3054383", "MSKU1234565"


async def test_archive_container_and_reuse_its_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    c = await container(client, ws, sid, NUM_A)
    r = await client.delete(f"{URL}/{sid}/containers/{c['id']}", headers=ws.headers())
    assert r.status_code == 204, r.text
    assert r.headers["etag"]
    listed = await call(client, ws, "GET", f"{URL}/{sid}/containers")
    assert listed == []
    detail = await call(client, ws, "GET", f"{URL}/{sid}")
    assert detail["containers"] == []
    # Archived: every write is refused.
    for method, url, body in (
        ("DELETE", f"{URL}/{sid}/containers/{c['id']}", None),
        ("PATCH", f"{URL}/{sid}/containers/{c['id']}", {"seal_numbers": ["S1"]}),
        (
            "POST",
            f"{URL}/{sid}/containers/{c['id']}/contents",
            {"shipment_line_id": w["line"]["id"], "packages_count": 1},
        ),
    ):
        r = await client.request(method, url, json=body, headers=ws.headers())
        assert r.status_code == 409, (method, url, r.text)
        assert r.json()["details"]["code"] == "subject_archived"
    # Its number is free again.
    again = await container(client, ws, sid, NUM_A)
    assert again["id"] != c["id"]


async def test_a_container_with_cargo_is_not_removed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    c = await container(client, ws, sid, NUM_A)
    packed = await stuff(client, ws, sid, c["id"], w["line"]["id"], 400, "10200")
    content_id = packed["contents"][0]["id"]
    r = await client.delete(f"{URL}/{sid}/containers/{c['id']}", headers=ws.headers())
    assert r.status_code == 409
    details = r.json()["details"]
    assert details["code"] == "has_dependents"
    assert details["dependents"] == [
        {"subject_type": "container_content", "label": "Cargo in the container", "count": 1,
         "refs": []}
    ]  # fmt: skip
    r = await client.delete(
        f"{URL}/{sid}/containers/{c['id']}/contents/{content_id}", headers=ws.headers()
    )
    assert r.status_code == 204, r.text
    after = await call(client, ws, "GET", f"{URL}/{sid}/containers")
    assert after[0]["contents"] == []
    assert (
        await client.delete(f"{URL}/{sid}/containers/{c['id']}", headers=ws.headers())
    ).status_code == 204


async def test_reallocate_cargo_between_containers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid, line = w["id"], w["line"]
    a = await container(client, ws, sid, NUM_A)
    b = await container(client, ws, sid, NUM_B)
    packed = await stuff(client, ws, sid, a["id"], line["id"], 800, "20400")
    content = packed["contents"][0]
    url = f"{URL}/{sid}/containers/{a['id']}/contents/{content['id']}"
    # Half of it moves to container B: lower A first, then put the rest in B.
    halved = await call(client, ws, "PATCH", url, {"packages_count": 400, "gross_weight": "10200"})
    assert halved["contents"][0]["packages_count"] == 400
    await stuff(client, ws, sid, b["id"], line["id"], 400, "10200")
    # Moving a content row to another container.
    moved = await call(client, ws, "PATCH", url, {"container_id": b["id"]})
    assert moved["id"] == b["id"]
    assert len(moved["contents"]) == 2
    events = (await call(client, ws, "GET", f"{URL}/{sid}/timeline"))["items"]
    assert any(e["type"] == "shipment.container_content_updated" for e in events)
    # Unchanged values are no-ops.
    same = await client.patch(url, json={"container_id": b["id"]}, headers=ws.headers())
    assert same.status_code == 200


async def test_allocations_never_exceed_the_cargo_line(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid, line = w["id"], w["line"]
    a = await container(client, ws, sid, NUM_A)
    b = await container(client, ws, sid, NUM_B)
    await stuff(client, ws, sid, a["id"], line["id"], 500)
    r = await client.post(
        f"{URL}/{sid}/containers/{b['id']}/contents",
        json={"shipment_line_id": line["id"], "packages_count": 301},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    details = r.json()["details"]
    assert details["code"] == "over_allocated"
    assert details["what"] == "packages"
    assert details["available"] == "800"
    assert details["allocated"] == "801"
    # Weights too (the line has 20 400 kg gross).
    r = await client.post(
        f"{URL}/{sid}/containers/{b['id']}/contents",
        json={
            "shipment_line_id": line["id"],
            "packages_count": 300,
            "gross_weight": "20.5",
            "weight_unit": "TNE",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 409
    assert r.json()["details"]["what"] == "gross weight (KGM)"
    ok = await stuff(client, ws, sid, b["id"], line["id"], 300, "7650")
    content = ok["contents"][0]
    r = await client.patch(
        f"{URL}/{sid}/containers/{b['id']}/contents/{content['id']}",
        json={"packages_count": 301},
        headers=ws.headers(),
    )
    assert r.status_code == 409


async def test_content_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid, line = w["id"], w["line"]
    a = await container(client, ws, sid, NUM_A)
    packed = await stuff(client, ws, sid, a["id"], line["id"], 10)
    content_id = packed["contents"][0]["id"]
    url = f"{URL}/{sid}/containers/{a['id']}/contents/{content_id}"
    r = await client.patch(url, json={"net_weight": "10"}, headers=ws.headers())
    assert r.status_code == 400  # a weight without its unit
    missing = f"{URL}/{sid}/containers/{a['id']}/contents/01936f1e-0000-7000-8000-000000000000"
    assert (
        await client.patch(missing, json={"packages_count": 1}, headers=ws.headers())
    ).status_code == 404
    assert (await client.delete(missing, headers=ws.headers())).status_code == 404
    elsewhere = await booked(client, ws)
    r = await client.patch(url, json={"container_id": elsewhere["id"]}, headers=ws.headers())
    assert r.status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.delete(url, headers=viewer)).status_code == 403
    other_line = await add_line(client, ws, sid, packages_count=None)
    assert other_line["packages_count"] is None
    # A line without packages limits nothing but weights.
    await stuff(client, ws, sid, a["id"], other_line["id"], 5000)


async def test_a_forwarder_or_cha_on_a_live_shipment_is_not_archived(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    from tests.integration.execution.conftest import make_party

    forwarder = await make_party(client, ws, name="Synthetic Fwd", roles=["freight_forwarder"])
    cha = await make_party(client, ws, name="Synthetic CHA", roles=["customs_broker"])
    w = await booked(client, ws, forwarder_id=forwarder, cha_id=cha)
    assert (w["shipment"]["forwarder_id"], w["shipment"]["cha_id"]) == (forwarder, cha)
    for party_id in (forwarder, cha):
        party = await call(client, ws, "GET", f"/api/v1/parties/{party_id}")
        r = await client.delete(
            f"/api/v1/parties/{party_id}",
            headers={**ws.headers(), "If-Match": f'W/"{party["version"]}"'},
        )
        assert r.status_code == 409, r.text
        assert r.json()["details"]["dependents"][0]["subject_type"] == "shipment"
