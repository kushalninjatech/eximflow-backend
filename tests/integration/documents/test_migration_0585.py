"""Migration 0585: the `EXIT_CONFIRMATION` document type (customs' proof the goods left).

The row is seeded with the agreed values, the documents API accepts and lists uploads of the type,
and the migration downgrades to its parent (a tenant's stored exit confirmation retyped to `OTHER`,
the row gone) and upgrades again.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import URL, uploaded
from tests.integration.links_support import new_shipment
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

CODE = "EXIT_CONFIRMATION"
# 0585's parent wherever the chain puts it (the orchestrator may re-chain it at merge).
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision("0585")
    .down_revision
)
ROW_SQL = (
    "SELECT code, name, category, default_issuer_role, we_generate, directions, expected_fields,"
    " pack_code, description, sort_order, is_active FROM document_types WHERE code = :code"
)


async def test_ac1_row_seeded(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        row = (await conn.execute(text(ROW_SQL), {"code": CODE})).mappings().one()
    assert dict(row) == {
        "code": CODE,
        "name": "Customs exit confirmation",
        "category": "customs",
        "default_issuer_role": None,
        "we_generate": False,
        "directions": ["export"],
        "expected_fields": [
            "customs.declaration_number",
            "customs.declaration_date",
            "customs.office",
            "customs.release_date",
            "document.date",
        ],
        "pack_code": "_global",
        "description": (
            "Customs confirmation that the goods left the territory: the exit notification or"
            " certification of exit, an exit or export certificate, or the carrier's export"
            " manifest or report"
        ),
        "sort_order": 361,
        "is_active": True,
    }


async def test_ac2_upload_by_type(client: httpx.AsyncClient, ws: Workspace) -> None:
    shipment = await new_shipment(client, ws)
    body = await uploaded(
        client,
        ws,
        filename="exit-notification.pdf",
        document_type_code=CODE,
        shipment_id=shipment,
        doc_number="26DE000000000000E1",
    )
    assert body["document_type_code"] == CODE
    assert body["shipment_id"] == str(shipment)
    assert body["source"] == "received"

    listed = await client.get(
        URL,
        params={"shipment_id": str(shipment), "document_type_code": CODE},
        headers=ws.headers(),
    )
    assert listed.status_code == 200, listed.text
    assert [d["id"] for d in listed.json()["items"]] == [body["id"]]


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _codes(url: str) -> list[Any]:
    return asyncio.run(_run(url, "SELECT code FROM document_types WHERE code = :c", c=CODE))


TENANT = "000000000000000000000000000005a5"
DOCUMENT = "000000000000000000000000000005d5"
SEED_TENANT = (
    "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, timezone,"
    " locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
    " (:t, 'syn', 'syn-0585', 'active', 'it-1', 'DE', 'EUR', 'UTC', 'en', 1,"
    " ARRAY['exporter'], '[]'::jsonb)"
)
SEED_DOCUMENT = (
    "INSERT INTO documents (id, tenant_id, lineage_id, version, is_current, document_type_code,"
    " source, status, storage_key, sha256, mime_type, size_bytes, original_filename,"
    " render_status) VALUES (:d, :t, :d, 1, true, :c, 'received', 'issued', 'syn/0585.pdf',"
    " repeat('a', 64), 'application/pdf', 1, 'exit-notification.pdf', 'ready')"
)


def test_ac3_reversible(empty_db: Config) -> None:
    dsn = empty_db.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    url = dsn.get_secret_value()
    assert PARENT is not None
    command.upgrade(empty_db, PARENT)
    assert _codes(url) == []

    command.upgrade(empty_db, "0585")
    assert _codes(url) == [(CODE,)]

    # A tenant's stored exit confirmation, written past RLS as the cluster superuser.
    superuser = make_url(url).set(username="postgres", password="postgres")
    admin = superuser.render_as_string(hide_password=False)
    asyncio.run(_run(admin, SEED_TENANT, t=TENANT))
    asyncio.run(_run(admin, SEED_DOCUMENT, d=DOCUMENT, t=TENANT, c=CODE))

    command.downgrade(empty_db, PARENT)
    assert _codes(url) == []
    retyped = asyncio.run(
        _run(admin, "SELECT document_type_code FROM documents WHERE id = :d", d=DOCUMENT)
    )
    assert retyped == [("OTHER",)]
    forced = asyncio.run(
        _run(url, "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'documents'")
    )
    assert forced == [(True,)]

    command.upgrade(empty_db, "0585")
    assert _codes(url) == [(CODE,)]
    command.upgrade(empty_db, "head")
