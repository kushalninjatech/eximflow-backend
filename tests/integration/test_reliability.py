"""Outbox, timers, idempotency records and the scheduler's cross-tenant due-work lookups."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.constants import ActorType, TimerStatus
from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.models.outbox import IdempotencyRecord
from app.repositories.reliability import IdempotencyRepository, OutboxRepository, TimerRepository
from tests.integration.conftest import Workspace

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def test_outbox_enqueue_is_idempotent(ws: Workspace) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = OutboxRepository(s)
        a = await repo.enqueue(
            tenant_id=ws.tenant_id,
            kind="email.send",
            payload={"to": "x"},
            idempotency_key="k1",
            now=NOW,
        )
        b = await repo.enqueue(
            tenant_id=ws.tenant_id,
            kind="email.send",
            payload={"to": "changed"},
            idempotency_key="k1",
            now=NOW,
        )
        assert a.id == b.id
        assert b.payload == {"to": "x"}


async def test_outbox_respects_undo_window_and_cancel(ws: Workspace) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = OutboxRepository(s)
        held = await repo.enqueue(
            tenant_id=ws.tenant_id,
            kind="whatsapp.send",
            payload={},
            idempotency_key="undo-1",
            now=NOW,
            not_before=NOW + timedelta(seconds=30),
        )
        ready = await repo.enqueue(
            tenant_id=ws.tenant_id,
            kind="email.send",
            payload={},
            idempotency_key="ready-1",
            now=NOW,
        )
        due = {i.id for i in await repo.claim_due(now=NOW, limit=10)}
        assert ready.id in due
        assert held.id not in due
        assert await repo.cancel(held.id) is True
        assert await repo.cancel(held.id) is False
        later = {i.id for i in await repo.claim_due(now=NOW + timedelta(minutes=1), limit=10)}
        assert held.id not in later


async def test_two_dispatchers_never_claim_the_same_item(ws: Workspace) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = OutboxRepository(s)
        for i in range(4):
            await repo.enqueue(
                tenant_id=ws.tenant_id,
                kind="email.send",
                payload={},
                idempotency_key=f"p{i}",
                now=NOW,
            )
    async with (
        tenant_session(ctx(ws), ws.sessions) as s1,
        tenant_session(ctx(ws), ws.sessions) as s2,
    ):
        first = {i.id for i in await OutboxRepository(s1).claim_due(now=NOW, limit=2)}
        second = {i.id for i in await OutboxRepository(s2).claim_due(now=NOW, limit=10)}
        assert len(first) == 2
        assert len(second) == 2
        assert first.isdisjoint(second)


async def test_outbox_status_is_constrained(ws: Workspace) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id, kind="x", payload={}, idempotency_key="c", now=NOW
        )
    with pytest.raises(DBAPIError, match="status_valid"):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(text("UPDATE outbox SET status = 'teleported'"))


async def test_timer_dedupe_moves_the_pending_timer(ws: Workspace) -> None:
    subject = uuid.uuid4()
    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = TimerRepository(s)
        a = await repo.schedule(
            tenant_id=ws.tenant_id,
            kind="cutoff.reminder",
            subject_type="shipment",
            subject_id=subject,
            due_at=NOW,
            dedupe_key="si-48h",
        )
        b = await repo.schedule(
            tenant_id=ws.tenant_id,
            kind="cutoff.reminder",
            subject_type="shipment",
            subject_id=subject,
            due_at=NOW + timedelta(hours=2),
            dedupe_key="si-48h",
            payload={"v": 2},
        )
        assert a.id == b.id
        assert b.due_at == NOW + timedelta(hours=2)
        assert len(await repo.pending_for_subject("shipment", subject)) == 1


async def test_timers_claim_fire_and_cancel(ws: Workspace) -> None:
    subject = uuid.uuid4()
    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = TimerRepository(s)
        due = await repo.schedule(
            tenant_id=ws.tenant_id,
            kind="followup.check",
            subject_type="message",
            subject_id=subject,
            due_at=NOW - timedelta(minutes=1),
        )
        await repo.schedule(
            tenant_id=ws.tenant_id,
            kind="followup.check",
            subject_type="message",
            subject_id=subject,
            due_at=NOW + timedelta(hours=1),
        )
        claimed = await repo.claim_due(now=NOW, limit=10)
        assert [t.id for t in claimed] == [due.id]
        await repo.mark_fired(claimed[0], now=NOW)
        assert claimed[0].status == TimerStatus.FIRED
        assert await repo.cancel_for_subject("message", subject) == 1
        assert await repo.pending_for_subject("message", subject) == []


async def test_scheduler_functions_return_only_tenant_ids_with_due_work(
    ws: Workspace, other_ws: Workspace
) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await TimerRepository(s).schedule(
            tenant_id=ws.tenant_id, kind="k", subject_type="x", subject_id=uuid.uuid4(), due_at=NOW
        )
        await OutboxRepository(s).enqueue(
            tenant_id=ws.tenant_id, kind="email.send", payload={}, idempotency_key="due", now=NOW
        )
    async with tenant_session(ctx(other_ws), ws.sessions) as s:
        await TimerRepository(s).schedule(
            tenant_id=other_ws.tenant_id,
            kind="k",
            subject_type="x",
            subject_id=uuid.uuid4(),
            due_at=NOW + timedelta(days=1),
        )

    # The app role, outside any tenant, sees tenant ids only, through the functions.
    async with system_session(ws.sessions) as s:
        timers = await TimerRepository(s).tenants_with_due(now=NOW, max_tenants=100_000)
        outbox = await OutboxRepository(s).tenants_with_due(now=NOW, max_tenants=100_000)
        direct = (await s.execute(text("SELECT count(*) FROM timers"))).scalar_one()
    assert ws.tenant_id in timers
    assert other_ws.tenant_id not in timers
    assert ws.tenant_id in outbox
    assert direct == 0


async def test_idempotency_records_expire(ws: Workspace) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = IdempotencyRepository(s)
        await repo.add(
            IdempotencyRecord(
                tenant_id=ws.tenant_id,
                key="old",
                method="POST",
                path="/x",
                request_hash="h",
                response_status=201,
                response_body={},
                expires_at=NOW - timedelta(seconds=1),
            )
        )
        assert await repo.find_live("old", now=NOW) is None
        assert await repo.purge_expired(now=NOW) == 1
        assert await repo.count() == 0


async def test_audit_log_is_partitioned_and_partitions_are_not_granted(ws: Workspace) -> None:
    async with system_session(ws.sessions) as s:
        parent = (
            await s.execute(text("SELECT relkind::text FROM pg_class WHERE relname = 'audit_log'"))
        ).scalar_one()
        assert parent == "p"
        # Partitions are never granted to the app role: queries must go through the parent (RLS).
        with pytest.raises(DBAPIError, match="permission denied"):
            await s.execute(text("SELECT count(*) FROM audit_log_default"))
