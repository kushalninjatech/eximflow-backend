"""KYC files with expiry (ADR 0131): typed files on a party, status valid/expiring/expired, the
party's KYC status, reminder timers that raise a task and a notification, and access rules."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.notification import Notification
from app.models.outbox import Timer
from app.models.task import Task
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.conftest import Workspace
from tests.integration.masters.support import (
    API,
    customer,
    member_headers,
    ok,
    problem,
    with_etag,
)
from tests.synthetic_documents import pdf

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)


def _kyc(party_id: str) -> str:
    return f"{API}/parties/{party_id}/kyc-documents"


async def _upload(client: httpx.AsyncClient, ws: Workspace, party_id: str) -> str:
    r = await client.post(
        f"{API}/files",
        files={
            "file": ("trade-licence.pdf", pdf([["TRADE LICENCE", "synthetic"]]), "application/pdf")
        },
        data={"subject_type": "party", "subject_id": party_id},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["document_id"])


async def _add(
    client: httpx.AsyncClient, ws: Workspace, party_id: str, **body: Any
) -> dict[str, Any]:
    return await ok(await client.post(_kyc(party_id), json=body, headers=ws.headers()), 201)


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def test_kyc_files_status_and_the_partys_kyc_status(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    buyer = await customer(client, ws)
    empty = await ok(await client.get(_kyc(buyer), headers=ws.headers()))
    assert empty["kyc_status"] == "none"
    with clock.frozen_at(NOW):
        document_id = await _upload(client, ws, buyer)
        key = {"Idempotency-Key": f"kyc-{uuid.uuid4()}"}
        body = {
            "kind": "trade_licence",
            "number": "TL-2026-0042",
            "issuer": "Synthetic Free Zone Authority",
            "issuing_country": "ae",
            "issued_on": "2025-12-20",
            "expires_on": "2027-06-30",
            "document_id": document_id,
        }
        first = await ok(
            await client.post(_kyc(buyer), json=body, headers={**ws.headers(), **key}), 201
        )
        again = await ok(
            await client.post(_kyc(buyer), json=body, headers={**ws.headers(), **key}), 201
        )
        assert again["id"] == first["id"]
        assert first["status"] == "valid"
        assert first["kind_label"] == "Trade licence"
        assert first["issuing_country"] == "AE"
        status = await ok(await client.get(_kyc(buyer), headers=ws.headers()))
        assert status["kyc_status"] == "valid"
        soon = await _add(client, ws, buyer, kind="bank_letter", expires_on="2026-12-20")
        assert soon["status"] == "expiring"
        assert soon["days_to_expiry"] == 19
        assert (await ok(await client.get(_kyc(buyer), headers=ws.headers())))[
            "kyc_status"
        ] == "expiring"
        lapsed = await _add(client, ws, buyer, kind="identity_document", expires_on="2026-11-01")
        assert lapsed["status"] == "expired"
        listing = await ok(await client.get(_kyc(buyer), headers=ws.headers()))
        assert listing["kyc_status"] == "expired"
        assert listing["kyc_status_label"] == "Expired"
        # Without an expiry date a file is simply valid.
        open_ended = await _add(client, ws, buyer, kind="beneficial_ownership")
        assert open_ended["status"] == "valid"
        across = await ok(
            await client.get(
                f"{API}/kyc-documents", params={"status": "expiring"}, headers=ws.headers()
            )
        )
        assert [x["id"] for x in across["items"] if x["party_id"] == buyer] == [
            lapsed["id"],
            soon["id"],
        ]
        expired = await ok(
            await client.get(
                f"{API}/kyc-documents", params={"status": "expired"}, headers=ws.headers()
            )
        )
        assert lapsed["id"] in {x["id"] for x in expired["items"]}
        assert soon["id"] not in {x["id"] for x in expired["items"]}
        valid = await ok(
            await client.get(
                f"{API}/kyc-documents",
                params={"status": "valid", "party_id": buyer},
                headers=ws.headers(),
            )
        )
        assert {x["id"] for x in valid["items"]} == {first["id"], open_ended["id"]}


async def test_kyc_validation_if_match_and_archive(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    buyer = await customer(client, ws)
    problem(
        await client.post(_kyc(buyer), json={"kind": "trade_licence"}, headers=ws.headers()),
        422,
        "kyc_expiry_required",
    )
    problem(
        await client.post(
            _kyc(buyer),
            json={"kind": "bank_letter", "document_id": str(uuid.uuid4())},
            headers=ws.headers(),
        ),
        422,
        "kyc_document_not_found",
    )
    problem(
        await client.post(
            _kyc(buyer),
            json={"kind": "bank_letter", "issued_on": "2026-05-01", "expires_on": "2026-04-01"},
            headers=ws.headers(),
        ),
        422,
    )
    row = await _add(client, ws, buyer, kind="bank_letter", expires_on="2030-01-31")
    url = f"{_kyc(buyer)}/{row['id']}"
    assert (await client.patch(url, json={"number": "X"}, headers=ws.headers())).status_code == 428
    assert (
        await client.patch(url, json={"number": "X"}, headers=with_etag(ws.headers(), 4))
    ).status_code == 412
    edited = await ok(
        await client.patch(url, json={"number": "BL-1"}, headers=with_etag(ws.headers(), 1))
    )
    assert edited["number"] == "BL-1"
    assert (await client.delete(url, headers=with_etag(ws.headers(), 2))).status_code == 204
    problem(
        await client.patch(url, json={"number": "X"}, headers=with_etag(ws.headers(), 3)),
        409,
        "subject_archived",
    )
    assert (await ok(await client.get(_kyc(buyer), headers=ws.headers())))["kyc_status"] == "none"
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        timers = list(
            (
                await s.execute(select(Timer).where(Timer.subject_id == uuid.UUID(row["id"])))
            ).scalars()
        )
    assert timers
    assert {t.status for t in timers} == {"cancelled"}
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": buyer},
            headers=ws.headers(),
        )
    )
    assert any(e["summary"].startswith("KYC file") for e in history["items"])


async def test_expiry_reminders_raise_a_task_and_notify_master_data_keepers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sales, _ = await member_headers(client, ws, Role.SALES)
    viewer, _ = await member_headers(client, ws, Role.VIEWER)
    buyer = await customer(client, ws, "Kyc Buyer")
    with clock.frozen_at(NOW):
        row = await _add(client, ws, buyer, kind="import_export_licence", expires_on="2027-01-15")
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        timers = list(
            (
                await s.execute(
                    select(Timer)
                    .where(Timer.subject_id == uuid.UUID(row["id"]), Timer.status == "pending")
                    .order_by(Timer.due_at)
                )
            ).scalars()
        )
    # 60 days before is already past: 30, 7 and 0 days at 09:00 workspace time (UTC here).
    assert [t.payload["offset"] for t in timers] == [30, 7, 0]
    assert timers[0].due_at == datetime(2026, 12, 16, 9, 0, tzinfo=UTC)
    at = datetime(2026, 12, 16, 9, 30, tzinfo=UTC)
    service = TimerDispatchService(ws.sessions)
    with clock.frozen_at(at):
        assert (await service.fire_due(_ctx(ws), now=at)).fired == 1
        assert (await service.fire_due(_ctx(ws), now=at)).fired == 0
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        tasks = list(
            (await s.execute(select(Task).where(Task.subject_id == uuid.UUID(row["id"])))).scalars()
        )
        notes = list(
            (
                await s.execute(
                    select(Notification).where(
                        Notification.kind == "expiry_reminder",
                        Notification.subject_id == uuid.UUID(buyer),
                    )
                )
            ).scalars()
        )
    assert len(tasks) == 1
    assert tasks[0].record_type == "party"
    assert str(tasks[0].record_id) == buyer
    assert "Import/export licence expires on 15 Jan 2027" in tasks[0].title
    assert tasks[0].due_at == datetime(2027, 1, 15, tzinfo=UTC)
    assert notes
    bell = await ok(await client.get(f"{API}/notifications", headers=sales))
    mine = [n for n in bell["items"] if n["kind"] == "expiry_reminder"]
    assert mine
    assert "expires in 30 days" in mine[0]["title"]
    viewer_bell = await ok(await client.get(f"{API}/notifications", headers=viewer))
    assert not [n for n in viewer_bell["items"] if n["kind"] == "expiry_reminder"]
    # A new expiry date re-schedules; the old reminders go stale.
    url = f"{_kyc(buyer)}/{row['id']}"
    with clock.frozen_at(at):
        await ok(
            await client.patch(
                url, json={"expires_on": "2027-12-31"}, headers=with_etag(ws.headers(), 1)
            )
        )
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        pending = list(
            (
                await s.execute(
                    select(Timer).where(
                        Timer.subject_id == uuid.UUID(row["id"]), Timer.status == "pending"
                    )
                )
            ).scalars()
        )
    assert {t.payload["expires_on"] for t in pending} == {"2027-12-31"}
    assert len(pending) == 4
    assert min(t.due_at for t in pending).date() == date(2027, 12, 31) - timedelta(days=60)


async def test_kyc_permissions_isolation_and_archived_parties(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    buyer = await customer(client, ws)
    row = await _add(client, ws, buyer, kind="credit_report")
    viewer, _ = await member_headers(client, ws, Role.VIEWER)
    assert (await client.get(f"{_kyc(buyer)}/{row['id']}", headers=viewer)).status_code == 200
    assert (
        await client.post(_kyc(buyer), json={"kind": "other"}, headers=viewer)
    ).status_code == 403
    assert (await client.get(_kyc(buyer), headers=other_ws.headers())).status_code == 404
    assert (
        await client.get(f"{_kyc(buyer)}/{row['id']}", headers=other_ws.headers())
    ).status_code == 404
    theirs = await ok(await client.get(f"{API}/kyc-documents", headers=other_ws.headers()))
    assert row["id"] not in {x["id"] for x in theirs["items"]}
    party = await ok(await client.get(f"{API}/parties/{buyer}", headers=ws.headers()))
    await client.delete(f"{API}/parties/{buyer}", headers=with_etag(ws.headers(), party["version"]))
    problem(
        await client.post(_kyc(buyer), json={"kind": "other"}, headers=ws.headers()),
        409,
        "subject_archived",
    )
