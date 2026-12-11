"""Migration 0887 (#876): `bank_charge_disputes` with forced RLS, its CHECKs (outcome, currency,
the refunded amount matching the outcome), the one-live-answer unique partial index and the entity
trigger; upgrade → downgrade → upgrade on a database of its own."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import PrivateStack, Workspace, provision_workspace
from tests.integration.payments.support import NOW, payment

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
REVISION = "0887"
TABLE = "bank_charge_disputes"


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _scalar(engine: AsyncEngine, sql: str, **params: Any) -> Any:
    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)


async def _has_table(engine: AsyncEngine) -> bool:
    return bool(
        await _scalar(engine, "SELECT count(*) FROM pg_tables WHERE tablename = :t", t=TABLE)
    )


async def _insert(
    ws: Workspace,
    payment_id: uuid.UUID,
    outcome: str,
    amount: str | None,
    *,
    currency: str = "USD",
    archived: bool = False,
) -> uuid.UUID:
    """Insert an answer without `entity_id` (the trigger sets it); one transaction."""
    row_id = uuid.uuid4()
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                f"INSERT INTO {TABLE} (id, tenant_id, payment_id, outcome, currency,"
                " refunded_amount, answered_on, archived_at, version)"
                " VALUES (:id, :t, :p, :o, :c, CAST(:a AS numeric), DATE '2026-12-05',"
                " CASE WHEN :arch THEN now() END, 1)"
            ),
            {
                "id": row_id,
                "t": ws.tenant_id,
                "p": payment_id,
                "o": outcome,
                "c": currency,
                "a": Decimal(amount) if amount is not None else None,
                "arch": archived,
            },
        )
    return row_id


async def test_round_trip(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    ws = await provision_workspace(private_stack.api_sessions)
    transport = httpx.ASGITransport(app=private_stack.app(), raise_app_exceptions=False)
    with clock.frozen_at(NOW):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            made = await payment(client, ws, "10000.00", bank_charges="45.00")
            second = await payment(client, ws, "5000.00", bank_charges="20.00")
    payment_id = uuid.UUID(made["id"])

    # Upgraded (head): the table, forced RLS, the policy, the index, the trigger.
    assert await _has_table(engine)
    async with engine.connect() as conn:
        rls = (
            await conn.execute(
                text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t"),
                {"t": TABLE},
            )
        ).one()
        policies = (
            await conn.execute(
                text("SELECT policyname FROM pg_policies WHERE tablename = :t"), {"t": TABLE}
            )
        ).all()
        unique = await conn.scalar(
            text(
                "SELECT indexdef FROM pg_indexes"
                " WHERE indexname = 'uq_bank_charge_disputes_payment_live'"
            )
        )
        trigger = await conn.scalar(
            text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_bank_charge_disputes_entity'")
        )
    assert tuple(rls) == (True, True)
    assert [p[0] for p in policies] == ["tenant_isolation"]
    assert "UNIQUE" in str(unique)
    assert "(tenant_id, payment_id)" in str(unique)
    assert "archived_at IS NULL" in str(unique)
    assert trigger == 1

    # The CHECKs: the amount must match the outcome; the outcome and currency are checked.
    bad = (
        ("declined", "5", "USD"),
        ("refunded", None, "USD"),
        ("refunded", "0", "USD"),
        ("refunded", "-1", "USD"),
        ("pending", None, "USD"),
        ("declined", None, "usd"),
    )
    for outcome, amount, currency in bad:
        with pytest.raises(DBAPIError):
            await _insert(ws, payment_id, outcome, amount, currency=currency)

    # An archived answer, then a live one: fine; a second live one fails.
    await _insert(ws, payment_id, "declined", None, archived=True)
    live = await _insert(ws, payment_id, "refunded", "21.35")
    with pytest.raises(DBAPIError):
        await _insert(ws, payment_id, "declined", None)
    # Another receipt has its own live answer.
    await _insert(ws, uuid.UUID(second["id"]), "declined", None)

    # The row inserted without entity_id took the receipt's entity.
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        got = (
            await s.execute(
                text(
                    f"SELECT d.entity_id, p.entity_id FROM {TABLE} d"
                    " JOIN payments_received p ON p.id = d.payment_id WHERE d.id = :i"
                ),
                {"i": live},
            )
        ).one()
    assert got[0] is not None
    assert got[0] == got[1]

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision(REVISION)
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)  # re-chained at each train: never a literal id
    try:
        await asyncio.to_thread(command.downgrade, cfg, below)
        assert not await _has_table(engine)
        gone = await _scalar(
            engine,
            "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_bank_charge_disputes_entity'",
        )
        assert gone == 0
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _has_table(engine)
    await _insert(ws, payment_id, "refunded", "21.35")
