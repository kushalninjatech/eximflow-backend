"""Migration 0054 keeps the data and composes with other branches' subjects: the record-subject
CHECKs are extended from what the database allows (not from a frozen list), and a downgrade maps
cancelled and hand-entered LCs back to what migration 0014 accepts."""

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

PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0054")
    .down_revision
)
TENANT = uuid.uuid4()


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"SET LOCAL app.tenant_id = '{TENANT}'"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _values(url: str, table: str, constraint: str) -> set[str]:
    [(definition,)] = asyncio.run(
        _run(
            url,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname = :n AND conrelid = CAST(:t AS regclass)",
            n=constraint,
            t=table,
        )
    )
    return set(re.findall(r"'([a-z_]+)'", str(definition)))


def _subjects(url: str, table: str) -> set[str]:
    return _values(url, table, f"ck_{table}_subject_type_valid")


def _lc(url: str, lc_id: uuid.UUID, *, status: str, raw: str | None) -> None:
    asyncio.run(
        _run(
            url,
            "INSERT INTO letters_of_credit (id, tenant_id, status, lc_number, expiry_date,"
            " currency, amount, tolerance_plus_pct, tolerance_minus_pct, presentation_days,"
            " raw_text, tags, parse_warnings, amendment_count, version)"
            " VALUES (:id, :t, :s, :n, DATE '2027-03-01', 'USD', 1000, 0, 0, 21, :raw,"
            " '{}'::jsonb, ARRAY[]::text[], 0, 1)",
            id=lc_id,
            t=TENANT,
            s=status,
            n=f"SYN-{lc_id.hex[:8]}",
            raw=raw,
        )
    )


def test_subjects_extend_the_live_check_and_lcs_round_trip(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    command.upgrade(empty_db, PARENT)
    before = {t: _subjects(url, t) for t in ("comments", "file_links", "interactions")}
    exports_before = _values(url, "exports", "ck_exports_resource_valid")
    # Kinds added earlier in the chain (products and pricing: price lists) are kept throughout.
    assert all("price_list" in values for values in before.values())
    assert "price_lists" in exports_before
    # Another branch added a subject from the same parent: 0054 must keep it.
    allowed = ", ".join(f"'{v}'" for v in sorted(before["comments"]))
    asyncio.run(_run(url, "ALTER TABLE comments DROP CONSTRAINT ck_comments_subject_type_valid"))
    asyncio.run(
        _run(
            url,
            "ALTER TABLE comments ADD CONSTRAINT ck_comments_subject_type_valid CHECK"
            f" (subject_type IN ({allowed}, 'synthetic_kind'))",
        )
    )
    command.upgrade(empty_db, "0054")
    for table, old in before.items():
        now = _subjects(url, table)
        assert old | {"customs_declaration", "bank_submission"} <= now, table
    assert "synthetic_kind" in _subjects(url, "comments")

    manual, cancelled = uuid.uuid4(), uuid.uuid4()
    _lc(url, manual, status="received", raw=None)
    _lc(url, cancelled, status="cancelled", raw=":20:SYN")
    command.downgrade(empty_db, PARENT)
    rows = dict(
        (r[0], (r[1], r[2]))
        for r in asyncio.run(_run(url, "SELECT id, status, raw_text FROM letters_of_credit"))
    )
    assert rows[manual] == ("received", "")
    assert rows[cancelled] == ("closed", ":20:SYN")
    # The parent's values come back exactly (other branches' kinds included), nothing of ours.
    for table, old in before.items():
        expected = old | ({"synthetic_kind"} if table == "comments" else set())
        assert _subjects(url, table) == expected, table
    assert _values(url, "exports", "ck_exports_resource_valid") == exports_before
    command.upgrade(empty_db, "head")
