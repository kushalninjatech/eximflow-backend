"""Migration 0874 (#672; the ticket's reserved 0813 moved to 0874): `bank_charge_tariffs` with
forced RLS, its CHECKs, the unique partial index and the entity trigger; the money-at-risk kind
CHECK gains `refund_held` and `bank_overcharge`. The downgrade deletes the items of the two kinds,
restores the CHECK and drops the table; upgrade → downgrade → upgrade on a database of its own."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date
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
from app.models.bank_charge_tariff import BankChargeTariff
from app.models.money_at_risk import MoneyAtRiskItem
from tests.integration.access.test_bank_accounts import company_account
from tests.integration.conftest import PrivateStack, Workspace, provision_workspace
from tests.integration.payments.support import API, NOW, post

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
REVISION = "0874"
TABLE = "bank_charge_tariffs"
KIND_CHECK = "ck_money_at_risk_items_kind_valid"


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _scalar(engine: AsyncEngine, sql: str, **params: Any) -> Any:
    async with engine.connect() as conn:
        return await conn.scalar(text(sql), params)


async def _kind_check(engine: AsyncEngine) -> str:
    return str(
        await _scalar(
            engine,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n",
            n=KIND_CHECK,
        )
    )


async def _has_table(engine: AsyncEngine) -> bool:
    return bool(
        await _scalar(engine, "SELECT count(*) FROM pg_tables WHERE tablename = :t", t=TABLE)
    )


async def _write(ws: Workspace, account_id: uuid.UUID, starts: str, values: str | None) -> None:
    """Insert a USD tariff starting `starts`, then set `values` on it (one transaction)."""
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                f"INSERT INTO {TABLE} (id, tenant_id, bank_account_id, currency,"
                " effective_from, version) VALUES (:id, :t, :a, 'USD', CAST(:d AS date), 1)"
            ),
            {"id": uuid.uuid4(), "t": ws.tenant_id, "a": account_id, "d": starts},
        )
        if values is not None:
            await s.execute(
                text(f"UPDATE {TABLE} SET {values} WHERE effective_from = :d"),
                {"d": date.fromisoformat(starts)},
            )


def _item(ws: Workspace, kind: str) -> MoneyAtRiskItem:
    subject = uuid.uuid4()
    return MoneyAtRiskItem(
        tenant_id=ws.tenant_id,
        item_key=f"{kind}:x:{subject}",
        kind=kind,
        subject_type="x",
        subject_id=subject,
        currency="INR",
        first_amount=Decimal(1),
        last_amount=Decimal(1),
        first_seen_on=date(2026, 12, 1),
        last_seen_on=date(2026, 12, 1),
    )


async def test_round_trip(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    ws = await provision_workspace(private_stack.api_sessions)
    transport = httpx.ASGITransport(app=private_stack.app(), raise_app_exceptions=False)
    with clock.frozen_at(NOW):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            acc = await post(client, f"{API}/bank-accounts", company_account(), ws.headers())
    account_id = uuid.UUID(acc["id"])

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
                " WHERE indexname = 'uq_bank_charge_tariffs_account_currency_from'"
            )
        )
        trigger = await conn.scalar(
            text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_bank_charge_tariffs_entity'")
        )
    assert tuple(rls) == (True, True)
    assert [p[0] for p in policies] == ["tenant_isolation"]
    assert "UNIQUE" in str(unique)
    assert "(tenant_id, bank_account_id, currency, effective_from)" in str(unique)
    assert "archived_at IS NULL" in str(unique)
    assert trigger == 1
    check = await _kind_check(engine)
    assert "'refund_held'" in check
    assert "'bank_overcharge'" in check

    # An insert without entity_id takes the bank account's entity.
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        row = BankChargeTariff(
            tenant_id=ws.tenant_id,
            bank_account_id=account_id,
            currency="USD",
            flat_amount=Decimal(10),
            effective_from=date(2026, 11, 1),
        )
        s.add(row)
        await s.flush()
        entity = (
            await s.execute(
                text("SELECT entity_id FROM company_bank_accounts WHERE id = :i"), {"i": account_id}
            )
        ).scalar_one()
        got = (
            await s.execute(text(f"SELECT entity_id FROM {TABLE} WHERE id = :i"), {"i": row.id})
        ).scalar_one()
        assert got == entity
        s.add_all(
            [_item(ws, "refund_held"), _item(ws, "bank_overcharge"), _item(ws, "ebrc_missing")]
        )
    # The CHECKs and the unique live row.
    bad = (
        "min_amount = 60, max_amount = 50",
        "percent = 101",
        "tax_percent = -1",
        "flat_amount = -1",
        "currency = 'usd'",
    )
    for values in bad:
        with pytest.raises(DBAPIError):
            await _write(ws, account_id, "2027-01-01", values)
    with pytest.raises(DBAPIError):
        await _write(ws, account_id, "2026-11-01", None)  # a second live row from that day

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision(REVISION)
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)  # re-chained at each train: never a literal id
    try:
        await asyncio.to_thread(command.downgrade, cfg, below)
        assert not await _has_table(engine)
        check = await _kind_check(engine)
        assert "refund_held" not in check
        assert "bank_overcharge" not in check
        assert "'ebrc_missing'" in check
        async with tenant_session(_ctx(ws), ws.sessions) as s:
            kinds = (await s.execute(text("SELECT kind FROM money_at_risk_items"))).scalars().all()
        assert list(kinds) == ["ebrc_missing"]
        forced = await _scalar(
            engine, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'money_at_risk_items'"
        )
        assert forced is True
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _has_table(engine)
    check = await _kind_check(engine)
    assert "'refund_held'" in check
    assert "'bank_overcharge'" in check
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        s.add(_item(ws, "refund_held"))
