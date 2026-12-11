"""Supplier pre-alerts on import shipments through the API (#86, BM-90): every AC."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import T0, URL, iso, make_party, make_shipment
from tests.integration.shipments.helpers import system_ctx

pytestmark = pytest.mark.asyncio

SUPPLIER = "Shenzhen Synthetic Chemicals"


def body(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "received_at": iso(T0),
        "transport_doc_no": "MSKU1234567",
        "etd": iso(T0 + timedelta(days=3)),
        "eta": iso(T0 + timedelta(days=25)),
        "vessel_or_flight": "MAERSK SELETAR 248E",
        "documents": [
            {"document_type": "CI", "received": True},
            {"document_type": "PL", "received": False},
        ],
    }
    data.update(overrides)
    return data


async def import_shipment(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    supplier = await make_party(client, ws, name=SUPPLIER, roles=["supplier"], country="DE")
    shipment = await make_shipment(
        client,
        ws,
        supplier,
        trade_direction="import",
        origin_country="DE",
        destination_country="IN",
        pol="DEHAM",
        pod="INNSA",
    )
    return str(shipment["id"]), supplier


async def post(
    client: httpx.AsyncClient, ws: Workspace, sid: str, **overrides: Any
) -> httpx.Response:
    return await client.post(
        f"{URL}/{sid}/pre-alerts", json=body(**overrides), headers=ws.headers()
    )


async def shipment(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    return dict((await client.get(f"{URL}/{sid}", headers=ws.headers())).json())


async def tasks(client: httpx.AsyncClient, ws: Workspace, sid: str) -> list[dict[str, Any]]:
    r = await client.get(
        "/api/v1/tasks",
        params={"subject_type": "shipment", "subject_id": sid},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


async def scalar(ws: Workspace, sql: str, **params: object) -> int:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        return int((await s.execute(text(sql), params)).scalar_one())


async def audited(ws: Workspace, pre_alert_id: str, action: str) -> int:
    return await scalar(
        ws,
        "SELECT count(*) FROM audit_log WHERE subject_type = 'shipment_pre_alert'"
        " AND subject_id = :i AND action = :a",
        i=uuid.UUID(pre_alert_id),
        a=action,
    )


async def evented(ws: Workspace, pre_alert_id: str, what: str) -> int:
    return await scalar(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = :t AND subject_id = :i",
        t=f"shipment.pre_alert.{what}",
        i=uuid.UUID(pre_alert_id),
    )


async def test_ac1_post_stores_and_moves_the_shipment_dates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, supplier = await import_shipment(client, ws)
    before = await shipment(client, ws, sid)

    r = await post(client, ws, sid, from_party_id=supplier)

    assert r.status_code == 201, r.text
    created = r.json()
    assert created["transport_doc_no"] == "MSKU1234567"
    assert created["from_party_id"] == supplier
    assert len(created["tasks_created"]) == 1
    after = await shipment(client, ws, sid)
    assert after["etd"].startswith(iso(T0 + timedelta(days=3))[:19])
    assert after["eta"].startswith(iso(T0 + timedelta(days=25))[:19])
    assert after["version"] > before["version"]
    history = await scalar(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = 'shipment.schedule_changed'"
        " AND subject_id = :s",
        s=uuid.UUID(sid),
    )
    assert history >= 1
    events = await scalar(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = 'shipment.pre_alert.recorded'"
        " AND subject_id = :i",
        i=uuid.UUID(created["id"]),
    )
    assert events == 1


async def test_ac2_each_missing_document_is_one_task_and_amendments_add_none(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, supplier = await import_shipment(client, ws)
    docs = [
        {"document_type": "CI", "received": True},
        {"document_type": "PL", "received": False},
        {"document_type": "BL", "received": False},
    ]

    first = await post(client, ws, sid, from_party_id=supplier, documents=docs)
    amended = await post(
        client,
        ws,
        sid,
        from_party_id=supplier,
        received_at=iso(T0 + timedelta(hours=2)),
        documents=[{"document_type": "PL", "received": False}],
    )

    assert len(first.json()["tasks_created"]) == 2
    assert amended.status_code == 201
    assert amended.json()["tasks_created"] == []
    titles = sorted(t["title"] for t in await tasks(client, ws, sid))
    assert len(titles) == 2
    assert f"Get packing list from {SUPPLIER}" in titles
    assert all(t.startswith("Get ") and t.endswith(f" from {SUPPLIER}") for t in titles)


async def test_ac3_an_export_shipment_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    export = str((await make_shipment(client, ws))["id"])

    r = await post(client, ws, export)

    assert r.status_code == 409
    assert r.json()["details"]["code"] == "pre_alert_not_import"
    assert (await client.get(f"{URL}/{export}/pre-alerts", headers=ws.headers())).json() == {
        "items": []
    }


async def test_ac4_unknown_document_type_is_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid, _ = await import_shipment(client, ws)

    r = await post(client, ws, sid, documents=[{"document_type": "NOPE_DOC", "received": True}])

    assert r.status_code == 422
    assert r.json()["details"]["code"] == "unknown_document_type"
    assert (await client.get(f"{URL}/{sid}/pre-alerts", headers=ws.headers())).json()["items"] == []


async def test_validation_dates_duplicates_and_supplier(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)

    backwards = await post(client, ws, sid, eta=iso(T0), etd=iso(T0 + timedelta(days=1)))
    twice = await post(
        client,
        ws,
        sid,
        documents=[
            {"document_type": "CI", "received": True},
            {"document_type": "CI", "received": False},
        ],
    )
    stranger = await post(client, ws, sid, from_party_id=str(uuid.uuid4()))

    assert backwards.status_code == 422
    assert twice.status_code == 422
    assert stranger.status_code == 422
    assert stranger.json()["details"]["code"] == "pre_alert_unknown_supplier"


async def test_ac5_idempotency_key_replays_the_same_body(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)
    headers = {**ws.headers(), "Idempotency-Key": f"pre-alert-{uuid.uuid4()}"}

    first = await client.post(f"{URL}/{sid}/pre-alerts", json=body(), headers=headers)
    again = await client.post(f"{URL}/{sid}/pre-alerts", json=body(), headers=headers)

    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    rows = (await client.get(f"{URL}/{sid}/pre-alerts", headers=ws.headers())).json()["items"]
    assert len(rows) == 1
    assert len(await tasks(client, ws, sid)) == 1


async def test_ac6_delete_archives_and_list_is_newest_first(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)
    old = (await post(client, ws, sid, received_at=iso(T0), documents=[])).json()
    new = (
        await post(client, ws, sid, received_at=iso(T0 + timedelta(days=1)), documents=[])
    ).json()

    listed = (await client.get(f"{URL}/{sid}/pre-alerts", headers=ws.headers())).json()["items"]
    assert [p["id"] for p in listed] == [new["id"], old["id"]]

    gone = await client.delete(f"{URL}/{sid}/pre-alerts/{new['id']}", headers=ws.headers())
    assert gone.status_code == 204
    listed = (await client.get(f"{URL}/{sid}/pre-alerts", headers=ws.headers())).json()["items"]
    assert [p["id"] for p in listed] == [old["id"]]
    archived = await scalar(
        ws,
        "SELECT count(*) FROM shipment_pre_alerts WHERE id = :i AND archived_at IS NOT NULL",
        i=uuid.UUID(new["id"]),
    )
    assert archived == 1
    assert await audited(ws, new["id"], "archive") == 1
    assert await evented(ws, new["id"], "archived") == 1
    again = await client.delete(f"{URL}/{sid}/pre-alerts/{new['id']}", headers=ws.headers())
    assert again.status_code == 404


async def test_patch_changes_fields_and_adds_tasks_for_new_gaps(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)
    created = (await post(client, ws, sid)).json()
    url = f"{URL}/{sid}/pre-alerts/{created['id']}"

    r = await client.patch(
        url,
        json={
            "vessel_or_flight": "EVER GIVEN 12W",
            "eta": iso(T0 + timedelta(days=30)),
            "documents": [
                {"document_type": "PL", "received": False},
                {"document_type": "COO", "received": False},
            ],
        },
        headers=ws.headers(),
    )

    assert r.status_code == 200, r.text
    assert r.json()["vessel_or_flight"] == "EVER GIVEN 12W"
    assert (await shipment(client, ws, sid))["eta"].startswith(iso(T0 + timedelta(days=30))[:19])
    assert len(await tasks(client, ws, sid)) == 2
    assert await audited(ws, created["id"], "update") == 1
    assert await evented(ws, created["id"], "updated") == 1
    bad = await client.patch(url, json={"eta": iso(T0)}, headers=ws.headers())
    assert bad.status_code == 422
    unknown = await client.patch(
        url, json={"documents": [{"document_type": "NOPE_DOC"}]}, headers=ws.headers()
    )
    assert unknown.status_code == 422


async def test_an_older_pre_alert_does_not_move_the_dates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)
    await post(client, ws, sid, received_at=iso(T0 + timedelta(days=1)), documents=[])
    await post(
        client,
        ws,
        sid,
        received_at=iso(T0),
        eta=iso(T0 + timedelta(days=60)),
        etd=None,
        documents=[],
    )

    assert (await shipment(client, ws, sid))["eta"].startswith(iso(T0 + timedelta(days=25))[:19])


async def test_ac7_other_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)
    created = (await post(client, ws, sid)).json()
    h = other_ws.headers()

    assert (await client.get(f"{URL}/{sid}/pre-alerts", headers=h)).status_code == 404
    assert (await client.post(f"{URL}/{sid}/pre-alerts", json=body(), headers=h)).status_code == 404
    url = f"{URL}/{sid}/pre-alerts/{created['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=h)).status_code == 404
    assert (await client.delete(url, headers=h)).status_code == 404
    mine, _ = await import_shipment(client, other_ws)
    wrong = f"{URL}/{mine}/pre-alerts/{created['id']}"
    assert (await client.delete(wrong, headers=h)).status_code == 404
    assert (
        len((await client.get(f"{URL}/{sid}/pre-alerts", headers=ws.headers())).json()["items"])
        == 1
    )


async def test_ac7_viewer_is_read_only(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid, _ = await import_shipment(client, ws)
    created = (await post(client, ws, sid)).json()
    viewer = await ws.add_member(Role.VIEWER)
    url = f"{URL}/{sid}/pre-alerts/{created['id']}"

    assert (await client.get(f"{URL}/{sid}/pre-alerts", headers=viewer)).status_code == 200
    assert (
        await client.post(f"{URL}/{sid}/pre-alerts", json=body(), headers=viewer)
    ).status_code == 403
    assert (await client.patch(url, json={"notes": "x"}, headers=viewer)).status_code == 403
    assert (await client.delete(url, headers=viewer)).status_code == 403


async def test_a_notes_only_patch_leaves_newer_tracking_dates_alone(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)
    created = (await post(client, ws, sid)).json()
    newer = T0 + timedelta(days=40)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE shipments SET eta = :e WHERE id = :i"), {"e": newer, "i": uuid.UUID(sid)}
        )
    before = await shipment(client, ws, sid)

    r = await client.patch(
        f"{URL}/{sid}/pre-alerts/{created['id']}", json={"notes": "chased"}, headers=ws.headers()
    )

    assert r.status_code == 200, r.text
    after = await shipment(client, ws, sid)
    assert after["eta"] == before["eta"]
    assert after["eta"].startswith(iso(newer)[:19])
    assert after["version"] == before["version"]


async def test_dates_that_clash_with_the_shipment_are_422_pre_alert_dates(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid, _ = await import_shipment(client, ws)
    await post(client, ws, sid)  # shipment ETA is now T0 + 25 days

    r = await post(
        client,
        ws,
        sid,
        received_at=iso(T0 + timedelta(days=1)),
        etd=iso(T0 + timedelta(days=30)),
        eta=None,
        documents=[],
    )

    assert r.status_code == 422
    assert r.json()["details"]["code"] == "pre_alert_dates"
