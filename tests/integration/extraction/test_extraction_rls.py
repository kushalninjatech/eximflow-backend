"""Migration 0022: forced RLS on every new table (tenant A's rows are invisible to and
unwritable by tenant B), the models match the migration, and the database guards."""

from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.session import tenant_session
from app.models.extraction import DiscrepancyAIReview, ExtractionRun, ExtractionThreshold
from tests.integration.conftest import Workspace
from tests.integration.extraction.conftest import upload
from tests.integration.shipments.conftest import make_shipment
from tests.synthetic_documents import pdf

TABLES = ("extraction_runs", "extraction_thresholds", "discrepancy_ai_reviews")


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def seed(client: httpx.AsyncClient, ws: Workspace) -> dict[str, uuid.UUID]:
    doc = await upload(client, ws, pdf(), type_code="BL_DRAFT", filename=f"{uuid.uuid4()}.pdf")
    shipment = (await make_shipment(client, ws))["id"]  # check runs link to a real shipment
    r = await client.post(
        "/api/v1/check-runs",
        json={
            "shipment_id": str(shipment),
            "fields": {"goods.hs_code": {"MASTER": "520523", "BL_DRAFT": "520524"}},
        },
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    discrepancy = r.json()["discrepancies"][0]
    async with tenant_session(ctx(ws), ws.sessions) as s:
        run = ExtractionRun(
            tenant_id=ws.tenant_id, document_id=uuid.UUID(doc["id"]), trigger="manual",
            status="queued", state={}, ai_run_ids=[],
        )  # fmt: skip
        threshold = ExtractionThreshold(
            tenant_id=ws.tenant_id, field_key="goods.hs_code", threshold=Decimal("0.9"),
            method="manual",
        )  # fmt: skip
        review = DiscrepancyAIReview(
            tenant_id=ws.tenant_id,
            discrepancy_id=uuid.UUID(discrepancy["id"]),
            check_run_id=uuid.UUID(r.json()["id"]),
            fingerprint=discrepancy["fingerprint"],
            kind="name",
            equivalent=False,
            confidence=Decimal("0.8"),
            explanation="Different.",
            model="claude-haiku-5-5",
            prompt_version="v1",
            ai_run_id=uuid.uuid4(),
            quotes=["a", "b"],
        )
        s.add_all([run, threshold, review])
        await s.flush()
        return {"extraction_runs": run.id, "extraction_thresholds": threshold.id,
                "discrepancy_ai_reviews": review.id}  # fmt: skip


async def insert(context: TenantContext, ws: Workspace, *rows: object) -> None:
    async with tenant_session(context, ws.sessions) as s:
        s.add_all(rows)
        await s.flush()


async def test_tenants_never_see_or_touch_each_others_rows(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    ids = await seed(client, ws)
    for table, row_id in ids.items():
        async with tenant_session(ctx(ws), ws.sessions) as s:
            own = (
                await s.execute(text(f"SELECT count(*) FROM {table} WHERE id = :i"), {"i": row_id})
            ).scalar_one()
        assert own == 1
        async with tenant_session(ctx(other_ws), ws.sessions) as s:
            seen = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
            changed = await s.execute(
                text(f"UPDATE {table} SET created_at = now() WHERE id = :i"),
                {"i": row_id},
            )
            deleted = await s.execute(text(f"DELETE FROM {table} WHERE id = :i"), {"i": row_id})
        assert seen == 0
        assert changed.rowcount == 0
        assert deleted.rowcount == 0


async def test_writing_a_row_for_another_tenant_is_refused(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    row = ExtractionThreshold(
        tenant_id=ws.tenant_id, field_key="goods.hs_code", threshold=Decimal("0.9"), method="manual"
    )
    with pytest.raises(DBAPIError):
        await insert(ctx(other_ws), ws, row)


@pytest.mark.parametrize(
    "values",
    [
        {"threshold": Decimal("0.4")},  # below the auto-accept floor
        {"threshold": Decimal("1.2")},
        {"method": "guessed"},
        {"field_key": "no.such_field"},
    ],
)
async def test_threshold_constraints(ws: Workspace, values: dict[str, object]) -> None:
    row: dict[str, object] = {
        "tenant_id": ws.tenant_id,
        "field_key": "goods.hs_code",
        "threshold": Decimal("0.9"),
        "method": "manual",
    } | values
    with pytest.raises((IntegrityError, DBAPIError)):
        await insert(ctx(ws), ws, ExtractionThreshold(**row))


async def test_one_active_run_per_document(client: httpx.AsyncClient, ws: Workspace) -> None:
    doc = await upload(client, ws, pdf(), type_code="CI", filename=f"{uuid.uuid4()}.pdf")
    runs = [
        ExtractionRun(
            tenant_id=ws.tenant_id,
            document_id=uuid.UUID(doc["id"]),
            trigger="manual",
            status=status,
            state={},
            ai_run_ids=[],
        )
        for status in ("queued", "running")
    ]
    with pytest.raises(IntegrityError):
        await insert(ctx(ws), ws, *runs)


def _diff(connection: Connection) -> list[object]:
    ctx_ = MigrationContext.configure(connection, opts={"compare_type": True})

    def touches(d: object) -> bool:
        items = d if isinstance(d, list) else [d]
        for entry in items:
            for part in entry if isinstance(entry, tuple) else (entry,):
                if isinstance(part, str) and part in TABLES:
                    return True
                name = getattr(part, "name", None)
                table = getattr(getattr(part, "table", None), "name", None)
                if name in TABLES or table in TABLES:
                    return True
        return False

    return [d for d in compare_metadata(ctx_, Base.metadata) if touches(d)]


async def test_migration_matches_the_models(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        assert await conn.run_sync(_diff) == []


async def test_rls_is_forced_on_the_new_tables(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname = ANY(:t)"
                ),
                {"t": list(TABLES)},
            )
        ).all()
    assert sorted(r[0] for r in rows) == sorted(TABLES)
    assert all(r[1] and r[2] for r in rows)
