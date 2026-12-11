"""#980: PATCH a shipment's keep-in-sync flag without proposing a save; the read marks the live
connection."""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import func, select

from app.core.constants import Role
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.audit import AuditLog, DomainEvent
from app.models.outbox import OutboxItem
from tests.integration.conftest import Workspace
from tests.integration.drives.conftest import (
    API,
    DRIVES,
    Rig,
    connect,
    dispatch,
    finalize,
    ok,
    problem_code,
    upload,
)
from tests.integration.drives.test_drives_api import (
    approve,
    if_match,
    shipment_with_documents,
)
from tests.integration.inbox_support import ctx_of
from tests.integration.shipments.conftest import make_shipment


def sync_url(shipment: dict[str, Any], sync_id: str | None = None) -> str:
    base = f"{API}/shipments/{shipment['id']}/drive-sync"
    return f"{base}/{sync_id}" if sync_id else base


async def counts(ws: Workspace) -> tuple[int, int]:
    """(save_to_drive approvals, outbox items)."""
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        a = await s.scalar(
            select(func.count())
            .select_from(Approval)
            .where(Approval.action_type == "save_to_drive")
        )
        o = await s.scalar(select(func.count()).select_from(OutboxItem))
    return int(a or 0), int(o or 0)


async def saved(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig, *, keep: bool = False
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """A connection, a shipment with two final documents saved once; returns
    (connection, shipment, sync read)."""
    connection = await connect(client, ws, rig)
    shipment, _ = await shipment_with_documents(client, ws)
    started = await ok(
        await client.post(
            sync_url(shipment),
            json={"connection_id": connection["id"], "keep_in_sync": keep},
            headers=ws.headers(),
        ),
        202,
    )
    await approve(client, ws, started["approval_id"])
    await dispatch(ws, rig)
    [sync] = (await ok(await client.get(sync_url(shipment), headers=ws.headers())))["syncs"]
    return connection, shipment, sync


async def test_ac1_patch_changes_only_the_flag(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    _, shipment, sync = await saved(client, ws, rig, keep=True)
    # A new final version that is not on the drive yet.
    v2 = await upload(
        client,
        ws,
        shipment_id=str(shipment["id"]),
        code="CI",
        number="CI/26/0311",
        replaces=sync["uploads"][0]["document_id"],
        text="v2",
    )
    await finalize(client, ws, v2["id"])
    before = await counts(ws)
    for keep in (False, True):
        r = await client.patch(
            sync_url(shipment, sync["id"]),
            json={"keep_in_sync": keep},
            headers=if_match(ws, sync["version"]),
        )
        read = await ok(r)
        assert read["keep_in_sync"] is keep
        assert read["version"] == sync["version"] + 1
        assert r.headers["ETag"] == f'W/"{read["version"]}"'
        sync = read
    # Turning sync off or on proposed nothing: a pending approval already exists for the new
    # final document (the hook ran when it was finalised), and nothing else was created.
    assert await counts(ws) == before


async def test_ac2_stale_or_missing_if_match(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    connection, shipment, sync = await saved(client, ws, rig)
    url = sync_url(shipment, sync["id"])
    # A POST that flips the flag bumps the version, so the old one is stale.
    await ok(
        await client.post(
            sync_url(shipment),
            json={"connection_id": connection["id"], "keep_in_sync": True},
            headers=ws.headers(),
        ),
        202,
    )
    r = await client.patch(url, json={"keep_in_sync": False}, headers=if_match(ws, sync["version"]))
    assert r.status_code == 412, r.text
    r = await client.patch(url, json={"keep_in_sync": False}, headers=ws.headers())
    assert r.status_code == 428, r.text
    [now] = (await ok(await client.get(sync_url(shipment), headers=ws.headers())))["syncs"]
    assert now["keep_in_sync"] is True
    assert now["version"] == sync["version"] + 1


async def test_ac3_audit_event_and_no_op(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    _, shipment, sync = await saved(client, ws, rig)
    url = sync_url(shipment, sync["id"])

    async def trail() -> tuple[list[dict[str, Any]], list[DomainEvent]]:
        async with tenant_session(ctx_of(ws), ws.sessions) as s:
            audit = await s.execute(
                select(AuditLog.changes, AuditLog.summary)
                .where(
                    AuditLog.subject_type == "shipment_drive_sync",
                    AuditLog.summary.like("%keep in sync turned%"),
                )
                .order_by(AuditLog.created_at)
            )
            events = await s.execute(
                select(DomainEvent).where(DomainEvent.type == "drive.sync_updated")
            )
            return [{"changes": c, "summary": t} for c, t in audit.all()], list(events.scalars())

    r = await client.patch(url, json={"keep_in_sync": True}, headers=if_match(ws, sync["version"]))
    changed = await ok(r)
    audit, events = await trail()
    [row] = audit
    assert row["changes"] == {"keep_in_sync": {"from": False, "to": True}}
    assert row["summary"].endswith("keep in sync turned on")
    [event] = events
    assert event.payload["keep_in_sync"] is True
    assert event.payload["shipment_id"] == str(shipment["id"])
    assert event.payload["connection_id"] == sync["connection_id"]

    same = await client.patch(
        url, json={"keep_in_sync": True}, headers=if_match(ws, changed["version"])
    )
    assert (await ok(same))["version"] == changed["version"]
    audit, events = await trail()
    assert len(audit) == 1
    assert len(events) == 1


async def test_ac4_read_marks_the_live_connection(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    a, shipment, first = await saved(client, ws, rig)
    assert first["connection_live"] is True
    assert (await client.delete(f"{DRIVES}/{a['id']}", headers=ws.headers())).status_code == 204
    b = await connect(client, ws, rig)
    assert b["id"] != a["id"]
    await ok(
        await client.post(
            sync_url(shipment), json={"connection_id": b["id"]}, headers=ws.headers()
        ),
        202,
    )
    read = await ok(await client.get(sync_url(shipment), headers=ws.headers()))
    by_connection = {s["connection_id"]: s for s in read["syncs"]}
    assert set(by_connection) == {a["id"], b["id"]}
    assert [s["connection_id"] for s in read["syncs"]] == [a["id"], b["id"]]  # order unchanged
    assert by_connection[a["id"]]["connection_live"] is False
    assert by_connection[b["id"]]["connection_live"] is True
    for s in read["syncs"]:
        assert s["provider"] == "google_drive"
        assert s["version"] >= 1


async def test_ac5_archived_connection_can_only_be_turned_off(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    a, shipment, sync = await saved(client, ws, rig, keep=True)
    assert (await client.delete(f"{DRIVES}/{a['id']}", headers=ws.headers())).status_code == 204
    url = sync_url(shipment, sync["id"])
    off = await ok(
        await client.patch(url, json={"keep_in_sync": False}, headers=if_match(ws, sync["version"]))
    )
    assert off["keep_in_sync"] is False
    assert off["connection_live"] is False
    r = await client.patch(url, json={"keep_in_sync": True}, headers=if_match(ws, off["version"]))
    assert problem_code(r, 409) == "not_connected"


async def test_ac6_permissions_and_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, rig: Rig
) -> None:
    _, shipment, sync = await saved(client, ws, rig)
    url = sync_url(shipment, sync["id"])
    body = {"keep_in_sync": True}
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.patch(url, json=body, headers={**viewer, "If-Match": f'W/"{sync["version"]}"'})
    assert r.status_code == 403, r.text
    # A sync id from another shipment is not found under this one.
    other_shipment = await make_shipment(client, ws)
    r = await client.patch(
        sync_url(other_shipment, sync["id"]), json=body, headers=if_match(ws, sync["version"])
    )
    assert r.status_code == 404, r.text
    # Another workspace gets 404 for this workspace's shipment and sync.
    r = await client.patch(
        url, json=body, headers={**other_ws.headers(), "If-Match": f'W/"{sync["version"]}"'}
    )
    assert r.status_code == 404, r.text
    unchanged = (await ok(await client.get(sync_url(shipment), headers=ws.headers())))["syncs"][0]
    assert unchanged["keep_in_sync"] is False
    assert unchanged["version"] == sync["version"]
