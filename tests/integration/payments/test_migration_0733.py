"""Migration 0733 (#703): `incentive_claims.claimed_amount_source` with its CHECK; existing claimed
amounts become `person` on upgrade; the downgrade drops the column (on a database of its own)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from tests.integration.conftest import PrivateStack, Workspace, provision_workspace
from tests.integration.payments.money_support import rows
from tests.integration.payments.support import (
    INCENTIVES,
    NOW,
    customer,
    invoice,
    post,
    sales_order,
    shipment,
)

ROOT = Path(__file__).resolve().parents[3]


async def _column(engine: AsyncEngine) -> bool:
    async with engine.connect() as conn:
        found = await conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns WHERE table_name ="
                " 'incentive_claims' AND column_name = 'claimed_amount_source'"
            )
        )
    return bool(found == 1)


async def _sources(ws: Workspace) -> dict[str, Any]:
    # Through the app role in the tenant's own session: FORCE RLS hides rows from the owner.
    found = await rows(ws, "SELECT id::text, claimed_amount_source FROM incentive_claims")
    return {r[0]: r[1] for r in found}


async def test_round_trip_and_backfill(private_stack: PrivateStack) -> None:
    engine = private_stack.owner_engine
    ws = await provision_workspace(private_stack.api_sessions)
    transport = httpx.ASGITransport(app=private_stack.app(), raise_app_exceptions=False)
    with clock.frozen_at(NOW):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            cust = await customer(client, ws)
            so = await sales_order(client, ws, cust)
            ship = await shipment(client, ws, cust, so["id"])
            await invoice(client, ws, so["id"], shipment_id=ship["id"])
            typed = await post(
                client,
                INCENTIVES,
                {
                    "shipment_id": ship["id"],
                    "programme_code": "RODTEP",
                    "currency": "INR",
                    "claimed_amount": "1234.50",
                },
                ws.headers(),
            )
            empty = await post(
                client,
                INCENTIVES,
                {"shipment_id": ship["id"], "programme_code": "DRAWBACK"},
                ws.headers(),
            )
    assert typed["claimed_amount_source"] == "person"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = private_stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0733")
    assert script is not None
    below = script.down_revision
    assert isinstance(below, str)  # re-chained at each train: never a literal id
    try:
        await asyncio.to_thread(command.downgrade, cfg, below)
        assert not await _column(engine)
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert await _column(engine)
    # The existing claimed amount was a person's; a claim without one has no source.
    assert await _sources(ws) == {typed["id"]: "person", empty["id"]: None}
    async with engine.connect() as conn:
        check = await conn.scalar(
            text(
                "SELECT count(*) FROM pg_constraint WHERE conname ="
                " 'ck_incentive_claims_claimed_amount_source_values'"
            )
        )
        forced = await conn.scalar(
            text("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'incentive_claims'")
        )
    assert (check, forced) == (1, True)
