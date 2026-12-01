"""Documents at the database layer: RLS isolation for every new tenant table, the seeded registry,
constraints, and the migration matching the models."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.constants import ActorType
from app.core.document_constants import FieldNormalizer
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.rls import APP_ROLE
from app.db.session import tenant_session
from app.models.document import (
    Document,
    DocumentField,
    DocumentPage,
    FieldCorrection,
    FieldEvidence,
)

TENANT_TABLES = (
    "documents",
    "document_pages",
    "document_fields",
    "field_evidence",
    "field_corrections",
)
REGISTRY_TABLES = ("document_types", "canonical_fields")
SCHEMA_V0_KEYS = (
    "shipper.name",
    "shipper.address",
    "consignee.text",
    "notify.text",
    "invoice.number",
    "invoice.date",
    "invoice.amount",
    "invoice.currency",
    "goods.description",
    "goods.hs_code",
    "goods.quantity",
    "goods.packages_count",
    "goods.net_weight_kg",
    "goods.gross_weight_kg",
    "goods.volume_cbm",
    "goods.marks",
    "goods.origin_country",
    "container.numbers",
    "container.seals",
    "transport.vessel",
    "transport.voyage",
    "transport.pol",
    "transport.pod",
    "transport.shipped_on_board_date",
    "transport.bl_number",
    "transport.freight_terms",
    "transport.clean",
    "lc.number",
    "dg.un_number",
    "dg.class",
    "dg.packing_group",
    "incoterm",
)


def ctx() -> TenantContext:
    return TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())


def document(tenant_id: uuid.UUID) -> Document:
    doc_id = uuid.uuid4()
    return Document(
        id=doc_id,
        tenant_id=tenant_id,
        lineage_id=doc_id,
        version=1,
        is_current=True,
        document_type_code="CI",
        source="received",
        status="in_review",
        storage_key="documents/sha256/aa/x",
        sha256="a" * 64,
        mime_type="application/pdf",
        size_bytes=10,
        original_filename="ci.pdf",
        render_status="pending",
    )


async def seed_all(s: AsyncSession, tenant_id: uuid.UUID) -> None:
    doc = document(tenant_id)
    s.add(doc)
    await s.flush()
    field = DocumentField(
        tenant_id=tenant_id, document_id=doc.id, field_key="invoice.number", status="needs_review"
    )
    s.add_all(
        [
            DocumentPage(
                tenant_id=tenant_id,
                document_id=doc.id,
                page_number=1,
                image_key="k",
                width_px=10,
                height_px=10,
                has_text_layer=False,
                words=[],
            ),
            field,
        ]
    )
    await s.flush()
    s.add_all(
        [
            FieldEvidence(
                tenant_id=tenant_id,
                document_field_id=field.id,
                page_number=1,
                quote="INV-1",
                source="text",
                boxes=[],
            ),
            FieldCorrection(
                tenant_id=tenant_id,
                document_id=doc.id,
                document_field_id=field.id,
                field_key="invoice.number",
                kind="confirm",
                previous_status="needs_review",
            ),
        ]
    )
    await s.flush()


async def counts(s: AsyncSession) -> dict[str, int]:
    return {
        t: (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar_one() for t in TENANT_TABLES
    }


async def test_every_document_table_is_isolated_per_tenant(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    a, b = ctx(), ctx()
    async with tenant_session(a, app_sessions) as s:
        await seed_all(s, a.tenant_id)
    async with tenant_session(b, app_sessions) as s:
        assert await counts(s) == dict.fromkeys(TENANT_TABLES, 0)
        for table in TENANT_TABLES:
            updated = await s.execute(text(f"UPDATE {table} SET updated_at = now()"))
            assert updated.rowcount == 0  # type: ignore[attr-defined]
    async with tenant_session(a, app_sessions) as s:
        assert await counts(s) == dict.fromkeys(TENANT_TABLES, 1)


@pytest.mark.parametrize("table", TENANT_TABLES)
async def test_cannot_write_rows_for_another_tenant(
    app_sessions: async_sessionmaker[AsyncSession], table: str
) -> None:
    a, b = ctx(), ctx()
    async with tenant_session(a, app_sessions) as s:
        await seed_all(s, a.tenant_id)
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(a, app_sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :b"), {"b": b.tenant_id})


async def test_app_role_sees_no_documents_without_a_tenant(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        for table in TENANT_TABLES:
            assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_registry_is_select_only_for_the_app(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        for table in REGISTRY_TABLES:
            for privilege, expected in (
                ("SELECT", True),
                ("INSERT", False),
                ("UPDATE", False),
                ("DELETE", False),
            ):
                granted = (
                    await conn.execute(
                        text("SELECT has_table_privilege(:role, :table, :p)"),
                        {"role": APP_ROLE, "table": table, "p": privilege},
                    )
                ).scalar_one()
                assert granted is expected, (table, privilege)


async def test_registry_is_seeded_consistently(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        keys = set((await conn.execute(text("SELECT key FROM canonical_fields"))).scalars())
        assert set(SCHEMA_V0_KEYS) <= keys
        assert len(keys) >= 120
        dangling = (
            await conn.execute(
                text(
                    "SELECT t.code, f FROM document_types t, unnest(t.expected_fields) f "
                    "WHERE f NOT IN (SELECT key FROM canonical_fields)"
                )
            )
        ).all()
        assert dangling == []
        normalizers = set(
            (
                await conn.execute(
                    text(
                        "SELECT DISTINCT normalizer FROM canonical_fields WHERE normalizer IS NOT NULL"
                    )
                )
            ).scalars()
        )
        assert normalizers <= {n.value for n in FieldNormalizer}
        no_fields = (
            (
                await conn.execute(
                    text("SELECT code FROM document_types WHERE cardinality(expected_fields) = 0")
                )
            )
            .scalars()
            .all()
        )
        assert no_fields == ["OTHER"]
        # Nothing jurisdiction-specific in the core catalogue (hard rule 9).
        codes = set((await conn.execute(text("SELECT code FROM document_types"))).scalars())
        assert not codes & {"SB", "SB_CHK", "EBRC", "FIRC"}


async def insert_rows(
    sessions: async_sessionmaker[AsyncSession],
    *,
    document_changes: dict[str, Any] | None = None,
    extra_document: dict[str, Any] | None = None,
    fields: list[dict[str, Any]] | None = None,
    evidence: dict[str, Any] | None = None,
) -> None:
    """Insert a document (and optionally fields and evidence) in one tenant transaction."""
    a = ctx()
    async with tenant_session(a, sessions) as s:
        doc = document(a.tenant_id)
        for key, value in (document_changes or {}).items():
            setattr(doc, key, value)
        s.add(doc)
        await s.flush()
        if extra_document is not None:
            other = document(a.tenant_id)
            for key, value in extra_document.items():
                setattr(other, key, doc.id if value == "<first>" else value)
            s.add(other)
            await s.flush()
        added: list[DocumentField] = []
        for values in fields or []:
            field = DocumentField(
                tenant_id=a.tenant_id,
                document_id=doc.id,
                **{"field_key": "invoice.number", "status": "needs_review", **values},
            )
            s.add(field)
            await s.flush()
            added.append(field)
        if evidence is not None:
            s.add(
                FieldEvidence(
                    tenant_id=a.tenant_id,
                    document_field_id=added[0].id,
                    page_number=1,
                    quote="q",
                    source="text",
                    boxes=[],
                    **evidence,
                )
            )
            await s.flush()


@pytest.mark.parametrize(
    "changes",
    [
        {"sha256": "XYZ"},
        {"status": "lost"},
        {"source": "guessed"},
        {"document_type_code": "NOPE"},
        {"size_bytes": 0},
        {"version": 0},
    ],
)
async def test_document_constraints(
    app_sessions: async_sessionmaker[AsyncSession], changes: dict[str, Any]
) -> None:
    with pytest.raises(IntegrityError):
        await insert_rows(app_sessions, document_changes=changes)


async def test_only_one_current_version_per_lineage(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(IntegrityError):
        await insert_rows(app_sessions, extra_document={"lineage_id": "<first>", "version": 2})


@pytest.mark.parametrize(
    "values",
    [
        {"status": "auto_accepted"},  # no confidence/model/prompt: hard rule 5
        {"confidence": 2},
        {"row_index": -1},
        {"field_key": "not.a.field"},
        {"status": "guessed"},
    ],
)
async def test_field_constraints(
    app_sessions: async_sessionmaker[AsyncSession], values: dict[str, Any]
) -> None:
    with pytest.raises(IntegrityError):
        await insert_rows(app_sessions, fields=[values])


async def test_auto_accepted_with_provenance_is_allowed(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    await insert_rows(
        app_sessions,
        fields=[
            {"status": "auto_accepted", "confidence": 0.99, "model": "m", "prompt_version": "p@1"}
        ],
    )


async def test_scalar_field_is_unique_per_document(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    with pytest.raises(IntegrityError):
        await insert_rows(app_sessions, fields=[{}, {}])


async def test_row_fields_are_unique_per_row(
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    row = {"field_key": "line.quantity"}
    await insert_rows(app_sessions, fields=[{**row, "row_index": 0}, {**row, "row_index": 1}])
    with pytest.raises(IntegrityError):
        await insert_rows(app_sessions, fields=[{**row, "row_index": 0}, {**row, "row_index": 0}])


@pytest.mark.parametrize(
    "box",
    [
        {"x0": 0.5, "y0": 0.1, "x1": 0.4, "y1": 0.2},  # x0 > x1
        {"x0": 0.1, "y0": 0.1, "x1": 1.2, "y1": 0.2},  # outside the page
        {"x0": 0.1, "y0": None, "x1": 0.2, "y1": 0.2},  # partial
        {"source": "guess"},
    ],
)
async def test_evidence_constraints(
    app_sessions: async_sessionmaker[AsyncSession], box: dict[str, Any]
) -> None:
    with pytest.raises(IntegrityError):
        await insert_rows(app_sessions, fields=[{}], evidence=box)


def _diff(connection: Connection) -> list[Any]:
    ctx_ = MigrationContext.configure(connection, opts={"compare_type": True})
    tables = set(TENANT_TABLES) | set(REGISTRY_TABLES)

    def touches(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for entry in items:
            for part in entry if isinstance(entry, tuple) else (entry,):
                if isinstance(part, str) and part in tables:
                    return True
                name = getattr(part, "name", None)
                table = getattr(getattr(part, "table", None), "name", None)
                if name in tables or table in tables:
                    return True
        return False

    return [d for d in compare_metadata(ctx_, Base.metadata) if touches(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []
