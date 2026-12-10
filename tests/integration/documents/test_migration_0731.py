"""Migration 0731 (ticket #701, ADR 0720): the broker's checklist and the filed export
declaration are read in full.

Reference data only: the 14 new canonical fields hold the agreed attributes, both document types
expect the shared list (as the extraction service's registry sees it), downgrade restores both
lists and removes the new keys (a key a `document_fields` row uses stays), the upgrade statements are re-runnable (ON CONFLICT DO NOTHING),
and Document reading stores the new keys for review with evidence.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import ObjectStorage
from app.core.constants import ActorType
from app.core.extraction_constants import ExtractionStatus
from app.core.tenancy import TenantContext
from app.repositories.document import document_scope
from app.services.extraction_service import load_registry
from evals.suites.extraction.runner import ScriptedProviders
from evals.synth.documents import lakh
from evals.synth.generate import generate_shipment
from evals.synth.master import make_master
from tests.integration.conftest import Workspace
from tests.integration.extraction.conftest import (
    ai_ctx,
    queued_runs,
    render,
    runner_for,
    upload,
)
from tests.integration.test_migrations import ROOT, empty_db

__all__ = ["empty_db"]

REVISION = "0731"
PARENT = (
    ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    .get_revision(REVISION)
    .down_revision
)

# key: (label, data_type, normalizer, field_group, is_row_field, is_high_stakes, sort_order)
NEW_FIELDS: dict[str, tuple[Any, ...]] = {
    "shipper.customs_id": ("Exporter's customs registration (IEC, EORI…)", "code",
                           "upper_strip_space", "parties", False, True, 931),
    "shipper.tax_id": ("Exporter's tax number (GSTIN, VAT…)", "code",
                       "upper_strip_space", "parties", False, True, 932),
    "shipper.bank_code": ("Exporter's bank code with customs (AD code…)", "code",
                          "upper_strip_space", "parties", False, True, 933),
    "customs.value": ("Declared customs value", "money", "money", "customs", False, True, 934),
    "customs.value_local": ("Declared value in local currency", "money", "money",
                            "customs", False, False, 935),
    "customs.exchange_rate": ("Exchange rate used by customs", "number", "decimal",
                              "customs", False, False, 936),
    "customs.export_tax_basis": ("Export tax treatment (LUT, bond, tax paid)", "text",
                                 "upper_collapse_ws", "customs", False, False, 937),
    "customs.export_tax_amount": ("Export tax paid (IGST…)", "money", "money",
                                  "customs", False, True, 938),
    "customs.duty_remission_claimed": ("Duty remission declared (RoDTEP…)", "boolean", None,
                                       "customs", False, True, 939),
    "customs.exporter_declaration": ("Exporter's declaration given", "boolean", None,
                                     "customs", False, False, 940),
    "line.scheme_code": ("Item scheme code", "code", "upper_strip_space", "lines",
                         True, False, 941),
    "line.duty_remission_amount": ("Item duty remission (RoDTEP…)", "money", "money", "lines",
                                   True, True, 942),
    "line.drawback_amount": ("Item drawback", "money", "money", "lines", True, True, 943),
    "line.drawback_serial_no": ("Item drawback serial number", "code", "upper_strip_space",
                                "lines", True, False, 944),
}  # fmt: skip

EXPECTED = [
    "customs.declaration_number", "customs.declaration_date", "customs.office", "invoice.number",
    "invoice.date", "invoice.currency", "invoice.amount", "incoterm", "customs.value",
    "customs.value_local", "customs.exchange_rate", "shipper.name", "shipper.customs_id",
    "shipper.tax_id", "shipper.bank_code", "buyer.name", "consignee.text", "transport.pol",
    "transport.pod", "goods.destination_country", "goods.hs_code", "goods.packages_count",
    "goods.net_weight_kg", "goods.gross_weight_kg", "goods.marks", "customs.export_tax_basis",
    "customs.export_tax_amount", "customs.duty_remission_claimed", "customs.exporter_declaration",
    "line.description", "line.hs_code", "line.quantity", "line.amount", "line.scheme_code",
    "line.duty_remission_amount", "line.drawback_amount", "line.drawback_serial_no",
]  # fmt: skip
TYPES = ("CUSTOMS_CHECKLIST", "EXPORT_DECL")

FIELD_SQL = (
    "SELECT key, label, data_type, normalizer, master_source, field_group, is_row_field,"
    " is_high_stakes, is_sensitive, sort_order FROM canonical_fields WHERE key = ANY(:keys)"
)
EXPECTED_SQL = (
    "SELECT code, expected_fields FROM document_types"
    " WHERE code IN ('CUSTOMS_CHECKLIST', 'EXPORT_DECL')"
)


async def test_new_canonical_fields(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (await conn.execute(text(FIELD_SQL), {"keys": list(NEW_FIELDS)})).mappings().all()
    assert {r["key"] for r in rows} == set(NEW_FIELDS)
    for r in rows:
        label, data_type, normalizer, group, is_row, high, order = NEW_FIELDS[r["key"]]
        assert (
            r["label"], r["data_type"], r["normalizer"], r["master_source"], r["field_group"],
            r["is_row_field"], r["is_high_stakes"], r["is_sensitive"], r["sort_order"],
        ) == (label, data_type, normalizer, None, group, is_row, high, False, order), r["key"]  # fmt: skip


async def test_expected_fields_both_types(ws: Workspace) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with document_scope(ws.sessions)(ctx) as repos:
        registry = await load_registry(repos)
    for code in TYPES:
        assert [f.key for f in registry.fields_for(code)] == EXPECTED, code
        assert list(registry.types[code].expected_fields) == EXPECTED


# ---------------------------------------------------------------- the round trip


async def _run(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _url(cfg: Config) -> str:
    dsn = cfg.attributes["dsn"]
    assert isinstance(dsn, SecretStr)
    return dsn.get_secret_value()


def _lists(url: str) -> dict[str, list[str]]:
    return {c: list(f) for c, f in asyncio.run(_run(url, EXPECTED_SQL))}


def _present(url: str) -> set[str]:
    rows = asyncio.run(_run(url, "SELECT key FROM canonical_fields WHERE key = ANY(:k)",
                            k=list(NEW_FIELDS)))  # fmt: skip
    return {r[0] for r in rows}


def _at_parent(cfg: Config) -> None:
    """`empty_db` is shared by this module's tests: start from the parent whatever ran before."""
    assert PARENT is not None
    command.upgrade(cfg, REVISION)
    command.downgrade(cfg, PARENT)


