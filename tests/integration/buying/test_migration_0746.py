"""Migration 0746 (#674, ADR 0731): `component_demands` and `purchase_order_line_demands` arrive as
tenant tables under forced RLS with their CHECKs, unique keys, cascades and the entity trigger from
the sales order; the downgrade drops both and a second upgrade succeeds. Runs on its own fresh
database (`empty_db`), never the shared one."""

from __future__ import annotations

import asyncio
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

_SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_revision("0746")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TABLES = ("component_demands", "purchase_order_line_demands")


async def _run(url: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, params))


def _tables(url: str) -> set[str]:
    rows = run(
        url,
        "SELECT relname FROM pg_class WHERE relname = ANY(:names) AND relkind = 'r'",
        names=list(TABLES),
    )
    return {r[0] for r in rows}


def _constraints(url: str, table: str) -> dict[str, str]:
    rows = run(
        url,
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conrelid = CAST(:t AS regclass)",
        t=table,
    )
    return {r[0]: r[1] for r in rows}


def _foreign_keys(url: str, table: str) -> dict[str, str]:
    """Each foreign key's definition by its (single) column."""
    out: dict[str, str] = {}
    for definition in _constraints(url, table).values():
        if definition.startswith("FOREIGN KEY ("):
            column = definition[len("FOREIGN KEY (") :].split(")", 1)[0]
            out[column] = definition
    return out


def test_round_trip(empty_db: Config) -> None:
    cfg = empty_db
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(cfg, PARENT)
    assert _tables(url) == set()

    command.upgrade(cfg, "0746")
    assert _tables(url) == set(TABLES)
    rls = run(
        url,
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
        " WHERE relname = ANY(:names)",
        names=list(TABLES),
    )
    assert {r[0]: (r[1], r[2]) for r in rls} == {t: (True, True) for t in TABLES}
    policies = run(
        url,
        "SELECT tablename FROM pg_policies WHERE policyname = 'tenant_isolation'"
        " AND tablename = ANY(:names)",
        names=list(TABLES),
    )
    assert {r[0] for r in policies} == set(TABLES)

    demand = _constraints(url, "component_demands")
    assert (
        "UNIQUE (tenant_id, sales_order_line_id, component_product_id)"
        in demand["uq_component_demands_line_component"]
    )
    assert (
        "needs_review = (review_reason IS NOT NULL)"
        in demand["ck_component_demands_review_has_reason"]
    )
    for reason in ("bom_revised", "bom_retired", "order_changed"):
        assert reason in demand["ck_component_demands_review_reason_valid"]
    # Foreign keys by column (long names are cut at 63 characters by PostgreSQL).
    demand_fks = _foreign_keys(url, "component_demands")
    assert "ON DELETE CASCADE" in demand_fks["sales_order_id"]
    assert "ON DELETE SET NULL" in demand_fks["sales_order_line_id"]
    for column in ("product_id", "component_product_id", "bom_id"):
        assert "CASCADE" not in demand_fks[column]
    shares = _constraints(url, "purchase_order_line_demands")
    assert "quantity > " in shares["ck_purchase_order_line_demands_quantity_positive"]
    share_fks = _foreign_keys(url, "purchase_order_line_demands")
    for column in (
        "purchase_order_id",
        "purchase_order_line_id",
        "component_demand_id",
        "sales_order_id",
    ):
        assert "ON DELETE CASCADE" in share_fks[column]
    triggers = run(
        url,
        "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = 'trg_component_demands_entity'",
    )
    assert len(triggers) == 1
    assert "set_entity_id('sales_orders', 'sales_order_id')" in triggers[0][0]

    command.downgrade(cfg, PARENT)
    assert _tables(url) == set()
    command.upgrade(cfg, "0746")
    assert _tables(url) == set(TABLES)
