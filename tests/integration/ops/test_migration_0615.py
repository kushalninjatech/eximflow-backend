"""Migration 0615 (#168, ADR 0269): the platform workspace and the seven global tables. It
upgrades, downgrades and re-upgrades with linked rows in place; the downgrade tombstones the
platform row and the re-upgrade revives it. Runs on its own fresh database (one per module)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.platform_ops_constants import PLATFORM_TENANT_ID
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0615")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
USER = uuid.UUID("01890000-0000-7000-8000-000000061501")
SOURCE = uuid.UUID("01890000-0000-7000-8000-000000061502")
SNAPSHOT = uuid.UUID("01890000-0000-7000-8000-000000061503")
OLD = uuid.UUID("01890000-0000-7000-8000-000000061504")
NEW = uuid.UUID("01890000-0000-7000-8000-000000061505")
TABLES = (
    "platform_operators",
    "ops_audit",
    "reg_sources",
    "reg_snapshots",
    "pack_change_proposals",
    "pack_updates",
    "published_ai_metrics",
)


async def _run(dsn: str, statements: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            rows: list[Any] = []
            for sql, params in statements:
                result = await conn.execute(text(sql), params)
                rows = list(result.all()) if result.returns_rows else []
            return rows
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, [(sql, params)]))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _platform(dsn: str) -> list[Any]:
    return run(
        dsn,
        "SELECT status, external_org_id FROM tenants WHERE id = :id",
        id=PLATFORM_TENANT_ID,
    )


def _seed(dsn: str) -> None:
    asyncio.run(
        _run(
            dsn,
            [
                (
                    "INSERT INTO users (id, email, full_name, is_active) "
                    "VALUES (:u, 'ops-0615@example.test', 'Synthetic Operator', true) "
                    "ON CONFLICT (id) DO NOTHING",
                    {"u": USER},
                ),
                (
                    "INSERT INTO platform_operators (id, user_id, role) "
                    "VALUES (gen_random_uuid(), :u, 'operator')",
                    {"u": USER},
                ),
                (
                    "INSERT INTO ops_audit (id, actor_label, action, target_type, target_id) "
                    "VALUES (gen_random_uuid(), 'cli', 'operator.granted', 'user', :t)",
                    {"t": str(USER)},
                ),
                (
                    "INSERT INTO reg_sources (id, pack, regulator, url, kind) VALUES "
                    "(:s, 'IN', 'Synthetic Regulator', 'https://example.test/notices', 'html')",
                    {"s": SOURCE},
                ),
                (
                    "INSERT INTO reg_snapshots (id, source_id, fetched_at, content_hash, "
                    "object_key, content_type, size_bytes) VALUES (:n, :s, now(), :h, "
                    "'reg/0615.html', 'text/html', 10)",
                    {"n": SNAPSHOT, "s": SOURCE, "h": "ab" * 32},
                ),
                (
                    "INSERT INTO pack_change_proposals (id, pack, kind, target_key, "
                    "target_label, value_type, proposed_value, effective_from, summary, "
                    "source_id, snapshot_id) VALUES (:p, 'IN', 'parameter', 'rate.x', 'Rate X', "
                    "'percent', '2.5', DATE '2027-01-01', 'New rate', :s, :n)",
                    {"p": NEW, "s": SOURCE, "n": SNAPSHOT},
                ),
                (
                    "INSERT INTO pack_change_proposals (id, pack, kind, target_key, "
                    "target_label, value_type, proposed_value, effective_from, summary, status, "
                    "superseded_by) VALUES (:p, 'IN', 'parameter', 'rate.x', 'Rate X', "
                    "'percent', '2.0', DATE '2026-12-01', 'Old rate', 'superseded', :new)",
                    {"p": OLD, "new": NEW},
                ),
            ],
        )
    )


def test_ac5_round_trip_with_linked_rows(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    command.upgrade(empty_db, "0615")
    assert _platform(dsn) == [("active", None)]
    assert run(dsn, "SELECT count(*) FROM tenants WHERE is_platform") == [(1,)]
    _seed(dsn)

    command.downgrade(empty_db, PARENT)
    assert _platform(dsn) == [("deleted", None)]
    left = run(
        dsn,
        "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public' "
        "AND table_name = ANY(:t)",
        t=list(TABLES),
    )
    assert left == [(0,)]
    columns = run(
        dsn,
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'tenants' AND column_name = 'is_platform'",
    )
    assert columns == [(0,)]

    command.upgrade(empty_db, "0615")
    assert _platform(dsn) == [("active", None)]
    assert run(dsn, "SELECT id FROM tenants WHERE is_platform") == [(PLATFORM_TENANT_ID,)]
    _seed(dsn)  # the same rows fit again: nothing was left behind
    command.upgrade(empty_db, "head")
