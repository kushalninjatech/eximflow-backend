"""Migration 0614 (#350, ADR 0397 §9): the presentations table arrives with forced RLS, its CHECKs
and indexes; approvals and autonomy policies learn the never-automatic `accept_lc_discrepancies`
while the action types other migrations added stay; the downgrade refuses while a presentation or
an `accept_lc_discrepancies` approval exists, then returns the CHECKs to their prior live values.
Runs on its own fresh database; rows are seeded as the superuser with foreign-key triggers off."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import date

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from tests.integration.lc.test_migration_0498 import checks, run, scalar
from tests.integration.test_migrations import ROOT, _admin, _with_db

PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0614")
    .down_revision
)
TENANT = uuid.uuid4()
ACTION = "'accept_lc_discrepancies'"
TABLE = "lc_presentations_received"


@pytest.fixture(scope="module")
def db(stack_settings: Settings) -> Iterator[tuple[Config, str]]:
    name = f"mig0614_{uuid.uuid4().hex[:8]}"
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


def action_checks(dsn: str) -> dict[str, str]:
    approvals = checks(dsn, "approvals")
    policies = checks(dsn, "autonomy_policies")
    return {
        "approvals_action": approvals["ck_approvals_action_type_valid"],
        "approvals_never": approvals["ck_approvals_auto_only_when_allowed"],
        "policies_action": policies["ck_autonomy_policies_action_type_valid"],
        "policies_never": policies["ck_autonomy_policies_never_automatic"],
    }


def table_exists(dsn: str) -> bool:
    return bool(scalar(dsn, "SELECT to_regclass(:t) IS NOT NULL", t=TABLE))


def insert_presentation(dsn: str, **overrides: object) -> uuid.UUID:
    pid = uuid.uuid4()
    values: dict[str, object] = {
        "id": pid,
        "t": TENANT,
        "e": uuid.uuid4(),
        "lc": uuid.uuid4(),
        "ref": f"IMPBILL-{pid.hex[:6]}",
        "status": "received",
        "currency": "USD",
        "amount": 48000,
        "reason": None,
        "due": None,
        "pay": None,
    }
    values.update(overrides)
    run(
        dsn,
        f"INSERT INTO {TABLE} (id, tenant_id, entity_id, letter_of_credit_id, reference,"
        " notified_on, amount, currency, status, decision_reason, due_date, outgoing_payment_id,"
        " version) VALUES (:id, :t, :e, :lc, :ref, '2027-02-10', :amount, :currency, :status,"
        " :reason, :due, :pay, 1)",
        **values,
    )
    return pid


def test_ac7_migration_round_trip_and_refusal(db: tuple[Config, str]) -> None:
    cfg, su = db
    command.upgrade(cfg, PARENT)
    before = action_checks(su)
    assert not table_exists(su)
    assert all(ACTION not in definition for definition in before.values())
    # What #349 added is there before and must stay.
    assert all("'submit_lc_application'" in definition for definition in before.values())

    command.upgrade(cfg, "0614")
    after = action_checks(su)
    assert all(ACTION in definition for definition in after.values())
    assert all("'submit_lc_application'" in definition for definition in after.values())
    assert table_exists(su)
    assert (
        scalar(su, "SELECT relforcerowsecurity FROM pg_class WHERE relname = :t", t=TABLE) is True
    )
    assert {
        "ck_lc_presentations_received_status_valid",
        "ck_lc_presentations_received_amount_positive",
        "ck_lc_presentations_received_currency_format",
        "ck_lc_presentations_received_reason_when_ended",
        "ck_lc_presentations_received_due_when_payable",
        "ck_lc_presentations_received_payment_when_payable",
    } <= set(checks(su, TABLE))

    # The CHECKs and the live-reference uniqueness hold.
    lc = uuid.uuid4()
    first = insert_presentation(su, lc=lc, ref="IMPBILL-7781")
    for bad in (
        {"amount": 0},
        {"currency": "usd"},
        {"status": "bogus"},
        {"status": "refused"},  # a refusal needs a reason
        {"status": "payable", "due": date(2027, 5, 11)},  # and a payable its payment
        {"lc": lc, "ref": "IMPBILL-7781"},  # a live duplicate reference on the same LC
    ):
        with pytest.raises(IntegrityError):
            insert_presentation(su, **bad)
    run(
        su,
        f"UPDATE {TABLE} SET status = 'cancelled', decision_reason = 'typo' WHERE id = :i",
        i=first,
    )
    insert_presentation(su, lc=lc, ref="IMPBILL-7781")  # a cancelled one frees the reference

    # Rows block the downgrade, with a clear message; nothing changed.
    with pytest.raises(RuntimeError, match="0614"):
        command.downgrade(cfg, PARENT)
    assert table_exists(su)
    run(su, f"DELETE FROM {TABLE}")
    # So does an `accept_lc_discrepancies` approval.
    approval = uuid.uuid4()
    run(
        su,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, status, summary, payload,"
        " reasoning, recipient_contact_ids, first_contact, risk_flags, scan_findings,"
        " inbound_excerpts, route, route_reason, version) VALUES (:id, :t, 'collections',"
        " 'accept_lc_discrepancies', 'pending', 'synthetic', '{}', '{}', '{}', false, '{}',"
        " '[]', '{}', 'require_approval', 'never_automatic', 1)",
        id=approval,
        t=TENANT,
    )
    with pytest.raises(RuntimeError, match="approval"):
        command.downgrade(cfg, PARENT)
    assert table_exists(su)
    run(su, "DELETE FROM approvals WHERE id = :i", i=approval)

    command.downgrade(cfg, PARENT)
    assert not table_exists(su)
    assert action_checks(su) == before

    command.upgrade(cfg, "head")
    assert table_exists(su)
