"""Migration 0460 (ADR 0370) on a database with data: an existing goods bill upgrades to
`kind = 'goods'` and still satisfies every CHECK, goods bills stay strict (a purchase order, a real
match, no line tax), `vendor_bill_allocations` arrives with forced RLS, the downgrade refuses while
a service bill exists and runs cleanly without one. Runs on its own fresh database; rows are seeded
as the superuser with foreign-key triggers off (only the bill tables matter here)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from tests.integration.test_migrations import ROOT, _admin, _with_db

PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0460")
    .down_revision
)
TENANT = uuid.uuid4()


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0460_{uuid.uuid4().hex[:8]}"
    superuser = _with_db(
        stack_settings.postgres_migrate_dsn,
        user="postgres",
        password="postgres",
        database="postgres",
    )
    asyncio.run(_admin(superuser, f"CREATE DATABASE {name} OWNER eximflow_owner"))
    target_super = _with_db(
        stack_settings.postgres_migrate_dsn, user="postgres", password="postgres", database=name
    )
    asyncio.run(
        _admin(
            target_super,
            "ALTER SCHEMA public OWNER TO eximflow_owner",
            "GRANT USAGE ON SCHEMA public TO eximflow_app",
            "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        )
    )
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["dsn"] = SecretStr(
        _with_db(
            stack_settings.postgres_migrate_dsn,
            user="eximflow_owner",
            password="eximflow_owner",
            database=name,
        )
    )
    yield cfg, target_super
    asyncio.run(_admin(superuser, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


async def _run(dsn: str, sql: str, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            # Seed only the bill tables: foreign keys and the entity trigger stay off.
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


BILL_COLUMNS = (
    "id, tenant_id, entity_id, ref, status, supplier_id, purchase_order_id, supplier_bill_number,"
    " supplier_bill_key, bill_date, currency, match_type, match_status, match_issues, matched_at,"
    " subtotal_amount, freight_amount, other_charges_amount, tax_amount, total_amount,"
    " settled_amount, outstanding_amount, version"
)
BILL_VALUES = (
    ":id, :t, :e, :ref, 'approved', :s, :po, :ref, :ref, '2026-11-28', 'USD', :mt, :ms, '[]',"
    " now(), 1000, 0, 0, 0, 1000, 0, 1000, 1"
)


def goods_bill(dsn: str) -> uuid.UUID:
    bill = uuid.uuid4()
    run(
        dsn,
        f"INSERT INTO vendor_bills ({BILL_COLUMNS}, approved_at) VALUES ({BILL_VALUES}, now())",
        id=bill,
        t=TENANT,
        e=uuid.uuid4(),
        ref=f"VB/26-27/{bill.hex[:4]}",
        s=uuid.uuid4(),
        po=uuid.uuid4(),
        mt="three_way",
        ms="matched",
    )
    run(
        dsn,
        "INSERT INTO vendor_bill_lines (id, tenant_id, vendor_bill_id, line_no,"
        " purchase_order_line_id, product_id, description, quantity, unit, unit_price,"
        " line_amount, match_status, match_issues) VALUES (:id, :t, :b, 1, :pol, :p,"
        " 'Sorbitol 70% (synthetic)', 400, 'KGM', 2.5, 1000, 'matched', '[]')",
        id=uuid.uuid4(),
        t=TENANT,
        b=bill,
        pol=uuid.uuid4(),
        p=uuid.uuid4(),
    )
    return bill


def service_bill(dsn: str) -> uuid.UUID:
    bill = uuid.uuid4()
    run(
        dsn,
        f"INSERT INTO vendor_bills ({BILL_COLUMNS}, kind) VALUES ({BILL_VALUES}, 'service')".replace(
            "'approved'", "'draft'"
        ),
        id=bill,
        t=TENANT,
        e=uuid.uuid4(),
        ref=f"VB/26-27/{bill.hex[:4]}",
        s=uuid.uuid4(),
        po=None,
        mt="none",
        ms="not_applicable",
    )
    return bill


def scalar(dsn: str, sql: str, **params: Any) -> Any:
    [(value,)] = run(dsn, sql, **params)
    return value


def columns(dsn: str, table: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT column_name FROM information_schema.columns WHERE table_name = :t",
        t=table,
    )
    return {str(r[0]) for r in rows}


def test_upgrade_keeps_goods_bills_and_downgrade_needs_no_service_bills(
    db: tuple[Config, str],
) -> None:
    cfg, su = db
    assert PARENT is not None
    command.upgrade(cfg, PARENT)
    existing = goods_bill(su)
    assert "kind" not in columns(su, "vendor_bills")

    command.upgrade(cfg, "0460")
    # Backfilled through the server default; the line gets no category and no tax.
    assert scalar(su, "SELECT kind FROM vendor_bills WHERE id = :b", b=existing) == "goods"
    assert run(
        su,
        "SELECT cost_category, tax_amount FROM vendor_bill_lines WHERE vendor_bill_id = :b",
        b=existing,
    ) == [(None, 0)]
    assert {"kind"} <= columns(su, "vendor_bills")
    assert {"cost_category", "tax_amount"} <= columns(su, "vendor_bill_lines")
    # The new table has forced RLS and the tenant policy.
    assert run(
        su,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class"
        " WHERE relname = 'vendor_bill_allocations'",
    ) == [(True, True)]
    assert (
        scalar(
            su,
            "SELECT count(*) FROM pg_policies WHERE tablename = 'vendor_bill_allocations'"
            " AND policyname = 'tenant_isolation'",
        )
        == 1
    )
    # Goods bills stay strict.
    for statement in (
        "UPDATE vendor_bills SET purchase_order_id = NULL WHERE id = :b",
        "UPDATE vendor_bills SET match_type = 'none' WHERE id = :b",
        "UPDATE vendor_bills SET match_status = 'not_applicable' WHERE id = :b",
        "UPDATE vendor_bills SET kind = 'service' WHERE id = :b",
        "UPDATE vendor_bill_lines SET tax_amount = 1 WHERE vendor_bill_id = :b",
        "UPDATE vendor_bill_lines SET purchase_order_line_id = NULL WHERE vendor_bill_id = :b",
        "UPDATE vendor_bill_lines SET product_id = NULL WHERE vendor_bill_id = :b",
        "UPDATE vendor_bill_lines SET cost_category = 'freight' WHERE vendor_bill_id = :b",
    ):
        with pytest.raises(IntegrityError):
            run(su, statement, b=existing)

    # A service bill blocks the downgrade, with a clear message.
    service = service_bill(su)
    with pytest.raises(RuntimeError, match="service bill"):
        command.downgrade(cfg, PARENT)
    assert scalar(su, "SELECT kind FROM vendor_bills WHERE id = :b", b=service) == "service"
    # The refused downgrade left forced RLS on.
    assert (
        scalar(su, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'vendor_bills'")
        is True
    )

    run(su, "DELETE FROM vendor_bills WHERE id = :b", b=service)
    command.downgrade(cfg, PARENT)
    assert "kind" not in columns(su, "vendor_bills")
    assert "tax_amount" not in columns(su, "vendor_bill_lines")
    assert "vendor_bill_allocations" not in {
        str(r[0]) for r in run(su, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    }
    assert scalar(su, "SELECT count(*) FROM vendor_bills WHERE id = :b", b=existing) == 1
    # The parent's CHECKs are back: `none` is refused again.
    with pytest.raises(IntegrityError):
        run(su, "UPDATE vendor_bills SET match_type = 'none' WHERE id = :b", b=existing)

    command.upgrade(cfg, "head")
    assert scalar(su, "SELECT kind FROM vendor_bills WHERE id = :b", b=existing) == "goods"
