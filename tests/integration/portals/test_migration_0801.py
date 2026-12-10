"""Migration 0801 (#182): the four `actor_type` CHECKs accept `external` (on the partitioned parents
and so on every partition), the portal lookups are SECURITY DEFINER functions owned by the
scheduler role that return `(tenant_id, external_user_id)` across tenants and nothing else, and the
downgrade refuses while a row says `external`."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.rls import APP_ROLE, SCHEDULER_ROLE
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0801")
    .down_revision
)
TABLES = ("audit_log", "domain_events", "milestone_revisions", "shipment_track_changes")
FUNCTIONS = ("portal_links_for_subject", "portal_invitations_for_email")
FUNCTION = (
    "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proconfig,"
    " has_function_privilege(:app, p.oid, 'EXECUTE'),"
    " has_function_privilege('public', p.oid, 'EXECUTE')"
    " FROM pg_proc p WHERE p.proname = :name"
)
# Every constraint named like the parent's, on the parent and on each partition.
CHECKS = (
    "SELECT c.conrelid::regclass::text, pg_get_constraintdef(c.oid) FROM pg_constraint c"
    " WHERE c.conname = :name"
)
PARTY = (
    "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
    " is_active, version) VALUES (:id, :tid, 'Harbourline CHA Synthetic',"
    " ARRAY['customs_broker'], 'IN', '[]'::jsonb, ARRAY[]::varchar[], true, 1)"
)
USER = (
    "INSERT INTO external_users (id, tenant_id, party_id, email, name, kind, access_mode,"
    " auth_subject, archived_at, version)"
    " VALUES (:id, :tid, :party, :email, 'Ravi Synthetic', 'cha', 'all_for_party', :subject,"
    " :archived_at, 1)"
)
AUDIT = (
    "INSERT INTO audit_log (id, tenant_id, actor_type, actor_id, action, subject_type, changes)"
    " VALUES (:id, :tid, :actor_type, :actor_id, 'update', 'external_user', '{}'::jsonb)"
)


async def _run(dsn: str, tenant: uuid.UUID | None, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant or uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _q(url: str, sql: str, tenant: uuid.UUID | None = None, **params: Any) -> list[Any]:
    return asyncio.run(_run(url, tenant, sql, **params))


def _checks(url: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for table in TABLES:
        for relation, definition in _q(url, CHECKS, name=f"ck_{table}_actor_type_valid"):
            out[relation] = definition
    return out


def _audit(url: str, tenant: uuid.UUID, actor_type: str) -> uuid.UUID:
    new = uuid.uuid4()
    _q(url, AUDIT, tenant, id=new, tid=tenant, actor_type=actor_type, actor_id=uuid.uuid4())
    return new


def test_migration_0801_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    tenant = uuid.uuid4()

    command.upgrade(empty_db, PARENT)
    before = _checks(url)
    assert set(TABLES) <= set(before)
    assert all("'external'" not in d for d in before.values())
    for name in FUNCTIONS:
        assert _q(url, FUNCTION, app=APP_ROLE, name=name) == []
    with pytest.raises(IntegrityError):
        _audit(url, tenant, "external")

    command.upgrade(empty_db, "0801")
    after = _checks(url)
    # Parents and every partition: the same relations, each now allowing `external` too.
    assert set(after) == set(before)
    for relation, definition in after.items():
        for value in ("'human'", "'ai'", "'system'", "'external'"):
            assert value in definition, (relation, definition)
    external_row = _audit(url, tenant, "external")
    with pytest.raises(IntegrityError):
        _audit(url, tenant, "partner")

    for name in FUNCTIONS:
        assert _q(url, FUNCTION, app=APP_ROLE, name=name) == [
            (True, SCHEDULER_ROLE, ["search_path=public, pg_temp"], True, False)
        ]

    # Across tenants, ids only: linked rows (archived too) by Clerk user; live unlinked rows by
    # address, whatever its case.
    a, b = uuid.uuid4(), uuid.uuid4()
    party_a, party_b = uuid.uuid4(), uuid.uuid4()
    _q(url, PARTY, a, id=party_a, tid=a)
    _q(url, PARTY, b, id=party_b, tid=b)

    def user(tid: uuid.UUID, party: uuid.UUID, email: str, **kw: Any) -> uuid.UUID:
        new = uuid.uuid4()
        values = {"subject": None, "archived_at": None, **kw}
        _q(url, USER, tid, id=new, tid=tid, party=party, email=email, **values)
        return new

    linked_a = user(a, party_a, "ops@harbourline-cha.example", subject="user_1")
    archived_b = user(
        b,
        party_b,
        "old@harbourline-cha.example",
        subject="user_1",
        archived_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    invited_b = user(b, party_b, "ops@harbourline-cha.example")
    user(b, party_b, "gone@harbourline-cha.example", archived_at=datetime(2026, 12, 1, tzinfo=UTC))

    links = _q(url, "SELECT * FROM portal_links_for_subject('user_1')")
    assert sorted(links) == sorted([(a, linked_a), (b, archived_b)])
    assert len(links[0]) == 2  # nothing but the two ids
    invites = _q(url, "SELECT * FROM portal_invitations_for_email(' OPS@harbourline-cha.example ')")
    assert invites == [(b, invited_b)]
    assert (
        _q(url, "SELECT * FROM portal_invitations_for_email('gone@harbourline-cha.example')") == []
    )
    assert _q(url, "SELECT * FROM portal_links_for_subject('user_2')") == []

    # The downgrade refuses while a row says `external`, then succeeds once none does.
    with pytest.raises(Exception, match="outside person"):
        command.downgrade(empty_db, PARENT)
    _q(url, "DELETE FROM audit_log WHERE id = :i", tenant, i=external_row)
    command.downgrade(empty_db, PARENT)
    assert all("'external'" not in d for d in _checks(url).values())
    assert set(_checks(url)) == set(before)
    for name in FUNCTIONS:
        assert _q(url, FUNCTION, app=APP_ROLE, name=name) == []
    command.upgrade(empty_db, "head")
    assert all("'external'" in d for d in _checks(url).values())
