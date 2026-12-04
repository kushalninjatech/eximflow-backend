"""Migration 0498 (ADR 0397) on a database with an LC: the existing LC is backfilled `beneficiary`,
the status CHECK keeps its values and gains the three applicant ones, the role CHECKs hold, the
approvals learn the never-automatic `submit_lc_application`, and the downgrade refuses while an
applicant LC exists, then runs cleanly without one. Runs on its own fresh database; rows are seeded
as the superuser with foreign-key triggers off (only `letters_of_credit` matters here)."""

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

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0498")
    .down_revision
)
TENANT = uuid.uuid4()
OLD_STATUSES = {
    "draft_received",
    "received",
    "under_review",
    "amendment_requested",
    "accepted",
    "utilized",
    "expired",
    "closed",
    "cancelled",
}
NEW_STATUSES = {"application_draft", "applied", "issued"}


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0498_{uuid.uuid4().hex[:8]}"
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
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, params))


def scalar(dsn: str, sql: str, **params: Any) -> Any:
    [(value,)] = run(dsn, sql, **params)
    return value


LC_COLUMNS = (
    "id, tenant_id, entity_id, status, lc_number, expiry_date, currency, amount,"
    " tolerance_plus_pct, tolerance_minus_pct, presentation_days, tags, parse_warnings,"
    " amendment_count, version"
)


def insert_lc(
    dsn: str, *, number: str | None, status: str = "received", extra: str = ""
) -> uuid.UUID:
    lc = uuid.uuid4()
    columns = LC_COLUMNS + (", role" if extra else "")
    values = (
        ":id, :t, :e, :status, :number, '2027-03-31', 'USD', 1000, 0, 0, 21, '{}', '{}', 0, 1"
        + (f", {extra}" if extra else "")
    )
    run(
        dsn,
        f"INSERT INTO letters_of_credit ({columns}) VALUES ({values})",
        id=lc,
        t=TENANT,
        e=uuid.uuid4(),
        status=status,
        number=number,
    )
    return lc


def checks(dsn: str, table: str) -> dict[str, str]:
    rows = run(
        dsn,
        "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'",
        t=table,
    )
    return {str(r[0]): str(r[1]) for r in rows}


def columns(dsn: str) -> dict[str, tuple[bool, str | None]]:
    rows = run(
        dsn,
        "SELECT column_name, is_nullable = 'YES', column_default FROM information_schema.columns"
        " WHERE table_name = 'letters_of_credit'",
    )
    return {str(r[0]): (bool(r[1]), r[2]) for r in rows}


def foreign_keys(dsn: str) -> dict[str, tuple[str, str]]:
    rows = run(
        dsn,
        "SELECT a.attname, c.confrelid::regclass::text, c.confdeltype::text"
        " FROM pg_constraint c JOIN pg_attribute a"
        " ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]"
        " WHERE c.conrelid = CAST('letters_of_credit' AS regclass) AND c.contype = 'f'",
    )
    return {str(r[0]): (str(r[1]), str(r[2])) for r in rows}


def statuses(dsn: str) -> set[str]:
    definition = checks(dsn, "letters_of_credit")["ck_letters_of_credit_status_valid"]
    return {s for s in OLD_STATUSES | NEW_STATUSES if f"'{s}'" in definition}


def never_lists_have_the_action(dsn: str) -> tuple[bool, bool, bool, bool]:
    approvals = checks(dsn, "approvals")
    policies = checks(dsn, "autonomy_policies")
    action = "'submit_lc_application'"
    return (
        action in approvals["ck_approvals_action_type_valid"],
        action in approvals["ck_approvals_auto_only_when_allowed"],
        action in policies["ck_autonomy_policies_action_type_valid"],
        action in policies["ck_autonomy_policies_never_automatic"],
    )


def test_ac7_isolation_and_migration(db: tuple[Config, str]) -> None:
    cfg, su = db
    command.upgrade(cfg, PARENT)
    existing = insert_lc(su, number="SYN-LC-0001")
    assert "role" not in columns(su)
    assert never_lists_have_the_action(su) == (False, False, False, False)

    command.upgrade(cfg, "0498")
    # Backfilled through the server default; the old statuses stay, three are added.
    assert (
        scalar(su, "SELECT role FROM letters_of_credit WHERE id = :i", i=existing) == "beneficiary"
    )
    cols = columns(su)
    assert cols["role"] == (False, "'beneficiary'::character varying")
    assert cols["purchase_order_id"][0]
    assert cols["beneficiary_party_id"][0]
    assert cols["lc_number"][0]  # nullable: an application has no number yet
    assert statuses(su) == OLD_STATUSES | NEW_STATUSES
    # r = RESTRICT
    fks = foreign_keys(su)
    assert fks["purchase_order_id"] == ("purchase_orders", "r")
    assert fks["beneficiary_party_id"] == ("parties", "r")
    assert {
        "ck_letters_of_credit_role_valid",
        "ck_letters_of_credit_applicant_links",
        "ck_letters_of_credit_beneficiary_links",
        "ck_letters_of_credit_number_when_issued",
    } <= set(checks(su, "letters_of_credit"))
    assert never_lists_have_the_action(su) == (True, True, True, True)
    # Forced RLS stays on the table (tenant isolation, hard rule 1).
    assert (
        scalar(su, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'letters_of_credit'")
        is True
    )

    # The role CHECKs hold.
    for statement in (
        "UPDATE letters_of_credit SET purchase_order_id = gen_random_uuid() WHERE id = :i",
        "UPDATE letters_of_credit SET beneficiary_party_id = gen_random_uuid() WHERE id = :i",
        "UPDATE letters_of_credit SET lc_number = NULL WHERE id = :i",
        "UPDATE letters_of_credit SET role = 'importer' WHERE id = :i",
        "UPDATE letters_of_credit SET status = 'bogus' WHERE id = :i",
        "UPDATE letters_of_credit SET role = 'applicant', sales_order_id = gen_random_uuid()"
        " WHERE id = :i",
    ):
        with pytest.raises(IntegrityError):
            run(su, statement, i=existing)
    application = insert_lc(su, number=None, status="application_draft", extra="'applicant'")
    with pytest.raises(IntegrityError):  # issued needs the number
        run(su, "UPDATE letters_of_credit SET status = 'issued' WHERE id = :i", i=application)
    run(
        su,
        "UPDATE letters_of_credit SET status = 'issued', lc_number = 'SYN-ILC-1' WHERE id = :i",
        i=application,
    )

    # An applicant LC blocks the downgrade, with a clear message; nothing changed.
    with pytest.raises(RuntimeError, match="applicant"):
        command.downgrade(cfg, PARENT)
    assert "role" in columns(su)
    assert (
        scalar(su, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'letters_of_credit'")
        is True
    )

    run(su, "DELETE FROM letters_of_credit WHERE id = :i", i=application)
    command.downgrade(cfg, PARENT)
    cols = columns(su)
    assert not {"role", "purchase_order_id", "beneficiary_party_id"} & set(cols)
    assert cols["lc_number"][0] is False
    assert statuses(su) == OLD_STATUSES
    assert never_lists_have_the_action(su) == (False, False, False, False), (
        checks(su, "approvals")["ck_approvals_auto_only_when_allowed"]
    )
    assert scalar(su, "SELECT count(*) FROM letters_of_credit WHERE id = :i", i=existing) == 1

    command.upgrade(cfg, "head")
    assert (
        scalar(su, "SELECT role FROM letters_of_credit WHERE id = :i", i=existing) == "beneficiary"
    )
