"""Migration 0014: model parity, and published rule-pack versions are immutable in the database."""

from __future__ import annotations

import uuid

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.base import Base
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.rules.helpers import TABLES, ctx


def _diff(conn: Connection) -> list[object]:
    mc = MigrationContext.configure(conn, opts={"compare_type": True})
    tables = set(TABLES)

    def mine(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for item in items:
            for part in item if isinstance(item, tuple) else (item,):
                if isinstance(part, str) and part in tables:
                    return True
                name = getattr(part, "name", None)
                table = getattr(getattr(part, "table", None), "name", None)
                if name in tables or table in tables:
                    return True
        return False

    return [d for d in compare_metadata(mc, Base.metadata) if mine(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []


async def _published_version(ws: Workspace) -> tuple[uuid.UUID, uuid.UUID]:
    pack_id, version_id = uuid.uuid4(), uuid.uuid4()
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "INSERT INTO rule_packs (id, tenant_id, code, name, jurisdiction, status, origin,"
                " version) VALUES (:id, :t, :code, 'P', '_global', 'active', 'custom', 1)"
            ),
            {"id": pack_id, "t": ws.tenant_id, "code": f"P{pack_id.hex[:8]}"},
        )
        await s.execute(
            text(
                "INSERT INTO rule_pack_versions (id, tenant_id, rule_pack_id, version_no, status)"
                " VALUES (:id, :t, :p, 1, 'draft')"
            ),
            {"id": version_id, "t": ws.tenant_id, "p": pack_id},
        )
        await s.execute(
            text(
                "INSERT INTO doc_requirement_rules (id, tenant_id, rule_pack_version_id, position,"
                " rule_key, name, document_type_code, side, conditions, provider, needed_by_stage,"
                " level, priority, is_active) VALUES (:id, :t, :v, 0, 'k.one', 'R', 'CI', 'any',"
                " '{}', 'seller', 'docs', 'mandatory', 100, true)"
            ),
            {"id": uuid.uuid4(), "t": ws.tenant_id, "v": version_id},
        )
        await s.execute(
            text(
                "UPDATE rule_pack_versions SET status = 'published', published_at = now()"
                " WHERE id = :v"
            ),
            {"v": version_id},
        )
    return pack_id, version_id


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE rule_pack_versions SET notes = 'x' WHERE id = :v",
        "DELETE FROM rule_pack_versions WHERE id = :v",
        "UPDATE doc_requirement_rules SET name = 'changed' WHERE rule_pack_version_id = :v",
        "DELETE FROM doc_requirement_rules WHERE rule_pack_version_id = :v",
        "INSERT INTO doc_requirement_rules (id, tenant_id, rule_pack_version_id, position, rule_key,"
        " name, document_type_code, side, conditions, provider, needed_by_stage, level, priority,"
        " is_active) SELECT gen_random_uuid(), tenant_id, id, 1, 'k.two', 'R', 'PL', 'any', '{}',"
        " 'seller', 'docs', 'mandatory', 100, true FROM rule_pack_versions WHERE id = :v",
        "INSERT INTO document_dependencies (id, tenant_id, rule_pack_version_id, document_type_code,"
        " depends_on_type_code, kind) SELECT gen_random_uuid(), tenant_id, id, 'PL', 'CI',"
        " 'needs_data' FROM rule_pack_versions WHERE id = :v",
    ],
)
async def test_published_versions_and_their_rules_are_frozen(ws: Workspace, statement: str) -> None:
    _, version_id = await _published_version(ws)
    with pytest.raises(DBAPIError, match="published"):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(text(statement), {"v": version_id})


async def test_one_draft_per_pack(ws: Workspace) -> None:
    pack_id, _ = await _published_version(ws)
    insert = text(
        "INSERT INTO rule_pack_versions (id, tenant_id, rule_pack_id, version_no, status)"
        " VALUES (gen_random_uuid(), :t, :p, :n, 'draft')"
    )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(insert, {"t": ws.tenant_id, "p": pack_id, "n": 2})
    with pytest.raises(DBAPIError, match="uq_rule_pack_versions_one_draft"):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(insert, {"t": ws.tenant_id, "p": pack_id, "n": 3})
