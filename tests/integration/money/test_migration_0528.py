"""Migration 0528 (#284): the two bank-guarantee tables arrive with forced RLS and the tenant
policy, the constraints that keep money, dates and the one linked record honest exist, the
guarantee gets its legal-entity trigger, `bank_guarantee` joins every record subject CHECK
(composing with a value another branch added) and the downgrade removes all of it and upgrades
again."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

SCRIPT = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
PARENT = SCRIPT.get_revision("0528").down_revision
OURS = {"bank_guarantee"}
SUBJECT_TABLES = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "message_templates",
    "desk_cases",
)
NEW_TABLES = {"bank_guarantees", "bank_guarantee_events"}


async def _run(dsn: str, sql: str) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{uuid.uuid4()}'"))
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _definition(url: str, table: str) -> str:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            f" WHERE conname = 'ck_{table}_subject_type_valid'"
            f" AND conrelid = CAST('{table}' AS regclass)",
        )
    )
    return str(definition)


def _values(url: str, table: str) -> set[str]:
    return set(re.findall(r"'([^']+)'", _definition(url, table)))


def _rls(url: str) -> dict[str, tuple[bool, bool, bool]]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
            " EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname"
            " AND p.policyname = 'tenant_isolation')"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind = 'r'",
        )
    )
    return {str(r[0]): (bool(r[1]), bool(r[2]), bool(r[3])) for r in rows}


def test_migration_0528_upgrades_and_downgrades_cleanly(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    # Another branch added a record kind to comments from the same parent.
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(url, "comments") | {"other_kind"}))
    asyncio.run(_run(url, "ALTER TABLE comments DROP CONSTRAINT ck_comments_subject_type_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE comments ADD CONSTRAINT ck_comments_subject_type_valid"
            f" CHECK (subject_type IN ({allowed}))",
        )
    )
    before = {t: _values(url, t) for t in SUBJECT_TABLES}
    assert "other_kind" in before["comments"]
    assert not any(OURS & v for v in before.values())
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "0528")
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table] | OURS, table
    assert "IS NULL" in _definition(url, "message_templates")
    rls = _rls(url)
    for table in NEW_TABLES:
        assert rls[table] == (True, True, True), table

    command.downgrade(empty_db, PARENT)
    for table in SUBJECT_TABLES:
        assert _values(url, table) == before[table], table
    assert not NEW_TABLES & set(_rls(url))

    command.upgrade(empty_db, "head")
    assert set(_rls(url)) >= NEW_TABLES


def test_migration_0528_tables_have_the_checks_the_service_relies_on(empty_db: Config) -> None:
    """The CHECKs, keys and the entity trigger hold in the database, not just in the service."""
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, "0528")
    constraints = {
        str(r[0])
        for r in asyncio.run(
            _run(
                url,
                "SELECT conname FROM pg_constraint WHERE conrelid IN"
                " ('bank_guarantees'::regclass, 'bank_guarantee_events'::regclass)",
            )
        )
    }
    assert {
        "ck_bank_guarantees_direction_valid",
        "ck_bank_guarantees_instrument_valid",
        "ck_bank_guarantees_purpose_valid",
        "ck_bank_guarantees_rules_valid",
        "ck_bank_guarantees_status_valid",
        "ck_bank_guarantees_amount_positive",
        "ck_bank_guarantees_currency_format",
        "ck_bank_guarantees_expiry_not_before_issue",
        "ck_bank_guarantees_claim_period_not_before_issue",
        "ck_bank_guarantees_one_linked_record",
        "fk_bank_guarantees_issuing_bank_id_parties",
        "fk_bank_guarantees_sales_order_id_sales_orders",
        "fk_bank_guarantees_purchase_order_id_purchase_orders",
        "fk_bank_guarantees_lc_id_letters_of_credit",
        "fk_bank_guarantees_customs_declaration_id_customs_declarations",
        "fk_bank_guarantees_entity_id_legal_entities",
        "ck_bank_guarantee_events_kind_valid",
        "ck_bank_guarantee_events_result_valid",
        "ck_bank_guarantee_events_amount_positive",
        "fk_bank_guarantee_events_guarantee_id_bank_guarantees",
    } <= constraints
    triggers = asyncio.run(
        _run(url, "SELECT tgname FROM pg_trigger WHERE tgrelid = 'bank_guarantees'::regclass")
    )
    assert "trg_bank_guarantees_entity" in {str(r[0]) for r in triggers}