def test_downgrade_restores_lists(empty_db: Config) -> None:
    """`empty_db` is a database of its own (never the shared test DB), so it may round-trip."""
    url = _url(empty_db)
    assert PARENT is not None
    _at_parent(empty_db)
    before = _lists(url)  # what the parent leaves, read from the database
    assert set(before) == set(TYPES)
    assert _present(url) == set()

    command.upgrade(empty_db, REVISION)
    assert _lists(url) == {"CUSTOMS_CHECKLIST": EXPECTED, "EXPORT_DECL": EXPECTED}
    assert _present(url) == set(NEW_FIELDS)

    command.downgrade(empty_db, PARENT)
    assert _lists(url) == before
    assert _present(url) == set()

    command.upgrade(empty_db, "head")
    assert _lists(url) == {"CUSTOMS_CHECKLIST": EXPECTED, "EXPORT_DECL": EXPECTED}


TENANT = "000000000000000000000000000007a1"
DOCUMENT = "000000000000000000000000000007d1"
SEED_TENANT = (
    "INSERT INTO tenants (id, name, slug, status, home_cell, country, base_currency, timezone,"
    " locale, fiscal_year_start_month, trade_roles, signatories) VALUES"
    " (:t, 'syn', 'syn-0731', 'active', 'it-1', 'IN', 'INR', 'UTC', 'en', 4,"
    " ARRAY['exporter'], '[]'::jsonb)"
)
SEED_DOCUMENT = (
    "INSERT INTO documents (id, tenant_id, lineage_id, version, is_current, document_type_code,"
    " source, status, storage_key, sha256, mime_type, size_bytes, original_filename,"
    " render_status) VALUES (:d, :t, :d, 1, true, 'CUSTOMS_CHECKLIST', 'received', 'issued',"
    " 'syn/0731.pdf', repeat('a', 64), 'application/pdf', 1, 'checklist.pdf', 'ready')"
)
SEED_FIELD = (
    "INSERT INTO document_fields (id, tenant_id, document_id, field_key, row_index, value_text,"
    " status, version) VALUES (gen_random_uuid(), :t, :d, 'shipper.customs_id', NULL,"
    " 'AAACS7421K', 'needs_review', 1)"
)


