"""Migration 0705 (#707): the Early access plan, its zero prices and the monthly credit grant
entitlement, the widened entitlement key CHECK, and a clean downgrade (on a database of its own)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import PrivateStack, provision_workspace

ROOT = Path(__file__).resolve().parents[3]
PLAN = "early_access"
CHECK = "ck_billing_plan_entitlements_key_valid"


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[Any, ...]]:
    async with engine.connect() as conn:
        return [tuple(r) for r in (await conn.execute(text(sql))).all()]


async def _seed(engine: AsyncEngine) -> dict[str, list[tuple[Any, ...]]]:
    return {
        "plans": await _rows(
            engine,
            "SELECT code, name, description, interval, trial_days, is_public, sort_order,"
            f" archived_at FROM billing_plans WHERE code = '{PLAN}'",
        ),
        "prices": await _rows(
            engine,
            "SELECT currency, amount::text, extra_seat_amount::text, effective_from::text"
            f" FROM billing_plan_prices WHERE plan_code = '{PLAN}' ORDER BY currency",
        ),
        "entitlements": await _rows(
            engine,
            "SELECT plan_code, key, int_value::text, bool_value FROM billing_plan_entitlements"
            f" WHERE plan_code = '{PLAN}' OR key = 'monthly_credit_grant'",
        ),
    }


async def _check(engine: AsyncEngine) -> str:
    rows = await _rows(
        engine, f"SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = '{CHECK}'"
    )
    assert len(rows) == 1
    return str(rows[0][0])


SEEDED = {
    "plans": [
        (
            PLAN,
            "Early access",
            "Free during early access, with monthly AI credits.",
            "month",
            0,
            False,
            0,
            None,
        )
    ],
    "prices": [
        ("INR", "0.0000", "0.0000", "2026-12-01"),
        ("USD", "0.0000", "0.0000", "2026-12-01"),
    ],
    "entitlements": [(PLAN, "monthly_credit_grant", "1500.0000", None)],
}


async def test_plan_and_entitlement_seeded(owner_engine: AsyncEngine) -> None:
    assert await _seed(owner_engine) == SEEDED
    definition = await _check(owner_engine)
    assert "'monthly_credit_grant'" in definition
    assert "'seats_included'" in definition
    assert "'meter:tracked_containers'" in definition
    # The 0570 catalogue is untouched.
    assert await _rows(
        owner_engine, "SELECT code FROM billing_plans WHERE is_public ORDER BY sort_order"
    ) == [("starter",), ("growth",), ("scale",)]


async def test_downgrade(private_stack: PrivateStack) -> None:
    # On a database of its own: a downgrade on the shared one would empty later tables.
    engine = private_stack.owner_engine
    # A workspace already on the plan: the downgrade removes its subscription with the plan.
    await provision_workspace(private_stack.api_sessions, early_access=True)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0705")
    assert script is not None
    assert isinstance(script.down_revision, str)
    try:
        await asyncio.to_thread(command.downgrade, cfg, script.down_revision)
        assert await _seed(engine) == {"plans": [], "prices": [], "entitlements": []}
        definition = await _check(engine)
        assert "monthly_credit_grant" not in definition
        assert "'seats_included'" in definition
        assert await _rows(
            engine, "SELECT count(*) FROM billing_plans WHERE code IN ('starter','growth','scale')"
        ) == [(3,)]
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _seed(engine) == SEEDED
    assert "'monthly_credit_grant'" in await _check(engine)
