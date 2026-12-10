"""Migration 0745 (#644, ADR 0730): `product_boms` and `product_bom_lines` arrive as tenant tables
under forced RLS with their CHECKs and the one-active-revision index; the downgrade drops both and
a second upgrade succeeds. Runs on its own fresh database (`empty_db`), never the shared one."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

_SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_revision("0745")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TABLES = ("product_boms", "product_bom_lines")
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000745aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000745bb")


async def _run(url: str, sql: str, tenant: uuid.UUID | None, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            if tenant is not None:
                await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(url: str, sql: str, tenant: uuid.UUID | None = None, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, sql, tenant, params))


def _tables(url: str) -> set[str]:
    rows = run(
        url,
        "SELECT relname FROM pg_class WHERE relname = ANY(:names) AND relkind = 'r'",
        names=list(TABLES),
    )
    return {r[0] for r in rows}


def _product(url: str, tenant: uuid.UUID, sku: str) -> uuid.UUID:
    pid = uuid.uuid4()
    run(
        url,
        "INSERT INTO products (id, tenant_id, sku, name, category, unit, is_dg, attributes,"
        " version) VALUES (:id, :t, :sku, :sku, 'other', 'C62', false, '{}', 1)",
        tenant,
        id=pid,
        t=tenant,
        sku=sku,
    )
    return pid


def _bom(url: str, tenant: uuid.UUID, product: uuid.UUID, revision: int, status: str) -> uuid.UUID:
    bid = uuid.uuid4()
    ended = "NULL" if status == "active" else "now()"
    run(
        url,
        "INSERT INTO product_boms (id, tenant_id, product_id, revision, status, ended_at)"
        f" VALUES (:id, :t, :p, :r, :s, {ended})",
        tenant,
        id=bid,
        t=tenant,
        p=product,
        r=revision,
        s=status,
    )
    return bid


def test_round_trip(empty_db: Config) -> None:
    cfg = empty_db
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()

    command.upgrade(cfg, PARENT)
    assert _tables(url) == set()

    command.upgrade(cfg, "0745")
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

    parent = _product(url, TENANT_A, "TOTE")
    part = _product(url, TENANT_A, "RIVET")
    bom = _bom(url, TENANT_A, parent, 1, "active")
    run(
        url,
        "INSERT INTO product_bom_lines (id, tenant_id, bom_id, line_no, component_product_id,"
        " quantity, unit) VALUES (:id, :t, :b, 1, :c, 0.0025, 'C62')",
        TENANT_A,
        id=uuid.uuid4(),
        t=TENANT_A,
        b=bom,
        c=part,
    )
    [(qty, scrap)] = run(url, "SELECT quantity, scrap_pct FROM product_bom_lines", TENANT_A)
    assert (str(qty), str(scrap)) == ("0.002500", "0.00")
    # Another workspace sees nothing.
    assert run(url, "SELECT id FROM product_boms", TENANT_B) == []
    assert run(url, "SELECT id FROM product_bom_lines", TENANT_B) == []
    # One active revision per product; an ended revision needs `ended_at`; revision >= 1.
    for revision, status in ((2, "active"), (0, "superseded"), (3, "draft")):
        with pytest.raises(DBAPIError):
            _bom(url, TENANT_A, parent, revision, status)
    with pytest.raises(DBAPIError):
        run(
            url,
            "INSERT INTO product_boms (id, tenant_id, product_id, revision, status)"
            " VALUES (:id, :t, :p, 4, 'retired')",
            TENANT_A,
            id=uuid.uuid4(),
            t=TENANT_A,
            p=parent,
        )
    _bom(url, TENANT_A, parent, 2, "superseded")

    command.downgrade(cfg, PARENT)
    assert _tables(url) == set()
    command.upgrade(cfg, "0745")
    assert _tables(url) == set(TABLES)
