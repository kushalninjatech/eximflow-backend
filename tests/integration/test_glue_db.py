"""Migration 0020 on Postgres (ADR 0040-0042): model parity, every cross-module foreign key with
its ON DELETE rule, what RESTRICT and SET NULL do, typed approval subjects, the maintenance
functions and the sent-key table's isolation."""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import select, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.session import system_session, tenant_session
from app.models.approval import Approval
from app.models.delivery import OutboundSend
from app.models.message import MessageThread
from app.services.maintenance_service import MaintenanceService
from tests.integration.conftest import ROOT, Workspace
from tests.integration.links_support import new_sales_order, new_shipment


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("m0020", ROOT / "alembic/versions/0020_glue.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M0020 = _migration()
FOREIGN_KEYS: tuple[tuple[str, str, str, str, str], ...] = M0020.FOREIGN_KEYS
TOUCHED = {t for t, *_ in FOREIGN_KEYS} | {
    "outbound_sends",
    "shipment_doc_requirements",
    "timers",
    "message_keys",
    "feedback",
}


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def add(ws: Workspace, row: object) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(row)
        await s.flush()


def _diff(connection: Connection) -> list[Any]:
    mc = MigrationContext.configure(connection, opts={"compare_type": True})

    def touches(d: object) -> bool:
        for entry in d if isinstance(d, list) else [d]:
            for part in entry if isinstance(entry, tuple) else (entry,):
                if isinstance(part, str) and part in TOUCHED:
                    return True
                name = getattr(part, "name", None)
                table = getattr(getattr(part, "table", None), "name", None)
                if name in TOUCHED or table in TOUCHED:
                    return True
        return False

    return [d for d in compare_metadata(mc, Base.metadata) if touches(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []


@pytest.mark.parametrize(
    ("table", "column", "ref", "ref_column", "ondelete"),
    FOREIGN_KEYS,
    ids=[f"{t}.{c}" for t, c, *_ in FOREIGN_KEYS],
)
async def test_every_cross_module_link_is_a_validated_foreign_key(
    owner_engine: AsyncEngine, table: str, column: str, ref: str, ref_column: str, ondelete: str
) -> None:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT c.confdeltype::text, c.convalidated, rt.relname, ra.attname"
                    " FROM pg_constraint c"
                    " JOIN pg_class t ON t.oid = c.conrelid"
                    " JOIN pg_class rt ON rt.oid = c.confrelid"
                    " JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]"
                    " JOIN pg_attribute ra ON ra.attrelid = c.confrelid AND ra.attnum = c.confkey[1]"
                    " WHERE c.contype = 'f' AND t.relname = :t AND a.attname = :c"
                ),
                {"t": table, "c": column},
            )
        ).one()
    rule = {"r": "RESTRICT", "n": "SET NULL", "c": "CASCADE"}[row[0]]
    assert (rule, row[1], row[2], row[3]) == (ondelete, True, ref, ref_column)
    assert rule != "CASCADE"  # business records are never cascaded away


async def test_a_link_to_a_missing_record_is_refused(ws: Workspace) -> None:
    thread = MessageThread(
        tenant_id=ws.tenant_id, channel="email", provider="gmail", shipment_id=uuid.uuid4()
    )
    with pytest.raises(IntegrityError, match="fk_message_threads_shipment_id_shipments"):
        await add(ws, thread)


