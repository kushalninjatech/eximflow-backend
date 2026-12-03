"""Migration 0355 on the real database (ADR 0284): the four export-control tables keep each
workspace's rows to itself (read, change, delete, move, insert), show nothing without a tenant,
and hold their constraints: a not-listed classification has no code, one live classification per
product and regime, licence numbers unique per regime, money with its currency, quantities with
their unit, ISO countries, restricted deletes. The repositories read what was written."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import ActorType
from app.core.export_control_constants import ClassificationMethod, LicenceKind
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.document import Document
from app.models.export_controls import (
    EndUserStatement,
    ExportControlClassification,
    ExportLicence,
    ExportLicenceDrawdown,
)
from app.models.shipment import ShipmentLine
from app.repositories.export_controls import (
    EndUserStatementRepository,
    ExportControlClassificationRepository,
    ExportLicenceDrawdownRepository,
    ExportLicenceRepository,
)
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import party, product, shipment

TABLES = (
    "export_control_classifications",
    "export_licences",
    "export_licence_drawdowns",
    "end_user_statements",
)


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


@dataclass(frozen=True)
class Filled:
    ws: Workspace
    product_id: uuid.UUID
    party_id: uuid.UUID
    entity_id: uuid.UUID
    shipment_id: uuid.UUID
    line_id: uuid.UUID
    document_id: uuid.UUID
    classification_id: uuid.UUID
    licence_id: uuid.UUID
    drawdown_id: uuid.UUID
    statement_id: uuid.UUID


async def _document(ws: Workspace) -> uuid.UUID:
    content = uuid.uuid4().bytes
    doc = Document(
        tenant_id=ws.tenant_id,
        lineage_id=uuid.uuid4(),
        document_type_code="CI",
        source="received",
        status="approved",
        storage_key=f"synthetic/{uuid.uuid4().hex}.pdf",
        sha256=hashlib.sha256(content).hexdigest(),
        mime_type="application/pdf",
        size_bytes=len(content),
        original_filename="end-user-statement.pdf",
    )
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add(doc)
        await s.flush()
        return doc.id


async def fill(client: httpx.AsyncClient, ws: Workspace) -> Filled:
    product_id = uuid.UUID((await product(client, ws))["id"])
    end_user = await party(client, ws)
    ship = await shipment(client, ws)
    shipment_id = uuid.UUID(ship["id"])
    document_id = await _document(ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        entity_id = (
            await s.execute(text("SELECT id FROM legal_entities WHERE is_default"))
        ).scalar_one()
        line = ShipmentLine(
            tenant_id=ws.tenant_id,
            shipment_id=shipment_id,
            line_no=901,
            description="Synthetic encryption module",
            quantity=Decimal(10),
            quantity_unit="C62",
        )
        s.add(line)
        classification = await ExportControlClassificationRepository(s).add(
            ExportControlClassification(
                tenant_id=ws.tenant_id,
                product_id=product_id,
                regime="EAR",
                code="5A002",
                not_listed=False,
                list_version="15 CFR 774 Supp. 1 (2026)",
                method=ClassificationMethod.SUPPLIER,
                classified_by=ws.owner_id,
                evidence_document_id=document_id,
                review_on=date(2027, 6, 30),
            )
        )
        licence = await ExportLicenceRepository(s).add(
            ExportLicence(
                tenant_id=ws.tenant_id,
                entity_id=entity_id,
                regime="EAR",
                authority="BIS",
                number=f"D{uuid.uuid4().hex[:7].upper()}",
                kind=LicenceKind.INDIVIDUAL,
                valid_from=date(2026, 1, 1),
                valid_to=date(2027, 12, 31),
                currency="USD",
                value_cap=Decimal("250000"),
                quantity_cap=Decimal(1200),
                quantity_unit="C62",
                countries=["DE", "FR"],
                end_users=[{"name": "Synthetic Networks GmbH", "country": "DE"}],
                items=[{"code": "5A002", "product_id": str(product_id)}],
                document_id=document_id,
            )
        )
        drawdown = await ExportLicenceDrawdownRepository(s).add(
            ExportLicenceDrawdown(
                tenant_id=ws.tenant_id,
                licence_id=licence.id,
                shipment_id=shipment_id,
                shipment_line_id=line.id,
                quantity=Decimal(10),
                value=Decimal("4800.25"),
                currency="USD",
                created_by=ws.owner_id,
            )
        )
        statement = await EndUserStatementRepository(s).add(
            EndUserStatement(
                tenant_id=ws.tenant_id,
                licence_id=licence.id,
                party_id=uuid.UUID(end_user["id"]),
                document_id=document_id,
                signed_on=date(2026, 11, 1),
            )
        )
        return Filled(
            ws=ws,
            product_id=product_id,
            party_id=uuid.UUID(end_user["id"]),
            entity_id=entity_id,
            shipment_id=shipment_id,
            line_id=line.id,
            document_id=document_id,
            classification_id=classification.id,
            licence_id=licence.id,
            drawdown_id=drawdown.id,
            statement_id=statement.id,
        )


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Filled:
    return await fill(client, ws)


async def run(ws: Workspace, sql: str, **params: Any) -> Any:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return await s.execute(text(sql), params)


# ---------------------------------------------------------------- AC4: RLS on all four tables


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(filled: Filled, other_ws: Workspace, table: str) -> None:
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET created_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine == 1
    assert (theirs, updated, deleted) == (0, [], [])
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == mine


@pytest.mark.parametrize("table", TABLES)
async def test_cannot_move_rows_into_another_tenant(filled: Filled, table: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(filled.ws, f"UPDATE {table} SET tenant_id = :other", other=uuid.uuid4())


async def test_cannot_insert_for_another_tenant(filled: Filled, other_ws: Workspace) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            other_ws,
            "INSERT INTO export_control_classifications (id, tenant_id, product_id, regime,"
            " not_listed, list_version, method, classified_by, version)"
            " VALUES (:id, :t, :p, 'EAR', true, 'v1', 'self', :u, 1)",
            id=uuid.uuid4(),
            t=filled.ws.tenant_id,
            p=filled.product_id,
            u=filled.ws.owner_id,
        )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: Filled, app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_another_tenants_repositories_find_nothing(
    filled: Filled, other_ws: Workspace
) -> None:
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        assert await ExportLicenceRepository(s).get_one(filled.licence_id) is None
        assert (
            await ExportControlClassificationRepository(s).live_for(filled.product_id, "EAR")
            is None
        )
        assert await ExportLicenceDrawdownRepository(s).for_licences([filled.licence_id]) == {}
        assert await EndUserStatementRepository(s).for_party(filled.party_id) == []


# ---------------------------------------------------------------- AC5 + constraints


async def test_a_not_listed_classification_with_a_code_is_refused(filled: Filled) -> None:
    with pytest.raises(IntegrityError, match="code_or_not_listed"):
        await run(
            filled.ws,
            "UPDATE export_control_classifications SET not_listed = true WHERE id = :id",
            id=filled.classification_id,
        )
    with pytest.raises(IntegrityError, match="code_or_not_listed"):
        await run(
            filled.ws,
            "UPDATE export_control_classifications SET code = NULL WHERE id = :id",
            id=filled.classification_id,
        )
    # Not listed and no code is fine.
    await run(
        filled.ws,
        "UPDATE export_control_classifications SET not_listed = true, code = NULL WHERE id = :id",
        id=filled.classification_id,
    )


async def test_one_live_classification_per_product_and_regime(filled: Filled) -> None:
    def second(regime: str) -> ExportControlClassification:
        return ExportControlClassification(
            tenant_id=filled.ws.tenant_id,
            product_id=filled.product_id,
            regime=regime,
            code=None,
            not_listed=True,
            list_version="v2",
            method=ClassificationMethod.SELF,
            classified_by=filled.ws.owner_id,
        )

    with pytest.raises(IntegrityError, match="uq_export_control_classifications_live"):
        async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
            await ExportControlClassificationRepository(s).add(second("EAR"))
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        repo = ExportControlClassificationRepository(s)
        await repo.add(second("EU_DUAL_USE"))  # another regime
        old = await repo.live_for(filled.product_id, "EAR", lock=True)
        assert old is not None
        old.archived_at = clock.now()
        await repo.flush()
        await repo.add(second("EAR"))  # replaces the archived one
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        repo = ExportControlClassificationRepository(s)
        live = await repo.for_products([filled.product_id])
        assert [(c.regime, c.not_listed) for c in live[filled.product_id]] == [
            ("EAR", True),
            ("EU_DUAL_USE", True),
        ]
        rows, cursor = await repo.search(product_id=filled.product_id, include_archived=True)
        assert (len(rows), cursor) == (3, None)


@pytest.mark.parametrize(
    ("sql", "constraint"),
    [
        ("method = 'guess'", "method_valid"),
        ("regime = ' '", "regime_not_blank"),
        ("code = ''", "code_not_blank"),
    ],
)
async def test_classification_checks(filled: Filled, sql: str, constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        await run(filled.ws, f"UPDATE export_control_classifications SET {sql}")


async def test_licence_numbers_are_unique_per_regime(filled: Filled) -> None:
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        licence = await ExportLicenceRepository(s).get_one(filled.licence_id)
        assert licence is not None
        number = licence.number

    def another(regime: str) -> ExportLicence:
        return ExportLicence(
            tenant_id=filled.ws.tenant_id,
            entity_id=filled.entity_id,
            regime=regime,
            authority="BIS",
            number=number,
            kind=LicenceKind.INDIVIDUAL,
        )

    with pytest.raises(IntegrityError, match="uq_export_licences_tenant_regime_number"):
        async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
            await ExportLicenceRepository(s).add(another("EAR"))
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        repo = ExportLicenceRepository(s)
        await repo.add(another("UK_SECL"))
        found = await repo.by_number("EAR", number)
        assert found is not None
        assert found.id == filled.licence_id


async def test_licence_defaults_and_reads(filled: Filled) -> None:
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        repo = ExportLicenceRepository(s)
        bare = await repo.add(
            ExportLicence(
                tenant_id=filled.ws.tenant_id,
                entity_id=filled.entity_id,
                regime="UK_SECL",
                authority="ECJU",
                number="OGEL-DU",
                kind=LicenceKind.GENERAL,
                general_name="OGEL Dual-Use Items",
            )
        )
        await repo.refresh(bare)
        assert (bare.value_used, bare.quantity_used, bare.countries) == (Decimal(0), Decimal(0), [])
        assert (bare.end_users, bare.items, bare.version) == ([], [], 1)
        valid, _ = await repo.search(regime="EAR", valid_on=date(2026, 6, 1))
        expired, _ = await repo.search(regime="EAR", valid_on=date(2028, 1, 1))
        mine, _ = await repo.search(entity_id=filled.entity_id)
    assert [x.id for x in valid] == [filled.licence_id]
    assert expired == []
    assert {x.id for x in mine} == {filled.licence_id, bare.id}


@pytest.mark.parametrize(
    ("sql", "constraint"),
    [
        ("kind = 'open'", "kind_valid"),
        ("kind = 'general', general_name = NULL", "general_named"),
        ("valid_to = '2025-12-31'", "validity_order"),
        ("currency = 'usd'", "currency_format"),
        ("currency = NULL", "value_has_currency"),
        ("quantity_unit = NULL", "quantity_has_unit"),
        ("value_cap = 0", "value_cap_positive"),
        ("quantity_cap = -1", "quantity_cap_positive"),
        ("value_used = -1", "value_used_not_negative"),
        ("quantity_used = -0.0001", "quantity_used_not_negative"),
        ("countries = ARRAY['D1']", "countries_format"),
        ("countries = ARRAY['de']", "countries_format"),
        ("countries = ARRAY['DE', NULL]", "countries_format"),
        ("end_users = '{}'::jsonb", "end_users_array"),
        ("items = '\"5A002\"'::jsonb", "items_array"),
        ("number = ''", "number_not_blank"),
    ],
)
async def test_licence_checks(filled: Filled, sql: str, constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        await run(filled.ws, f"UPDATE export_licences SET {sql}")


@pytest.mark.parametrize(
    ("sql", "constraint"),
    [
        ("quantity = NULL, value = NULL, currency = NULL", "draws_something"),
        ("quantity = 0", "quantity_positive"),
        ("value = 0", "value_positive"),
        ("currency = NULL", "value_has_currency"),
        ("value = NULL", "value_has_currency"),
        ("currency = 'US1'", "currency_format"),
    ],
)
async def test_drawdown_checks(filled: Filled, sql: str, constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        await run(filled.ws, f"UPDATE export_licence_drawdowns SET {sql}")


async def test_statement_validity_order(filled: Filled) -> None:
    with pytest.raises(IntegrityError, match="validity_order"):
        await run(filled.ws, "UPDATE end_user_statements SET valid_to = '2026-10-31'")


async def test_drawdowns_and_statements_read_by_licence(filled: Filled) -> None:
    async with tenant_session(ctx(filled.ws), filled.ws.sessions) as s:
        drawdowns = ExportLicenceDrawdownRepository(s)
        [drawdown] = (await drawdowns.for_licences([filled.licence_id]))[filled.licence_id]
        assert (drawdown.id, drawdown.value, drawdown.currency) == (
            filled.drawdown_id,
            Decimal("4800.2500"),
            "USD",
        )
        assert [d.id for d in await drawdowns.for_shipment(filled.shipment_id)] == [
            filled.drawdown_id
        ]
        drawdown.reversed_at = clock.now()
        await drawdowns.flush()
        assert await drawdowns.for_licences([filled.licence_id], include_reversed=False) == {}
        assert await drawdowns.for_licences([]) == {}
        statements = EndUserStatementRepository(s)
        [statement] = (await statements.for_licences([filled.licence_id]))[filled.licence_id]
        assert statement.id == filled.statement_id
        assert [x.id for x in await statements.for_party(filled.party_id)] == [statement.id]


@pytest.mark.parametrize(
    ("table", "attr", "referenced_by"),
    [
        ("products", "product_id", "export_control_classifications"),
        ("export_licences", "licence_id", "export_licence_drawdowns|end_user_statements"),
        ("documents", "document_id", "export_control_classifications|export_licences|end_user_"),
        ("parties", "party_id", "end_user_statements"),
        ("shipment_lines", "line_id", "export_licence_drawdowns"),
    ],
)
async def test_deletes_are_restricted(
    filled: Filled, table: str, attr: str, referenced_by: str
) -> None:
    with pytest.raises(IntegrityError, match=referenced_by):
        await run(filled.ws, f"DELETE FROM {table} WHERE id = :id", id=getattr(filled, attr))