def test_downgrade_keeps_used_keys(empty_db: Config) -> None:
    url = _url(empty_db)
    assert PARENT is not None
    _at_parent(empty_db)
    before = _lists(url)
    command.upgrade(empty_db, REVISION)
    superuser = make_url(url).set(username="postgres", password="postgres")
    admin = superuser.render_as_string(hide_password=False)
    asyncio.run(_run(admin, SEED_TENANT, t=TENANT))
    asyncio.run(_run(admin, SEED_DOCUMENT, d=DOCUMENT, t=TENANT))
    asyncio.run(_run(admin, SEED_FIELD, t=TENANT, d=DOCUMENT))

    command.downgrade(empty_db, PARENT)  # still succeeds
    assert _lists(url) == before
    assert _present(url) == {"shipper.customs_id"}  # the used key stays, the rest go

    command.upgrade(empty_db, REVISION)
    assert _present(url) == set(NEW_FIELDS)
    command.upgrade(empty_db, "head")


# ---------------------------------------------------------------- Document reading


def _in_master_seed() -> tuple[int, int]:
    """A seed whose master is India-origin with two item rows."""
    for seed in range(200):
        m = make_master(seed)
        if m.customs is not None and len(m.lines) == 2:
            return seed, len(m.lines)
    raise AssertionError("no IN master with two lines")


@pytest.fixture
def scripted() -> ScriptedProviders:
    return ScriptedProviders(seed=3, misread_rate=0.0)


async def test_checklist_fields_are_read_for_review(
    client: httpx.AsyncClient,
    ws: Workspace,
    storage: ObjectStorage,
    queue: FakeTaskQueue,
    scripted: ScriptedProviders,
) -> None:
    seed, _ = _in_master_seed()
    synth = generate_shipment(seed, degrade_share=0)
    checklist = synth.files["CUSTOMS_CHECKLIST"]
    doc = await upload(client, ws, checklist.pdf, type_code="CUSTOMS_CHECKLIST")
    doc_id = str(doc["id"])
    assert await render(ws, storage, doc_id) == "rendered"
    r = await client.post(f"/api/v1/documents/{doc_id}/extract", headers=ws.headers())
    assert r.status_code == 202, r.text

    runner = runner_for(ws, storage, queue, scripted.providers)
    [run_id] = queued_runs(queue)
    scripted.current = checklist
    assert await runner.run(ai_ctx(ws), run_id) is ExtractionStatus.SUCCEEDED

    r = await client.get(f"/api/v1/documents/{doc_id}/fields", headers=ws.headers())
    assert r.status_code == 200, r.text
    fields = [f for g in r.json()["groups"] for f in g["fields"]]
    stored = {(f["key"], f["row_index"]): f for f in fields}
    iec = stored[("shipper.customs_id", None)]
    rate = stored[("customs.exchange_rate", None)]
    remission = [stored[("line.duty_remission_amount", n)] for n in (0, 1)]
    master = synth.master.customs
    assert master is not None
    assert iec["value"] == master.iec
    assert rate["normalized"] == format(master.exchange_rate.normalize(), "f")
    assert [f["value"] for f in remission] == [lakh(c.duty_remission_amount) for c in master.claims]
    for f in (iec, rate, *remission):
        assert f["status"] == "needs_review"  # no threshold rows: a person confirms
        assert f["evidence"]
        assert f["evidence"][0]["bbox"] is not None
    assert not any(f["status"] == "auto_accepted" for f in fields)
