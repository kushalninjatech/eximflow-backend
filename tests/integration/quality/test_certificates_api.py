"""Product certificates and safety data sheets (PRD-03f; ADR 0134): typed records with issuer,
validity and file, the status per type, expiry reminders on timers, archive, permissions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.outbox import Timer
from app.models.task import Task
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.conftest import Workspace
from tests.integration.quality.support import (
    API,
    PRODUCTS,
    code,
    match,
    ok,
    party,
    product,
    sys_ctx,
)
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


async def upload(client: httpx.AsyncClient, ws: Workspace, type_code: str = "HALAL") -> str:
    r = await client.post(
        f"{API}/documents",
        files={
            "file": (
                "cert.pdf",
                pdf([[f"Synthetic certificate {uuid.uuid4()}"]]),
                "application/pdf",
            )
        },
        data={"document_type_code": type_code},
        headers=ws.headers(),
    )
    assert r.status_code in (200, 201), r.text
    return str(r.json()["id"])


async def certificate(
    client: httpx.AsyncClient, ws: Workspace, product_id: str, **kw: object
) -> dict[str, Any]:
    body: dict[str, object] = {"certificate_type": "halal", "valid_to": "2027-06-30", **kw}
    return ok(
        await client.post(f"{PRODUCTS}/{product_id}/certificates", json=body, headers=ws.headers()),
        201,
    )


async def _timers(ws: Workspace, cert_id: str, status: str = "pending") -> list[Timer]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list(
            (
                await s.execute(
                    select(Timer)
                    .where(Timer.subject_id == uuid.UUID(cert_id), Timer.status == status)
                    .order_by(Timer.due_at)
                )
            ).scalars()
        )


async def test_a_certificate_with_its_file_issuer_and_status(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    body_doc = await upload(client, ws)
    issuer = await party(client, ws, ["certifying_body"], legal_name="Synthetic Halal Council")
    with clock.frozen_at(NOW):
        r = await client.post(
            f"{PRODUCTS}/{p['id']}/certificates",
            json={
                "certificate_type": "halal",
                "number": "HC-2026-0042",
                "issuer_party_id": issuer["id"],
                "scope": "Acetone, all grades",
                "issued_on": "2026-01-10",
                "valid_from": "2026-01-10",
                "valid_to": "2026-12-20",
                "markets": ["gcc", "MY"],
                "document_id": body_doc,
            },
            headers=ws.headers(),
        )
    cert = ok(r, 201)
    assert r.headers["etag"] == 'W/"1"'
    assert cert["name"] == "Halal"
    assert (cert["status"], cert["status_label"], cert["days_to_expiry"]) == (
        "expiring",
        "Expiring soon",
        19,
    )
    assert cert["issuer_name"] == "Synthetic Halal Council"
    assert cert["markets"] == ["GCC", "MY"]
    assert cert["document_filename"] == "cert.pdf"
    assert cert["requirement_codes"] == ["HALAL"]


@pytest.mark.parametrize(
    ("body", "status", "error"),
    [
        (
            {"certificate_type": "halal", "valid_from": "2027-01-01", "valid_to": "2026-01-01"},
            422,
            None,
        ),
        ({"certificate_type": "unknown"}, 422, None),
        ({"certificate_type": "sds", "language": "english"}, 422, None),
        ({"certificate_type": "sds", "markets": ["E1"]}, 422, None),
        (
            {"certificate_type": "halal", "issuer_party_id": str(uuid.uuid4())},
            422,
            "issuer_not_found",
        ),
        (
            {"certificate_type": "halal", "document_id": str(uuid.uuid4())},
            422,
            "document_not_found",
        ),
    ],
)
async def test_certificate_validation(
    client: httpx.AsyncClient,
    ws: Workspace,
    body: dict[str, object],
    status: int,
    error: str | None,
) -> None:
    p = await product(client, ws)
    r = await client.post(f"{PRODUCTS}/{p['id']}/certificates", json=body, headers=ws.headers())
    assert r.status_code == status, r.text
    if error:
        assert code(r) == error


async def test_status_per_type_takes_the_best_live_certificate(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    with clock.frozen_at(NOW):
        old = await certificate(client, ws, p["id"], valid_to="2026-10-31")
        new = await certificate(client, ws, p["id"], valid_to="2028-01-31")
        await certificate(client, ws, p["id"], certificate_type="sds", valid_to=None)
        await certificate(
            client, ws, p["id"], certificate_type="iso", valid_from="2027-01-01", valid_to=None
        )
        page = ok(await client.get(f"{PRODUCTS}/{p['id']}/certificates", headers=ws.headers()))
    assert {c["id"]: c["status"] for c in page["items"]}[str(old["id"])] == "expired"
    summary = {s["certificate_type"]: s for s in page["summary"]}
    assert summary["halal"]["certificate_id"] == new["id"]
    assert summary["halal"]["status"] == "active"
    assert summary["sds"]["status"] == "active"
    assert summary["sds"]["valid_to"] is None
    assert summary["iso"]["status"] == "not_yet_valid"
    expiring = ok(
        await client.get(
            f"{PRODUCTS}/{p['id']}/certificates?expires_before=2026-12-31&certificate_type=halal",
            headers=ws.headers(),
        )
    )
    assert [c["id"] for c in expiring["items"]] == [old["id"]]


async def test_expiry_reminders_raise_a_task_and_an_event(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await client.patch(f"{API}/workspace", json={"timezone": "Asia/Kolkata"}, headers=ws.headers())
    p = await product(client, ws)
    with clock.frozen_at(NOW):
        cert = await certificate(client, ws, p["id"], valid_to="2027-01-15", number="HC-1")
    cid = str(cert["id"])
    timers = await _timers(ws, cid)
    # 60 days before is already past; 30, 7 and 0 days at 09:00 Asia/Kolkata.
    assert [t.payload["offset"] for t in timers] == [30, 7, 0]
    assert timers[0].due_at == datetime(2026, 12, 16, 3, 30, tzinfo=UTC)
    assert timers[0].kind == "product_certificate.expiry"

    service = TimerDispatchService(ws.sessions)
    at = datetime(2026, 12, 16, 4, 0, tzinfo=UTC)
    with clock.frozen_at(at):
        # The reminder (and the product's search indexing timer, also due).
        assert (await service.fire_due(sys_ctx(ws), now=at)).fired >= 1
        assert (await service.fire_due(sys_ctx(ws), now=at)).fired == 0
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        tasks = list(
            (await s.execute(select(Task).where(Task.record_id == uuid.UUID(cid)))).scalars()
        )
        events = list(
            (
                await s.execute(
                    select(DomainEvent).where(
                        DomainEvent.subject_id == uuid.UUID(cid),
                        DomainEvent.type == "product_certificate.expiring",
                    )
                )
            ).scalars()
        )
    assert len(tasks) == 1
    assert tasks[0].record_type == "product_certificate"
    assert tasks[0].title == f"Renew Halal for {p['sku']} (expires 15 Jan 2027)"
    assert tasks[0].source == "timer"
    assert events[0].payload["days_left"] == 30
    # The task is on the certificate's record: GET /tasks finds it there.
    listed = ok(
        await client.get(
            f"{API}/tasks?subject_type=product_certificate&subject_id={cid}", headers=ws.headers()
        )
    )
    assert [t["id"] for t in listed["items"]] == [str(tasks[0].id)]

    # A new expiry date reschedules; the old reminders find the date changed and do nothing.
    with clock.frozen_at(at):
        r = await client.patch(
            f"{PRODUCTS}/{p['id']}/certificates/{cid}",
            json={"valid_to": "2028-03-31"},
            headers={**ws.headers(), **match(cert["version"])},
        )
        assert r.status_code == 200, r.text
    later = datetime(2027, 1, 16, 4, 0, tzinfo=UTC)
    with clock.frozen_at(later):
        report = await service.fire_due(sys_ctx(ws), now=later)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        count = len(
            list((await s.execute(select(Task).where(Task.record_id == uuid.UUID(cid)))).scalars())
        )
    assert count == 1
    assert report.fired >= 0
    pending = await _timers(ws, cid)
    assert {t.payload["valid_to"] for t in pending} >= {"2028-03-31"}


async def test_an_expired_certificate_reminds_now_and_archiving_stops_reminders(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    with clock.frozen_at(NOW):
        expired = await certificate(client, ws, p["id"], valid_to="2026-11-01")
        assert expired["status"] == "expired"
        report = await TimerDispatchService(ws.sessions).fire_due(sys_ctx(ws), now=NOW)
        assert report.fired >= 1
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        task = (
            await s.execute(select(Task).where(Task.record_id == uuid.UUID(str(expired["id"]))))
        ).scalar_one()
    assert "expired on 01 Nov 2026" in task.title

    with clock.frozen_at(NOW):
        live = await certificate(client, ws, p["id"], valid_to="2027-09-30")
    assert len(await _timers(ws, str(live["id"]))) == 4
    url = f"{PRODUCTS}/{p['id']}/certificates/{live['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    r = await client.delete(url, headers={**ws.headers(), **match(live["version"])})
    assert r.status_code == 204
    assert await _timers(ws, str(live["id"])) == []
    assert len(await _timers(ws, str(live["id"]), "cancelled")) == 4
    archived = ok(await client.get(url, headers=ws.headers()))
    assert archived["archived_at"] is not None
    again = await client.patch(url, json={"notes": "x"}, headers={**ws.headers(), **match(2)})
    assert (again.status_code, code(again)) == (409, "subject_archived")
    page = ok(await client.get(f"{PRODUCTS}/{p['id']}/certificates", headers=ws.headers()))
    assert str(live["id"]) not in {c["id"] for c in page["items"]}


async def test_update_concurrency_and_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    cert = await certificate(client, ws, p["id"])
    url = f"{PRODUCTS}/{p['id']}/certificates/{cert['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(url, json={"notes": "x"}, headers={**ws.headers(), **match(9)})
    assert stale.status_code == 412
    bad = await client.patch(
        url, json={"valid_from": "2028-01-01"}, headers={**ws.headers(), **match(1)}
    )
    assert (bad.status_code, code(bad)) == (422, "validity_order")
    done = ok(
        await client.patch(
            url,
            json={"name": "Halal (site)", "markets": None, "notes": "Renewed"},
            headers={**ws.headers(), **match(1)},
        )
    )
    assert (done["name"], done["markets"], done["version"]) == ("Halal (site)", [], 2)


async def test_permissions_and_tenants(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await product(client, ws)
    cert = await certificate(client, ws, p["id"])
    viewer = await ws.add_member(Role.VIEWER)
    assert (
        await client.get(f"{PRODUCTS}/{p['id']}/certificates", headers=viewer)
    ).status_code == 200
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/certificates", json={"certificate_type": "gmp"}, headers=viewer
    )
    assert r.status_code == 403
    purchasing = await ws.add_member(Role.PURCHASING)
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/certificates", json={"certificate_type": "gmp"}, headers=purchasing
    )
    assert r.status_code == 201
    url = f"{PRODUCTS}/{p['id']}/certificates/{cert['id']}"
    assert (await client.get(url, headers=other_ws.headers())).status_code == 404
    r = await client.patch(url, json={"notes": "x"}, headers={**other_ws.headers(), **match(1)})
    assert r.status_code == 404
