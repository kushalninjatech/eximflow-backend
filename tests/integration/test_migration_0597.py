"""Migration 0597 (#108, ADR 0463): the AI switch CHECK widens from its live values to
`voice_notes` and `translation`, `memberships` gains the phone approval limit, the global
`user_channels` and five tenant tables (forced RLS) arrive, and the downgrade removes only what
this migration added (rows first), keeping values other migrations added. Runs on its own fresh
database."""

from __future__ import annotations

import asyncio
import json
import re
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

# The migration's parent, read from the script so the test follows a re-chain at merge.
_SCRIPT = ScriptDirectory(str(ROOT / "alembic")).get_revision("0597")
assert _SCRIPT is not None
PARENT = str(_SCRIPT.down_revision)
TENANT_A = uuid.UUID("01890000-0000-7000-8000-0000000597aa")
TENANT_B = uuid.UUID("01890000-0000-7000-8000-0000000597bb")
# `empty_db` is one database per module: the later tests use workspaces of their own.
TENANT_C = uuid.UUID("01890000-0000-7000-8000-0000000597cc")
TENANT_D = uuid.UUID("01890000-0000-7000-8000-0000000597dd")
TENANT_E = uuid.UUID("01890000-0000-7000-8000-0000000597ee")
FEATURES = {"voice_notes", "translation"}
KEY = ("ai_feature_settings", "feature")
TENANT_TABLES = (
    "member_channel_prefs",
    "approval_action_tokens",
    "voice_notes",
    "voice_note_proposals",
    "translation_glossary",
)
NEW_TABLES = {*TENANT_TABLES, "user_channels"}
PHONE_COLUMNS = {"phone_approval_limit_amount", "phone_approval_limit_currency"}
OTHER = "some_other_branch"


async def _run(dsn: str, sql: str, tenant: uuid.UUID, params: dict[str, Any]) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def run(dsn: str, sql: str, tenant: uuid.UUID = TENANT_A, **params: Any) -> list[Any]:
    return asyncio.run(_run(dsn, sql, tenant, params))


