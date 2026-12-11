"""Migration 0890 (#894): product packings take custom package-type codes (`VARCHAR(8)`, the
master-list pattern); the downgrade refuses while a packing uses one, and succeeds once
`clear_downgrade_blockers` has rewritten them. On a database of its own (`private_stack`)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import PrivateStack, Workspace
from tests.integration.downgrade_helpers import clear_downgrade_blockers

pytestmark = pytest.mark.asyncio

ROOT = Path(__file__).resolve().parents[2]
CRATE = {"code": "CRT-L", "name": "Large crate", "tare_kg": "12.5"}


def _config(stack: PrivateStack) -> tuple[Config, str]:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = stack.settings.postgres_migrate_dsn
    script = ScriptDirectory.from_config(cfg).get_revision("0890")
    assert script is not None
    assert isinstance(script.down_revision, str)
    return cfg, script.down_revision


async def _migrate(engine: AsyncEngine, step: Any, cfg: Config, target: str) -> None:
    """Run an alembic step, then drop pooled connections: their cached statement plans (asyncpg)
    went stale when the column types changed."""
    try:
        await asyncio.to_thread(step, cfg, target)
    finally:
        await engine.dispose()


async def _version(engine: AsyncEngine) -> str:
    async with engine.connect() as conn:
        return str(await conn.scalar(text("SELECT version_num FROM alembic_version")))


async def _widths(engine: AsyncEngine) -> dict[str, int]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT column_name, character_maximum_length FROM information_schema.columns"
                " WHERE table_name = 'product_packings'"
                " AND column_name IN ('package_type', 'inner_package_type')"
            )
        )
        return {r[0]: int(r[1]) for r in rows}


async def _checks(engine: AsyncEngine) -> dict[str, str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conrelid = CAST('product_packings' AS regclass)"
                " AND conname LIKE 'ck_product_packings_%package_type_format'"
            )
        )
        return {r[0]: str(r[1]) for r in rows}


async def _codes(engine: AsyncEngine) -> list[tuple[str, str | None]]:
    async with engine.connect() as conn:
        await conn.execute(text("ALTER TABLE product_packings NO FORCE ROW LEVEL SECURITY"))
        rows = await conn.execute(
            text(
                "SELECT package_type, inner_package_type FROM product_packings"
                " ORDER BY package_type, inner_package_type"
            )
        )
        found = [(r[0], r[1]) for r in rows]
        await conn.rollback()
        return found


async def _custom_packings(client: httpx.AsyncClient, ws: Workspace, sku: str) -> None:
    r = await client.post("/api/v1/master-lists/package_types", json=CRATE, headers=ws.headers())
    assert r.status_code == 201, r.text
    p = await client.post(
        "/api/v1/products",
        json={"sku": sku, "name": "Synthetic resin", "category": "chemicals", "unit": "KGM"},
        headers=ws.headers(),
    )
    assert p.status_code == 201, p.text
    for body in (
        {"name": "Crate", "package_type": "CRT-L", "quantity_per_package": "500"},
        {
            "name": "Pallet of crates",
            "package_type": "PX",
            "quantity_per_package": "2000",
            "inner_package_type": "CRT-L",
            "inner_count": 4,
        },
    ):
        r = await client.post(
            f"/api/v1/products/{p.json()['id']}/packings", json=body, headers=ws.headers()
        )
        assert r.status_code == 201, r.text


async def test_downgrade_refuses_custom_package_codes(
    private_client: httpx.AsyncClient, private_stack: PrivateStack, private_ws: Workspace
) -> None:
    engine = private_stack.owner_engine
    cfg, parent = _config(private_stack)
    assert await _widths(engine) == {"package_type": 8, "inner_package_type": 8}
    assert all("{1,7}" in d for d in (await _checks(engine)).values())
    assert len(await _checks(engine)) == 2
    await _custom_packings(private_client, private_ws, "CRT-0890-A")
    try:
        # Later migrations may sit on top of 0890: step down to it first, so the refusal is 0890's.
        await _migrate(engine, command.downgrade, cfg, "0890")
        assert await _version(engine) == "0890"
        with pytest.raises(RuntimeError, match=r"0890 can't be downgraded: \d+ product packing"):
            await _migrate(engine, command.downgrade, cfg, parent)
        # Nothing moved: still at 0890 with the wide columns and the rows intact.
        assert await _version(engine) == "0890"
        assert await _widths(engine) == {"package_type": 8, "inner_package_type": 8}
        assert set(await _codes(engine)) == {("CRT-L", None), ("PX", "CRT-L")}
    finally:
        await _migrate(engine, command.upgrade, cfg, "head")


async def test_downgrade_after_clearing_blockers(
    private_client: httpx.AsyncClient, private_stack: PrivateStack, private_ws: Workspace
) -> None:
    engine = private_stack.owner_engine
    cfg, parent = _config(private_stack)
    await _custom_packings(private_client, private_ws, "CRT-0890-B")
    try:
        await clear_downgrade_blockers(engine)
        await _migrate(engine, command.downgrade, cfg, parent)
        assert await _version(engine) == parent
        assert await _widths(engine) == {"package_type": 2, "inner_package_type": 2}
        checks = await _checks(engine)
        assert len(checks) == 2
        assert all("{2}" in d for d in checks.values())
        assert set(await _codes(engine)) == {("CT", None), ("PX", "CT")}
    finally:
        await _migrate(engine, command.upgrade, cfg, "head")
    assert await _widths(engine) == {"package_type": 8, "inner_package_type": 8}
    assert all("{1,7}" in d for d in (await _checks(engine)).values())