async def test_restrict_keeps_a_shipment_that_records_point_at(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    shipment = await new_shipment(client, ws)
    with pytest.raises(IntegrityError):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(text("DELETE FROM shipments WHERE id = :id"), {"id": shipment})


async def test_set_null_unlinks_a_conversation_when_its_order_goes(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    order = await new_sales_order(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        thread = MessageThread(
            tenant_id=ws.tenant_id, channel="email", provider="gmail", order_id=order
        )
        s.add(thread)
        await s.flush()
        thread_id = thread.id
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("DELETE FROM sales_order_lines WHERE sales_order_id = :id"), {"id": order}
        )
        await s.execute(text("DELETE FROM sales_orders WHERE id = :id"), {"id": order})
    async with tenant_session(ctx(ws), ws.sessions) as s:
        kept = await s.get(MessageThread, thread_id)
        assert kept is not None
        assert kept.order_id is None


async def test_typed_approval_subjects_must_exist_and_are_kept(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    def approval(subject_type: str | None, subject_id: uuid.UUID | None) -> Approval:
        return Approval(
            tenant_id=ws.tenant_id,
            automation="follow_ups",
            action_type="finalize_document",
            summary="Synthetic",
            subject_type=subject_type,
            subject_id=subject_id,
            payload={},
            reasoning={},
            route="require_approval",
            route_reason="no_policy",
            status="pending",
        )

    with pytest.raises(IntegrityError, match="fk_approvals_subject_shipment_id_shipments"):
        await add(ws, approval("shipment", uuid.uuid4()))
    # Untyped subjects stay free-form.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(approval("thread", uuid.uuid4()))
        await s.flush()
    shipment = await new_shipment(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = approval("shipment", shipment)
        s.add(row)
        await s.flush()
        await s.refresh(row)
        assert row.subject_shipment_id == shipment
        assert row.subject_document_id is None


# ---------------------------------------------------------------- sent keys


async def test_sent_keys_are_unique_per_tenant_and_isolated(
    ws: Workspace, other_ws: Workspace
) -> None:
    now = clock.now()

    def row(w: Workspace) -> OutboundSend:
        return OutboundSend(
            tenant_id=w.tenant_id,
            idempotency_key="approval:x",
            channel="email",
            status="sending",
            attempts=1,
            started_at=now,
        )

    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(row(ws))
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        s.add(row(other_ws))  # same key, other tenant: fine
    with pytest.raises(IntegrityError):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            s.add(row(ws))
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        seen = (await s.execute(select(OutboundSend.tenant_id))).scalars().all()
    assert set(seen) == {other_ws.tenant_id}


@pytest.mark.parametrize(
    "values",
    [
        {"status": "sent", "sent_at": None},
        {"status": "whenever"},
        {"attempts": 0},
    ],
)
async def test_sent_key_constraints(ws: Workspace, values: dict[str, Any]) -> None:
    data: dict[str, Any] = {
        "tenant_id": ws.tenant_id,
        "idempotency_key": f"k-{uuid.uuid4()}",
        "channel": "email",
        "status": "sending",
        "attempts": 1,
        "started_at": clock.now(),
        **values,
    }
    with pytest.raises(IntegrityError):
        await add(ws, OutboundSend(**data))


# ---------------------------------------------------------------- maintenance functions


async def test_partitions_are_created_for_every_partitioned_table(ws: Workspace) -> None:
    far = datetime(2041, 3, 15, tzinfo=UTC)
    service = MaintenanceService(ws.sessions)
    created = await service.ensure_partitions(now=far)
    assert set(created) == {
        "ensure_ai_log_partitions",
        "ensure_message_partitions",
        "ensure_log_partitions",
        "ensure_ai_usage_partitions",
        "ensure_desk_turn_partitions",
        "ensure_shadow_partitions",
    }
    assert created["ensure_shadow_partitions"] == 4  # shadow_runs, 4 months
    assert created["ensure_log_partitions"] == 8  # audit_log + domain_events, 4 months each
    assert created["ensure_ai_usage_partitions"] == 4  # ai_usage_events (migration 0123)
    again = await service.ensure_partitions(now=far)
    assert set(again.values()) == {0}
    async with system_session(ws.sessions) as s:
        names = set(
            (
                await s.execute(
                    text("SELECT relname FROM pg_class WHERE relname LIKE '%\\_p2041%'")
                )
            ).scalars()
        )
    for table in (
        "audit_log",
        "domain_events",
        "ai_runs",
        "llm_calls",
        "messages",
        "desk_turns",
        "shadow_runs",
    ):
        assert f"{table}_p204103" in names, table
        assert f"{table}_p204106" in names, table


async def test_a_month_already_in_the_default_partition_is_left_there(ws: Workspace) -> None:
    # This month's audit rows live in audit_log_default (every test writes some): skipped.
    this_month = clock.now().date().replace(day=1)
    async with system_session(ws.sessions) as s:
        created = (
            await s.execute(text("SELECT ensure_log_partitions(:d, 1)"), {"d": this_month})
        ).scalar_one()
        exists = (
            await s.execute(
                text("SELECT to_regclass(:n) IS NOT NULL"),
                {"n": f"audit_log_p{this_month:%Y%m}"},
            )
        ).scalar_one()
    assert (created, exists) == (0, False)


async def test_partition_functions_refuse_silly_ranges(ws: Workspace) -> None:
    with pytest.raises(DBAPIError, match="p_months"):
        async with system_session(ws.sessions) as s:
            await s.execute(text("SELECT ensure_log_partitions(DATE '2030-01-01', 99)"))


async def test_purge_removes_expired_keys_and_old_webhooks_across_tenants(
    ws: Workspace, other_ws: Workspace, owner_engine: AsyncEngine
) -> None:
    now = clock.now()
    for w in (ws, other_ws):
        async with tenant_session(ctx(w), w.sessions) as s:
            for key, expires in (
                ("old", now - timedelta(hours=1)),
                ("live", now + timedelta(hours=1)),
            ):
                await s.execute(
                    text(
                        "INSERT INTO idempotency_keys (id, tenant_id, key, method, path,"
                        " request_hash, response_status, response_body, expires_at)"
                        " VALUES (gen_random_uuid(), :t, :k, 'POST', '/x', 'h', 201, '{}', :e)"
                    ),
                    {"t": w.tenant_id, "k": f"{key}-{uuid.uuid4()}", "e": expires},
                )
    old_event = f"evt_{uuid.uuid4().hex}"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO webhook_events (id, source, event_id, status, body_sha256,"
                " received_at, attempts) VALUES (gen_random_uuid(), 'composio', :e, 'processed',"
                " :h, :r, 1)"
            ),
            {"e": old_event, "h": "0" * 64, "r": now - timedelta(days=45)},
        )
    report = await MaintenanceService(ws.sessions).purge(now=now)
    assert report.idempotency_keys >= 2
    assert report.webhook_events >= 1
    for w in (ws, other_ws):
        async with tenant_session(ctx(w), w.sessions) as s:
            keys = (await s.execute(text("SELECT key FROM idempotency_keys"))).scalars().all()
        assert keys
        assert all(k.startswith("live-") for k in keys)
    async with owner_engine.connect() as conn:
        gone = (
            await conn.execute(
                text("SELECT count(*) FROM webhook_events WHERE event_id = :e"), {"e": old_event}
            )
        ).scalar_one()
    assert gone == 0


async def test_the_app_role_still_cannot_delete_webhook_events_directly(ws: Workspace) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with system_session(ws.sessions) as s:
            await s.execute(text("DELETE FROM webhook_events"))


async def test_ai_log_partitions_skip_a_month_with_rows_in_default(ws: Workspace) -> None:
    """Rows dated in a month without a partition sit in the DEFAULT partition; creating that
    month later is skipped instead of failing the whole maintenance run (ADR 0042)."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "INSERT INTO ai_runs (id, created_at, tenant_id, workflow, node, task, tier,"
                " prompt_id, prompt_version, prompt_hash, trace_id) VALUES (gen_random_uuid(),"
                " TIMESTAMPTZ '2045-05-10 00:00:00+00', :t, 'w', 'n', 't', 'fast', 'p', '1',"
                " 'h', 'tr')"
            ),
            {"t": ws.tenant_id},
        )
    async with system_session(ws.sessions) as s:
        created = (
            await s.execute(text("SELECT ensure_ai_log_partitions(DATE '2045-05-01', 2)"))
        ).scalar_one()
        names = set(
            (
                await s.execute(
                    text("SELECT relname FROM pg_class WHERE relname LIKE '%\\_p20450%'")
                )
            ).scalars()
        )
    assert "ai_runs_p204505" not in names  # rows in DEFAULT: skipped
    assert {"llm_calls_p204505", "ai_runs_p204506", "llm_calls_p204506"} <= names
    assert created == 3