def _owner(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _app(owner: str) -> str:
    return owner.replace("eximflow_owner:eximflow_owner@", "eximflow_app:eximflow_app@", 1)


def _values(dsn: str) -> set[str]:
    [(definition,)] = run(
        dsn,
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'ck_ai_feature_settings_feature_valid'"
        " AND conrelid = CAST('ai_feature_settings' AS regclass)",
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _widen(dsn: str, extra: str) -> None:
    """What another branch from the same parent does: add its own value."""
    allowed = ", ".join(f"'{v}'" for v in sorted(_values(dsn) | {extra}))
    run(dsn, "ALTER TABLE ai_feature_settings DROP CONSTRAINT ck_ai_feature_settings_feature_valid")
    run(
        dsn,
        "ALTER TABLE ai_feature_settings ADD CONSTRAINT ck_ai_feature_settings_feature_valid"
        f" CHECK (feature IN ({allowed}))",
    )


def _tables(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT tablename FROM pg_tables WHERE tablename = ANY(:names)",
        names=sorted(NEW_TABLES),
    )
    return {r[0] for r in rows}


def _phone_columns(dsn: str) -> set[str]:
    rows = run(
        dsn,
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name = 'memberships' AND column_name LIKE 'phone_approval_limit_%'",
    )
    return {r[0] for r in rows}


def _feature(dsn: str, feature: str) -> None:
    run(
        dsn,
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (:id, :t, :f, false)",
        id=uuid.uuid4(),
        t=TENANT_A,
        f=feature,
    )


def _workspace(dsn: str, tenant: uuid.UUID) -> dict[str, uuid.UUID]:
    """A synthetic tenant with a user, their membership, a party and a pending approval: the
    parents the new tables point at. Works at the parent revision and at head."""
    ids = {k: uuid.uuid4() for k in ("user", "membership", "party", "approval")}
    run(
        dsn,
        "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency,"
        " timezone, locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
        " (:t, 'syn-ae', :slug, 'active', 'it-1', 'AE', 'AED', 'UTC', 'en', 1,"
        " ARRAY['trader'], CAST('[]' AS jsonb)) ON CONFLICT (id) DO NOTHING",
        tenant,
        t=tenant,
        slug=f"syn-ae-{tenant.hex[-6:]}",
    )
    run(
        dsn,
        "INSERT INTO users (id, email, full_name, is_active) VALUES (:u, :e, 'Synthetic', true)",
        tenant,
        u=ids["user"],
        e=f"owner-{ids['user'].hex[:8]}@example.test",
    )
    run(
        dsn,
        "INSERT INTO memberships (id, tenant_id, user_id, role, status)"
        " VALUES (:id, :t, :u, 'owner', 'active')",
        tenant,
        id=ids["membership"],
        t=tenant,
        u=ids["user"],
    )
    run(
        dsn,
        "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids, email_domains,"
        " is_active, version) VALUES (:id, :t, 'Synthetic Buyer LLC', ARRAY['customer'], 'AE',"
        " CAST('[]' AS jsonb), ARRAY[]::varchar[], true, 1)",
        tenant,
        id=ids["party"],
        t=tenant,
    )
    run(
        dsn,
        "INSERT INTO approvals (id, tenant_id, automation, action_type, summary,"
        " recipient_contact_ids, recipient_class, first_contact, payload, reasoning, risk_flags,"
        " scan_findings, inbound_excerpts, route, route_reason, status, version)"
        " VALUES (:id, :t, 'manual', 'send_message', 'Synthetic follow-up',"
        " CAST('{}' AS uuid[]), 'customer', false, CAST(:payload AS jsonb),"
        " CAST('{}' AS jsonb), CAST('{}' AS varchar[]), CAST('[]' AS jsonb),"
        " CAST('{}' AS text[]), 'require_approval', 'no_policy', 'pending', 1)",
        tenant,
        id=ids["approval"],
        t=tenant,
        payload=json.dumps({"subject": "Hello", "body": "Synthetic"}),
    )
    return ids


# One valid insert per tenant table; `:t` is the tenant, the other ids come from `_workspace`.
INSERTS: dict[str, str] = {
    "member_channel_prefs": (
        "INSERT INTO member_channel_prefs (id, tenant_id, membership_id, channel)"
        " VALUES (gen_random_uuid(), :t, :membership, 'whatsapp')"
    ),
    "approval_action_tokens": (
        "INSERT INTO approval_action_tokens (id, tenant_id, approval_id, approval_version,"
        " membership_id, action, token_hash, expires_at)"
        " VALUES (gen_random_uuid(), :t, :approval, 1, :membership, 'approve', :hash,"
        " now() + interval '15 minutes')"
    ),
    "voice_notes": (
        "INSERT INTO voice_notes (id, tenant_id, origin, recorded_by_membership_id,"
        " duration_seconds, size_bytes, mime_type, object_key)"
        " VALUES (:note, :t, 'owner_app', :membership, 12.5, 40960, 'audio/ogg', 'voice/1.ogg')"
    ),
    "voice_note_proposals": (
        "INSERT INTO voice_note_proposals (id, tenant_id, voice_note_id, kind, text, confidence,"
        " evidence) VALUES (gen_random_uuid(), :t, :note, 'task', 'Call the forwarder', 0.8,"
        ' CAST(\'{"start_ms": 0, "end_ms": 1200, "quote": "call them"}\' AS jsonb))'
    ),
    "translation_glossary": (
        "INSERT INTO translation_glossary (id, tenant_id, term, language, translation)"
        " VALUES (gen_random_uuid(), :t, 'bill of lading', 'es', 'conocimiento de embarque')"
    ),
}


def _rows(dsn: str, tenant: uuid.UUID, ids: dict[str, uuid.UUID]) -> uuid.UUID:
    """One row in every tenant table (the proposal linked to its note); returns the note id."""
    note = uuid.uuid4()
    params = {
        "t": tenant,
        "membership": ids["membership"],
        "approval": ids["approval"],
        "note": note,
        "hash": uuid.uuid4().hex * 2,
    }
    for table in TENANT_TABLES:
        run(dsn, INSERTS[table], tenant, **params)
    return note


def _channel(dsn: str, user: uuid.UUID, address: str, *, verified: bool = True) -> None:
    run(
        dsn,
        "INSERT INTO user_channels (id, user_id, channel, address, verified_at)"
        " VALUES (gen_random_uuid(), :u, 'whatsapp', :a, CASE WHEN :v THEN now() END)",
        u=user,
        a=address,
        v=verified,
    )


def _count(dsn: str, sql: str, tenant: uuid.UUID = TENANT_A) -> int:
    [(n,)] = run(dsn, sql, tenant)
    return int(n)


def _rls(dsn: str, table: str) -> tuple[bool, bool]:
    [(enabled, forced)] = run(
        dsn,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = :t",
        t=table,
    )
    return bool(enabled), bool(forced)


def test_ac5_round_trip_with_data(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, PARENT)
    _widen(dsn, OTHER)
    before = _values(dsn)
    assert OTHER in before
    assert not (before & FEATURES)
    _feature(dsn, "purser")
    ids = _workspace(dsn, TENANT_A)
    assert _tables(dsn) == set()
    assert _phone_columns(dsn) == set()

    command.upgrade(empty_db, "0597")
    assert _values(dsn) == before | FEATURES
    assert _tables(dsn) == NEW_TABLES
    assert _phone_columns(dsn) == PHONE_COLUMNS
    for feature in sorted(FEATURES):
        _feature(dsn, feature)
    note = _rows(dsn, TENANT_A, ids)
    _channel(dsn, ids["user"], "+971501234567")
    run(
        dsn,
        "UPDATE memberships SET phone_approval_limit_amount = 2500.5,"
        " phone_approval_limit_currency = 'USD' WHERE id = :m",
        m=ids["membership"],
    )
    [(note_status, edited, untrusted)] = run(
        dsn, "SELECT status, transcript_edited, untrusted FROM voice_notes"
    )
    assert (note_status, edited, untrusted) == ("stored", False, False)
    [(proposal_note, proposal_status)] = run(
        dsn, "SELECT voice_note_id, status FROM voice_note_proposals"
    )
    assert (proposal_note, proposal_status) == (note, "proposed")
    [(kinds,)] = run(dsn, "SELECT kinds FROM member_channel_prefs")
    assert kinds == []
    [(attempts, version)] = run(dsn, "SELECT verification_attempts, version FROM user_channels")
    assert (attempts, version) == (0, 1)
    for table in TENANT_TABLES:
        assert _rls(dsn, table) == (True, True), table
        assert _count(dsn, f"SELECT count(*) FROM {table}") == 1, table
    assert _rls(dsn, "user_channels") == (False, False)

    command.downgrade(empty_db, PARENT)
    assert _tables(dsn) == set()
    assert _phone_columns(dsn) == set()
    assert _values(dsn) == before
    assert [r[0] for r in run(dsn, "SELECT feature FROM ai_feature_settings")] == ["purser"]
    assert _count(dsn, "SELECT count(*) FROM memberships") == 1
    assert _count(dsn, "SELECT count(*) FROM approvals") == 1
    assert _count(dsn, "SELECT count(*) FROM parties") == 1

    command.upgrade(empty_db, "head")
    assert _values(dsn) >= before | FEATURES
    assert _tables(dsn) == NEW_TABLES
    assert _phone_columns(dsn) == PHONE_COLUMNS


def test_ac6_tenant_isolation(empty_db: Config) -> None:
    owner = _owner(empty_db)
    command.upgrade(empty_db, "head")
    a = _workspace(owner, TENANT_A)
    b = _workspace(owner, TENANT_B)
    note_a = _rows(owner, TENANT_A, a)
    _rows(owner, TENANT_B, b)
    app = _app(owner)
    for table in TENANT_TABLES:
        assert _count(app, f"SELECT count(*) FROM {table}", TENANT_B) == 1, table
        assert (
            _count(app, f"SELECT count(*) FROM {table} WHERE tenant_id = '{TENANT_A}'", TENANT_B)
            == 0
        ), table
    # Writing a row for another tenant is refused as well.
    params = {
        "t": TENANT_A,
        "membership": a["membership"],
        "approval": a["approval"],
        "note": note_a,
        "hash": uuid.uuid4().hex * 2,
    }
    for table in TENANT_TABLES:
        insert = INSERTS[table]
        if table == "voice_notes":
            insert = insert.replace("VALUES (:note,", "VALUES (gen_random_uuid(),")
        with pytest.raises(DBAPIError, match="row-level security"):
            run(app, insert, TENANT_B, **params)


def test_ac7_user_channels_global_and_unique(empty_db: Config) -> None:
    owner = _owner(empty_db)
    command.upgrade(empty_db, "head")
    first = _workspace(owner, TENANT_D)["user"]
    second = _workspace(owner, TENANT_E)["user"]
    assert _rls(owner, "user_channels") == (False, False)
    assert (
        _count(
            owner,
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'user_channels' AND column_name = 'tenant_id'",
        )
        == 0
    )

    app = _app(owner)
    _channel(app, first, "+971501234567")
    assert _count(app, "SELECT count(*) FROM user_channels", TENANT_B) == 1
    run(app, "UPDATE user_channels SET locale = 'ar' WHERE user_id = :u", u=first)
    with pytest.raises(DBAPIError, match="permission denied"):
        run(app, "DELETE FROM user_channels WHERE user_id = :u", u=first)

    # The number is live for the first user: nobody else can verify it.
    with pytest.raises(DBAPIError, match="uq_user_channels_live_address"):
        _channel(app, second, "+971501234567")
    # The first user can't hold a second live WhatsApp link either.
    with pytest.raises(DBAPIError, match="uq_user_channels_live_user"):
        _channel(app, first, "+971509999999", verified=False)
    # Once revoked, the number is free for another user.
    run(app, "UPDATE user_channels SET revoked_at = now() WHERE user_id = :u", u=first)
    _channel(app, second, "+971501234567")
    assert _count(app, "SELECT count(*) FROM user_channels") == 2

    for bad in ("0091987", "971501234567"):
        with pytest.raises(DBAPIError, match="ck_user_channels_address_e164"):
            _channel(app, first, bad, verified=False)


def test_ac8_constraints(empty_db: Config) -> None:
    dsn = _owner(empty_db)
    command.upgrade(empty_db, "head")
    ids = _workspace(dsn, TENANT_C)
    note = _rows(dsn, TENANT_C, ids)
    params = {
        "t": TENANT_C,
        "p": ids["party"],
        "n": note,
        "a": ids["approval"],
        "m": ids["membership"],
    }
    note_cols = (
        "INSERT INTO voice_notes (id, tenant_id, duration_seconds, size_bytes, mime_type,"
        " object_key, origin"
    )
    note_vals = " VALUES (gen_random_uuid(), :t, 1, 1, 'audio/ogg', 'k'"
    duration = (
        "INSERT INTO voice_notes (id, tenant_id, origin, size_bytes, mime_type, object_key,"
        " duration_seconds) VALUES (gen_random_uuid(), :t, 'upload', 1, 'audio/ogg', 'k', "
    )
    proposal = (
        "INSERT INTO voice_note_proposals (id, tenant_id, voice_note_id, kind, text, status,"
        " decided_at, confidence) VALUES (gen_random_uuid(), :t, :n, "
    )
    token = (
        "INSERT INTO approval_action_tokens (id, tenant_id, approval_id, approval_version,"
        " membership_id, action, token_hash, expires_at) VALUES (gen_random_uuid(), :t, :a, 1,"
        " :m, "
    )
    for bad in (
        f"{note_cols}){note_vals}, 'fax')",
        # A party's voice note must be untrusted and name the party.
        f"{note_cols}, party_id, untrusted){note_vals}, 'party_whatsapp', :p, false)",
        f"{note_cols}, untrusted){note_vals}, 'party_whatsapp', true)",
        f"{note_cols}, status){note_vals}, 'upload', 'failed')",
        f"{note_cols}, subject_type){note_vals}, 'upload', 'shipment')",
        f"{duration}-1)",
        f"{proposal}'poem', 'Write a poem', 'proposed', NULL, NULL)",
        f"{proposal}'task', 'Call them', 'accepted', NULL, NULL)",
        f"{proposal}'task', 'Call them', 'proposed', NULL, 1.5)",
        f"{proposal}'task', '', 'proposed', NULL, NULL)",
        f"{token}'delete', '{'a' * 64}', now())",
        f"{token}'approve', '{'A' * 64}', now())",
        f"{token}'approve', 'not-a-hash', now())",
        "UPDATE memberships SET phone_approval_limit_amount = 100 WHERE id = :m",
        "UPDATE memberships SET phone_approval_limit_amount = -1,"
        " phone_approval_limit_currency = 'USD' WHERE id = :m",
        "INSERT INTO member_channel_prefs (id, tenant_id, membership_id, channel,"
        " quiet_hours_start) VALUES (gen_random_uuid(), :t, :m, 'whatsapp', '22:00')",
        "INSERT INTO member_channel_prefs (id, tenant_id, membership_id, channel)"
        " VALUES (gen_random_uuid(), :t, :m, 'sms')",
        "INSERT INTO translation_glossary (id, tenant_id, term, language, translation)"
        " VALUES (gen_random_uuid(), :t, '   ', 'es', 'x')",
        "INSERT INTO ai_feature_settings (id, tenant_id, feature, enabled)"
        " VALUES (gen_random_uuid(), :t, 'telepathy', true)",
    ):
        with pytest.raises(DBAPIError, match="check"):
            run(dsn, bad, TENANT_C, **params)

    # The edge cases that must pass: an empty note, a party's untrusted note.
    run(dsn, f"{duration}0.0)", TENANT_C, **params)
    run(
        dsn,
        f"{note_cols}, party_id, untrusted){note_vals}, 'party_whatsapp', :p, true)",
        TENANT_C,
        **params,
    )

    [(token_hash,)] = run(dsn, "SELECT token_hash FROM approval_action_tokens", TENANT_C)
    with pytest.raises(DBAPIError, match="unique"):
        run(dsn, f"{token}'reject', :h, now())", TENANT_C, h=token_hash, **params)
    # One live glossary entry per term and language; an archived one frees the term.
    glossary = (
        "INSERT INTO translation_glossary (id, tenant_id, term, language, translation)"
        " VALUES (gen_random_uuid(), :t, 'bill of lading', 'es', 'B/L')"
    )
    with pytest.raises(DBAPIError, match="uq_translation_glossary_live_term"):
        run(dsn, glossary, TENANT_C, **params)
    run(dsn, "UPDATE translation_glossary SET archived_at = now()", TENANT_C)
    run(dsn, glossary, TENANT_C, **params)
