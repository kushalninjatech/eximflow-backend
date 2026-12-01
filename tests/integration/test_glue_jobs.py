"""Background plumbing on Postgres (ADR 0042): timer attempts and parking, the quotation expiry
handler, the tenant maintenance sweep (risk refresh, stuck renders), field feedback in the
learning table, the Operations summary and the activity display lines."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, text

from app.clients.queue.fake import FakeTaskQueue
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Feedback
from app.models.audit import DomainEvent
from app.models.document import Document
from app.models.outbox import Timer
from app.repositories.document import DocumentRepositories
from app.repositories.reliability import TimerRepository
from app.repositories.unit_of_work import UnitOfWork
from app.schemas.document import FieldCorrectionIn
from app.services.document_field_service import DocumentFieldService
from app.services.document_service import RENDER_TASK
from app.services.maintenance_service import MaintenanceService
from app.services.timer_dispatch_service import RetryPolicy, TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry, TimerJob
from tests.integration.conftest import Workspace
from tests.integration.links_support import new_shipment
from tests.integration.orders_support import QT, line, master, sent_quotation
from tests.integration.shipments.conftest import add_booking, add_line


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


# ---------------------------------------------------------------- timers


async def test_a_failing_timer_backs_off_then_parks(ws: Workspace) -> None:
    now = clock.now()
    subject = uuid.uuid4()
    async with tenant_session(ctx(ws), ws.sessions) as s:
        timer = await TimerRepository(s).schedule(
            tenant_id=ws.tenant_id,
            kind="synthetic.flaky",
            subject_type="synthetic",
            subject_id=subject,
            due_at=now,
        )
        timer_id = timer.id

    async def boom(c: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        raise RuntimeError("carrier portal down")

    registry = TimerHandlerRegistry()
    registry.register("synthetic.flaky", boom)
    service = TimerDispatchService(
        ws.sessions, registry, retry=RetryPolicy(max_attempts=2, backoff_base_s=30)
    )

    first = await service.fire_due(ctx(ws), now=now)
    assert (first.failed, first.parked) == (1, 0)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = await s.get(Timer, timer_id)
        assert row is not None
        assert (row.status, row.attempts) == ("pending", 1)
        assert row.last_error == "RuntimeError: carrier portal down"
        assert row.due_at == now + timedelta(seconds=30)

    assert (await service.fire_due(ctx(ws), now=now + timedelta(seconds=10))).failed == 0
    second = await service.fire_due(ctx(ws), now=now + timedelta(seconds=31))
    assert (second.failed, second.parked) == (1, 1)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = await s.get(Timer, timer_id)
        assert row is not None
        assert (row.status, row.attempts) == ("parked", 2)
        event = (
            await s.execute(
                select(DomainEvent).where(
                    DomainEvent.subject_id == subject, DomainEvent.type == "timer.parked"
                )
            )
        ).scalar_one()
        assert "after 2 failed attempts" in event.payload["line"]
        repo = TimerRepository(s)
        assert [t.id for t in await repo.parked()] == [timer_id]
        assert await repo.release(timer_id, now=now) is True
        assert await repo.release(timer_id, now=now) is False

    # Parked timers are not claimed; a released one runs again with fresh attempts.
    async def ok(c: TenantContext, uow: UnitOfWork, job: TimerJob) -> None:
        assert job.attempts == 0

    healed = TimerHandlerRegistry()
    healed.register("synthetic.flaky", ok)
    report = await TimerDispatchService(ws.sessions, healed).fire_due(ctx(ws), now=now)
    assert report.fired == 1


async def test_quotation_expiry_timer_expires_the_quotation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    m = await master(client, ws)
    q = await sent_quotation(client, ws, m.customer, [line(m.acetone)])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        [timer] = (
            (await s.execute(select(Timer).where(Timer.subject_id == uuid.UUID(q["id"]))))
            .scalars()
            .all()
        )
    assert timer.kind == "quotation.expire"
    later = timer.due_at + timedelta(minutes=1)
    with clock.frozen_at(later):
        report = await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=later)
    assert report.fired >= 1
    r = await client.get(f"{QT}/{q['id']}", headers=ws.headers())
    assert r.json()["status"] == "expired"
    # Firing again changes nothing (idempotent handler, timer already fired).
    with clock.frozen_at(later):
        assert (await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=later)).fired == 0


# ---------------------------------------------------------------- maintenance sweep


async def test_sweep_requeues_stuck_renders_and_refreshes_risk(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await new_shipment(client, ws, etd=(clock.now() + timedelta(days=2)).isoformat())
    async with tenant_session(ctx(ws), ws.sessions) as s:
        doc_id = uuid.uuid4()
        s.add(
            Document(
                id=doc_id,
                tenant_id=ws.tenant_id,
                lineage_id=doc_id,
                document_type_code="CI",
                source="received",
                status="in_review",
                shipment_id=shipment,
                storage_key="k",
                sha256="1" * 64,
                mime_type="application/pdf",
                size_bytes=10,
                original_filename="ci.pdf",
                render_status="pending",
            )
        )
        await s.flush()
        await s.execute(
            text("UPDATE documents SET updated_at = now() - interval '1 hour' WHERE id = :i"),
            {"i": doc_id},
        )
        await s.execute(
            text("UPDATE shipments SET risk_level = 'on_track', risk_reasons = '[]' WHERE id = :i"),
            {"i": shipment},
        )
    queue = FakeTaskQueue()
    report = await MaintenanceService(ws.sessions).sweep_tenant(ctx(ws), queue, now=clock.now())
    assert report.documents_requeued == 1
    assert [(t.task, t.payload) for t in queue.enqueued] == [
        (RENDER_TASK, {"document_id": str(doc_id)})
    ]
    assert report.shipments_checked >= 1
    assert report.risk_changed >= 1  # no confirmed booking two days before ETD
    shipment_row = (await client.get(f"/api/v1/shipments/{shipment}", headers=ws.headers())).json()
    assert shipment_row["risk_level"] == "blocking"
    # Touched: the next sweep within the interval leaves it alone.
    again = await MaintenanceService(ws.sessions).sweep_tenant(
        ctx(ws), FakeTaskQueue(), now=clock.now()
    )
    assert (again.documents_requeued, again.risk_changed) == (0, 0)


async def test_fan_out_enqueues_one_sweep_per_active_tenant(
    ws: Workspace, other_ws: Workspace
) -> None:
    queue = FakeTaskQueue()
    count = await MaintenanceService(ws.sessions).fan_out(queue)
    tenants = {t.ctx.tenant_id for t in queue.enqueued}
    assert {ws.tenant_id, other_ws.tenant_id} <= tenants
    assert count == len(queue.enqueued)


# ---------------------------------------------------------------- operations and activity


async def test_operations_summary(client: httpx.AsyncClient, ws: Workspace) -> None:
    etd = clock.now() + timedelta(days=2)
    sid = await new_shipment(client, ws, etd=etd.isoformat())
    await add_line(client, ws, str(sid))
    booking = await add_booking(client, ws, str(sid))
    si = (clock.now() + timedelta(hours=20)).replace(microsecond=0)
    r = await client.put(
        f"/api/v1/shipments/{sid}/bookings/{booking['id']}/cutoffs/si",
        json={"at": si.isoformat()},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text

    r = await client.get("/api/v1/operations/summary", headers=ws.headers())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    assert body["decisions"]["count"] == 0
    assert body["at_risk"]["count"] >= 1
    risky = body["at_risk"]["shipments"][0]
    assert risky["id"] == str(sid)
    assert risky["risk_label"] in ("Blocking", "Watch")
    assert risky["phase"] == "planning"
    assert risky["tracks"]["ops"]["state"] == "planning"
    phases = {p["phase"]: p["count"] for p in body["phases"]}
    assert list(phases) == [
        "planning",
        "pre_shipment",
        "in_transit",
        "post_shipment",
        "ready_to_close",
        "on_hold",
    ]
    assert phases["planning"] >= 1
    clocks = [c for c in body["next_cutoffs"] if c["shipment_id"] == str(sid)]
    assert clocks
    assert clocks[0]["kind"] == "si"
    assert 0 < clocks[0]["seconds_left"] <= 20 * 3600
    docs = body["documents"]
    assert docs["awaited"] >= 2
    assert (docs["ready"], docs["mismatches"]) == (0, 0)
    receivables = body["receivables"]
    assert receivables["available"] is True
    assert receivables["outstanding"] == []
    assert receivables["message"] == "Nothing is owed to you right now."
    assert body["overnight"]["total"] >= 0
    for event in body["ai_feed"]:
        assert event["line"]
        assert "agent" not in event["line"].lower()

    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get("/api/v1/operations/summary", headers=viewer)).status_code == 200
    r = await client.get(
        "/api/v1/operations/summary", params={"since": "2026-01-01T00:00:00Z"}, headers=ws.headers()
    )
    assert r.json()["overnight"]["since"].startswith("2026-01-01")


async def test_activity_items_have_display_lines(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await new_shipment(client, ws)
    r = await client.get("/api/v1/activity", params={"subject_id": str(sid)}, headers=ws.headers())
    assert r.status_code == 200
    items = r.json()["items"]
    assert items
    assert all(i["line"] and "agent" not in i["line"].lower() for i in items)
    assert any(
        i["line"] == "Shipment created" or i["line"].endswith("Shipment created") for i in items
    )


async def test_field_corrections_land_in_the_feedback_table(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The documents module's correction path writes both rows (ADR 0042)."""

    sid = await new_shipment(client, ws)
    doc_id = uuid.uuid4()
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(
            Document(
                id=doc_id,
                tenant_id=ws.tenant_id,
                lineage_id=doc_id,
                document_type_code="CI",
                source="received",
                status="in_review",
                shipment_id=sid,
                storage_key="k",
                sha256="2" * 64,
                mime_type="application/pdf",
                size_bytes=10,
                original_filename="ci.pdf",
            )
        )
    person = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.HUMAN, actor_id=ws.owner_id)
    async with tenant_session(person, ws.sessions) as s:
        service = DocumentFieldService(person, DocumentRepositories.for_session(s))
        await service.correct(
            doc_id,
            "invoice.number",
            None,
            FieldCorrectionIn(value="INV-0002"),
            expected_version=None,
        )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        [fb] = (
            (await s.execute(select(Feedback).where(Feedback.subject_type == "document_field")))
            .scalars()
            .all()
        )
    assert fb.kind in ("field_confirmed", "field_corrected")
    assert fb.field_correction_id is not None
    assert fb.automation == "document_reading"
    assert fb.diff is not None
    assert fb.diff["field_key"] == "invoice.number"
    assert fb.diff["new_value"] == "INV-0002"
    assert fb.user_id == ws.owner_id
