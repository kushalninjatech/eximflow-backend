"""Migration 0525 composes with other branches: the `agent` party role and the
`commission_agreement` subject are added to what the database allows (values another branch added
from the same parent survive), the agreements table is under forced RLS, sales orders gain their
two columns, and a downgrade removes exactly its own (a party that was only a representative
becomes `other`), then upgrades again."""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

# 0525's parent wherever the chain puts it (the lead re-chains at integration).
PARENT = str(
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0525")
    .down_revision
)
SUBJECT_CHECKS = (
    "comments",
    "file_links",
    "interactions",
    "outbound_messages",
    "desk_cases",
    "message_templates",
)


async def _run(dsn: str, sql: str, *, tenant: uuid.UUID | None = None, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{tenant or uuid.uuid4()}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _values(url: str, table: str, name: str) -> set[str]:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
            n=name,
            t=table,
        )
    )
    return set(re.findall(r"'([^']+)'", str(definition)))


def _replace(url: str, table: str, name: str, expr: str) -> None:
    asyncio.run(_run(url, f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
    asyncio.run(_run(url, f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr})"))


def _listed(values: set[str]) -> str:
    return ", ".join(f"'{v}'" for v in sorted(values))


def _columns(url: str, table: str) -> set[str]:
    rows = asyncio.run(
        _run(
            url,
            "SELECT column_name FROM information_schema.columns WHERE table_name = :t",
            t=table,
        )
    )
    return {r[0] for r in rows}


def _forced(url: str, table: str) -> bool:
    rows = asyncio.run(
        _run(
            url,
            "SELECT relforcerowsecurity FROM pg_class WHERE oid = to_regclass(:t)",
            t=table,
        )
    )
    return bool(rows and rows[0][0])


def test_migration_0525(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)

    # Another branch added a role and a subject from the same parent.
    roles = _values(url, "parties", "ck_parties_roles_valid") | {"warehouse"}
    _replace(
        url, "parties", "ck_parties_roles_valid", f"roles <@ ARRAY[{_listed(roles)}]::varchar[]"
    )
    for table in SUBJECT_CHECKS:
        name = f"ck_{table}_subject_type_valid"
        live = _values(url, table, name) | {"warehouse"}
        expr = f"subject_type IN ({_listed(live)})"
        if table == "message_templates":
            expr = f"subject_type IS NULL OR {expr}"
        _replace(url, table, name, expr)
    issuer = "ck_document_types_default_issuer_role_valid"
    before = {
        "roles": _values(url, "parties", "ck_parties_roles_valid"),
        "issuer": _values(url, "document_types", issuer),
        **{t: _values(url, t, f"ck_{t}_subject_type_valid") for t in SUBJECT_CHECKS},
    }
    assert "agent" not in before["roles"]

    command.upgrade(empty_db, "0525")
    assert _values(url, "parties", "ck_parties_roles_valid") == before["roles"] | {"agent"}
    assert _values(url, "document_types", issuer) == before["issuer"] | {"agent"}
    for table in SUBJECT_CHECKS:
        assert _values(url, table, f"ck_{table}_subject_type_valid") == before[table] | {
            "commission_agreement"
        }
    assert _forced(url, "commission_agreements")
    assert {"agent_id", "commission_agreement_id"} <= _columns(url, "sales_orders")
    assert {
        "agent_id",
        "scope_buyer_ids",
        "scope_countries",
        "basis",
        "rate_pct",
        "amount",
        "currency",
        "earned_on",
        "valid_from",
        "valid_to",
        "status",
        "version",
        "archived_at",
    } <= _columns(url, "commission_agreements")

    # Parties that are representatives, alone or with another role.
    tenant = uuid.uuid4()
    only, both = uuid.uuid4(), uuid.uuid4()
    for pid, party_roles in ((only, ["agent"]), (both, ["customer", "agent"])):
        asyncio.run(
            _run(
                url,
                "INSERT INTO parties (id, tenant_id, legal_name, roles, country, tax_ids,"
                " email_domains, is_active, version) VALUES (:id, :t, 'Reps Synthetic',"
                " CAST(:r AS varchar[]), 'AE', '[]', '{}', true, 1)",
                tenant=tenant,
                id=pid,
                t=tenant,
                r=party_roles,
            )
        )
    # The basis CHECK holds in the database too.
    insert = (
        "INSERT INTO commission_agreements (id, tenant_id, agent_id, name, basis, rate_pct,"
        " amount, currency, valid_from, status, version)"
        " VALUES (:id, :t, :a, 'GCC', :b, :r, :m, :c, '2027-01-01', 'active', 1)"
    )
    asyncio.run(
        _run(url, insert, tenant=tenant, id=uuid.uuid4(), t=tenant, a=only, b="fob_value",
             r="2.5", m=None, c=None)
    )  # fmt: skip
    for bad in (
        {"b": "fob_value", "r": None, "m": "10", "c": "USD"},
        {"b": "fixed_per_order", "r": "2.5", "m": None, "c": None},
        {"b": "fixed_per_unit", "r": None, "m": "10", "c": None},
    ):
        with pytest.raises(IntegrityError, match="ck_commission_agreements_basis_fields"):
            asyncio.run(_run(url, insert, tenant=tenant, id=uuid.uuid4(), t=tenant, a=only, **bad))

    command.downgrade(empty_db, PARENT)
    assert _values(url, "parties", "ck_parties_roles_valid") == before["roles"]
    assert _values(url, "document_types", issuer) == before["issuer"]
    for table in SUBJECT_CHECKS:
        assert _values(url, table, f"ck_{table}_subject_type_valid") == before[table]
    assert asyncio.run(_run(url, "SELECT to_regclass('commission_agreements')")) == [(None,)]
    assert not {"agent_id", "commission_agreement_id"} & _columns(url, "sales_orders")
    rows = asyncio.run(
        _run(
            url, "SELECT id, roles FROM parties WHERE id IN (:a, :b)", tenant=tenant, a=only, b=both
        )
    )
    assert {r[0]: list(r[1]) for r in rows} == {only: ["other"], both: ["customer"]}
    command.upgrade(empty_db, "head")
