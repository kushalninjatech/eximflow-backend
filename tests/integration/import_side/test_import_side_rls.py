"""Import side tables on Postgres (#78, ADR 0283): tenant isolation for all three (another
workspace can't read, change, delete or insert rows), the repositories' `get`, lists and keyset
pages, and the constraints the contract promises (live-unique filings, one row per levy and line,
CHECKs, defaults, CASCADE from declaration lines, RESTRICT from shipments)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core import clock
from app.core.constants import ActorType, AdvanceFilingStatus, DutySource, TradeDirection
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.customs import CustomsDeclaration, CustomsDeclarationLine
from app.models.import_side import AdvanceFilingRecord, CustomsDutyLine, ShipmentPreAlert
from app.packs.facts import FactStatus, FilingParty
from app.repositories.import_side import (
    AdvanceFilingRepository,
    CustomsDutyLineRepository,
    ShipmentPreAlertRepository,
)
from app.schemas.import_side import AdvanceFilingRead, DeclarationDutyLine, PreAlertRead
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import make_party, make_shipment

pytestmark = pytest.mark.asyncio

TABLES = ("shipment_pre_alerts", "advance_filings", "customs_duty_lines")
T0 = clock.now().replace(microsecond=0)


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM, actor_id=None)


async def import_shipment(client: httpx.AsyncClient, ws: Workspace) -> uuid.UUID:
    customer = await make_party(client, ws, name="Synthetic Supplier GmbH")
    body = await make_shipment(
        client,
        ws,
        customer,
        trade_direction="import",
        origin_country="DE",
        destination_country="IN",
        pol="DEHAM",
        pod="INNSA",
    )
    return uuid.UUID(body["id"])


async def bill_of_entry(ws: Workspace, shipment_id: uuid.UUID, lines: int = 2) -> list[uuid.UUID]:
    """An import declaration with `lines` lines (ORM, synthetic); returns the line ids in order."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        declaration = CustomsDeclaration(
            tenant_id=ws.tenant_id,
            shipment_id=shipment_id,
            country="IN",
            type_code="BILL_OF_ENTRY",
            trade_direction=TradeDirection.IMPORT,
            status_since=T0,
            base_currency="INR",
            value_basis="CIF",
        )
        s.add(declaration)
        await s.flush()
        rows = [
            CustomsDeclarationLine(
                tenant_id=ws.tenant_id,
                declaration_id=declaration.id,
                line_no=n,
                description=f"Synthetic resin grade {n}",
                value=Decimal("1000000"),
            )
            for n in range(1, lines + 1)
        ]
        s.add_all(rows)
        await s.flush()
        return [r.id for r in rows]


def pre_alert(ws: Workspace, shipment_id: uuid.UUID, **kw: Any) -> ShipmentPreAlert:
    fields: dict[str, Any] = {
        "tenant_id": ws.tenant_id,
        "shipment_id": shipment_id,
        "received_at": T0,
        "transport_doc_no": "SYNU1234567",
        "eta": T0 + timedelta(days=20),
        "documents": [{"document_type": "CI", "document_id": None, "received": True}],
    }
    fields.update(kw)
    return ShipmentPreAlert(**fields)


def filing(ws: Workspace, shipment_id: uuid.UUID, **kw: Any) -> AdvanceFilingRecord:
    fields: dict[str, Any] = {
        "tenant_id": ws.tenant_id,
        "shipment_id": shipment_id,
        "pack": "IN",
        "code": "BILL_OF_ENTRY",
        "name": "Bill of entry, before arrival",
        "mode": "sea",
        "event": "arrival",
        "filer": FilingParty.IMPORTER,
        "due_at": T0 + timedelta(days=19),
        "due_rule": "Before the end of the day preceding the day of arrival",
        "time_zone": "Asia/Kolkata",
        "fact_status": FactStatus.VERIFIED,
    }
    fields.update(kw)
    return AdvanceFilingRecord(**fields)


def duty(ws: Workspace, line_id: uuid.UUID, **kw: Any) -> CustomsDutyLine:
    fields: dict[str, Any] = {
        "tenant_id": ws.tenant_id,
        "declaration_line_id": line_id,
        "levy_code": "BCD",
        "levy_name": "Basic customs duty",
        "position": 1,
        "base_amount": Decimal("1000000"),
        "rate": Decimal("7.5"),
        "amount": Decimal("75000"),
        "currency": "INR",
        "recoverable": False,
        "source": DutySource.PACK,
        "fact_status": FactStatus.VERIFIED,
    }
    fields.update(kw)
    return CustomsDutyLine(**fields)


async def add(ws: Workspace, *rows: Any) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        s.add_all(rows)


async def count(ws: Workspace, table: str) -> int:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        return int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def one(ws: Workspace, table: str) -> dict[str, Any]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        row = (await s.execute(text(f"SELECT * FROM {table} LIMIT 1"))).mappings().one()
    return dict(row)


# ---------------------------------------------------------------- tenant isolation (AC2)


async def test_every_import_side_table_is_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    [line_id, _] = await bill_of_entry(ws, sid)
    await add(ws, pre_alert(ws, sid), filing(ws, sid), duty(ws, line_id))

    for table in TABLES:
        assert await count(ws, table) == 1, table
        assert await count(other_ws, table) == 0, table
        # Another workspace can neither change nor delete the rows it can't see.
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            changed = await s.execute(text(f"UPDATE {table} SET tenant_id = tenant_id"))
            deleted = await s.execute(text(f"DELETE FROM {table}"))
            assert changed.rowcount == 0, table  # type: ignore[attr-defined]
            assert deleted.rowcount == 0, table  # type: ignore[attr-defined]
        assert await count(ws, table) == 1, table
        # ... nor write a row into the first workspace (the policy's WITH CHECK).
        row = await one(ws, table)
        row["id"] = uuid.uuid4()
        columns = ", ".join(row)
        params = {k: json.dumps(v) if isinstance(v, dict | list) else v for k, v in row.items()}
        values = ", ".join(
            f"CAST(:{c} AS jsonb)" if isinstance(v, dict | list) else f":{c}"
            for c, v in row.items()
        )
        with pytest.raises(DBAPIError, match="row-level security"):
            async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
                await s.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({values})"), params)


async def test_repositories_do_not_return_another_workspaces_rows(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    [line_id, _] = await bill_of_entry(ws, sid)
    alert, record, levy = pre_alert(ws, sid), filing(ws, sid), duty(ws, line_id)
    await add(ws, alert, record, levy)

    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        assert await ShipmentPreAlertRepository(s).get(alert.id) is None
        assert await AdvanceFilingRepository(s).get(record.id) is None
        assert await CustomsDutyLineRepository(s).get(levy.id) is None
        assert await ShipmentPreAlertRepository(s).list_for_shipment(sid) == []
        assert await AdvanceFilingRepository(s).list_for_shipment(sid) == []
        assert await CustomsDutyLineRepository(s).list_for_line(line_id) == []
        assert await AdvanceFilingRepository(s).search() == ([], None)


# ---------------------------------------------------------------- repositories (AC4)


async def test_pre_alert_repository_get_list_and_page(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    other_sid = await import_shipment(client, ws)
    alerts = [pre_alert(ws, sid, received_at=T0 + timedelta(hours=h)) for h in range(5)]
    archived = pre_alert(ws, sid, received_at=T0 + timedelta(hours=9), archived_at=T0)
    elsewhere = pre_alert(ws, other_sid)
    await add(ws, *alerts, archived, elsewhere)
    newest_first = [a.id for a in reversed(alerts)]

    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = ShipmentPreAlertRepository(s)
        got = await repo.get(alerts[0].id)
        assert got is not None
        read = PreAlertRead.model_validate(got)
        assert read.documents[0].document_type == "CI"
        assert read.transport_doc_no == "SYNU1234567"

        assert [a.id for a in await repo.list_for_shipment(sid)] == newest_first
        with_archived = await repo.list_for_shipment(sid, include_archived=True)
        assert [a.id for a in with_archived] == [archived.id, *newest_first]

        first, cursor = await repo.search(shipment_id=sid, limit=2)
        assert [a.id for a in first] == newest_first[:2]
        assert cursor is not None
        second, cursor = await repo.search(shipment_id=sid, cursor=cursor, limit=2)
        assert [a.id for a in second] == newest_first[2:4]
        last, end = await repo.search(shipment_id=sid, cursor=cursor, limit=2)
        assert [a.id for a in last] == newest_first[4:]
        assert end is None
        everywhere, _ = await repo.search(limit=50)
        assert {a.id for a in everywhere} == {*newest_first, elsewhere.id}


async def test_advance_filing_repository_get_list_and_page(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    later = filing(ws, sid, code="ENS", due_at=T0 + timedelta(days=30))
    sooner = filing(ws, sid, code="ISF", due_at=T0 + timedelta(days=2))
    unknown = filing(ws, sid, code="AMS", due_at=None)
    filed = filing(
        ws,
        sid,
        code="BILL_OF_ENTRY",
        status=AdvanceFilingStatus.FILED,
        reference="BE-0001",
        filed_at=T0,
        due_at=T0 + timedelta(days=5),
    )
    gone = filing(ws, sid, code="OLD", archived_at=T0)
    for row in (later, sooner, unknown, filed, gone):
        await add(ws, row)  # one transaction each: created_at follows this order

    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = AdvanceFilingRepository(s)
        got = await repo.get(filed.id)
        assert got is not None
        read = AdvanceFilingRead.model_validate(got)
        assert (read.status, read.reference, read.version) == (
            AdvanceFilingStatus.FILED,
            "BE-0001",
            1,
        )
        assert read.filer is FilingParty.IMPORTER

        listed = await repo.list_for_shipment(sid)
        assert [f.id for f in listed] == [sooner.id, filed.id, later.id, unknown.id]
        assert gone.id in {f.id for f in await repo.list_for_shipment(sid, include_archived=True)}

        page, cursor = await repo.search(shipment_id=sid, limit=2)
        assert [f.id for f in page] == [later.id, sooner.id]
        page, cursor = await repo.search(shipment_id=sid, cursor=cursor, limit=2)
        assert [f.id for f in page] == [unknown.id, filed.id]
        assert cursor is None

        pending, _ = await repo.search(statuses=[AdvanceFilingStatus.PENDING])
        assert {f.id for f in pending} == {later.id, sooner.id, unknown.id}
        due, _ = await repo.search(due_before=T0 + timedelta(days=10))
        assert {f.id for f in due} == {sooner.id, filed.id}


async def test_duty_line_repository_get_lists_and_page(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    line_1, line_2 = await bill_of_entry(ws, sid)
    [other_line] = await bill_of_entry(ws, sid, lines=1)

    def levies(line_id: uuid.UUID) -> list[CustomsDutyLine]:
        return [
            duty(ws, line_id, levy_code="IGST", levy_name="Integrated GST", position=3,
                 rate=Decimal("18"), amount=Decimal("194850"), recoverable=True),
            duty(ws, line_id),
            duty(ws, line_id, levy_code="SWS", levy_name="Social Welfare Surcharge", position=2,
                 base_amount=Decimal("75000"), rate=Decimal("10"), amount=Decimal("7500")),
        ]  # fmt: skip

    # Line 2's levies are written first: the declaration list still orders by line number.
    second, first = levies(line_2), levies(line_1)
    await add(ws, *second, *first, duty(ws, other_line))
    declaration_id = await _declaration_of(ws, line_1)

    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = CustomsDutyLineRepository(s)
        got = await repo.get(first[1].id)
        assert got is not None
        dumped = DeclarationDutyLine.model_validate(got).model_dump(mode="json")
        assert (dumped["rate"], dumped["amount"], dumped["currency"]) == (
            "7.5000",
            "75000.0000",
            "INR",
        )

        assert [d.levy_code for d in await repo.list_for_line(line_1)] == ["BCD", "SWS", "IGST"]
        listed = await repo.list_for_declaration(declaration_id)
        assert [(d.declaration_line_id, d.levy_code) for d in listed] == [
            (line_1, "BCD"),
            (line_1, "SWS"),
            (line_1, "IGST"),
            (line_2, "BCD"),
            (line_2, "SWS"),
            (line_2, "IGST"),
        ]

        seen: list[CustomsDutyLine] = []
        cursor: str | None = None
        while True:
            page, cursor = await repo.search(declaration_id=declaration_id, cursor=cursor, limit=4)
            seen += page
            if cursor is None:
                break
        assert len(seen) == 6
        assert {d.id for d in seen} == {d.id for d in listed}
        # Each declaration line's levies come together, in levy order.
        for line_id in (line_1, line_2):
            assert [d.position for d in seen if d.declaration_line_id == line_id] == [1, 2, 3]
        assert [d.declaration_line_id for d in seen] == sorted(
            (d.declaration_line_id for d in seen), key=str
        )


async def _declaration_of(ws: Workspace, line_id: uuid.UUID) -> uuid.UUID:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        line = await s.get(CustomsDeclarationLine, line_id)
        assert line is not None
        return line.declaration_id


# ---------------------------------------------------------------- constraints (AC1)


async def test_one_live_filing_per_code_and_variant(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    await add(ws, filing(ws, sid))
    with pytest.raises(IntegrityError, match="uq_advance_filings_live"):
        await add(ws, filing(ws, sid))
    # Another variant of the same filing is its own record.
    await add(ws, filing(ws, sid, variant="inland_container_depot"))
    # Once archived, the filing can be recorded again.
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE advance_filings SET archived_at = now() WHERE variant = 'default'")
        )
    await add(ws, filing(ws, sid))
    assert await count(ws, "advance_filings") == 3


async def test_one_duty_row_per_line_and_levy(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = await import_shipment(client, ws)
    line_1, line_2 = await bill_of_entry(ws, sid)
    await add(ws, duty(ws, line_1), duty(ws, line_2))
    with pytest.raises(IntegrityError, match="uq_customs_duty_lines_levy"):
        await add(ws, duty(ws, line_1, position=2))


@pytest.mark.parametrize(
    ("table", "overrides", "constraint"),
    [
        ("advance_filings", {"status": "submitted"}, "ck_advance_filings_status_valid"),
        ("advance_filings", {"filer": "customs"}, "ck_advance_filings_filer_valid"),
        ("advance_filings", {"fact_status": "guess"}, "ck_advance_filings_fact_status_valid"),
        ("customs_duty_lines", {"source": "ai"}, "ck_customs_duty_lines_source_valid"),
        ("customs_duty_lines", {"currency": "inr"}, "ck_customs_duty_lines_currency_iso"),
        ("customs_duty_lines", {"position": 0}, "ck_customs_duty_lines_position_positive"),
        (
            "customs_duty_lines",
            {"amount": Decimal("-1")},
            "ck_customs_duty_lines_amount_not_negative",
        ),
        ("customs_duty_lines", {"rate": Decimal("-1")}, "ck_customs_duty_lines_rate_not_negative"),
        (
            "customs_duty_lines",
            {"fact_status": "maybe"},
            "ck_customs_duty_lines_fact_status_valid",
        ),
        (
            "shipment_pre_alerts",
            {"documents": {"CI": True}},
            "ck_shipment_pre_alerts_documents_array",
        ),
    ],
)
async def test_check_constraints_refuse_bad_rows(
    client: httpx.AsyncClient,
    ws: Workspace,
    table: str,
    overrides: dict[str, Any],
    constraint: str,
) -> None:
    sid = await import_shipment(client, ws)
    row: Any
    if table == "advance_filings":
        row = filing(ws, sid, **overrides)
    elif table == "customs_duty_lines":
        [line_id] = await bill_of_entry(ws, sid, lines=1)
        row = duty(ws, line_id, **overrides)
    else:
        row = pre_alert(ws, sid, **overrides)
    with pytest.raises(IntegrityError, match=constraint):
        await add(ws, row)


async def test_server_defaults_fill_status_variant_and_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text(
                "INSERT INTO advance_filings (id, tenant_id, shipment_id, pack, code, name, mode,"
                " event, due_rule, fact_status, version)"
                " VALUES (:id, :tenant, :sid, 'US', 'ISF', 'Importer security filing', 'sea',"
                " 'loading', '24 hours before loading', 'to_verify', 1)"
            ),
            {"id": uuid.uuid4(), "tenant": ws.tenant_id, "sid": sid},
        )
        await s.execute(
            text(
                "INSERT INTO shipment_pre_alerts (id, tenant_id, shipment_id, received_at)"
                " VALUES (:id, :tenant, :sid, now())"
            ),
            {"id": uuid.uuid4(), "tenant": ws.tenant_id, "sid": sid},
        )
    filed = await one(ws, "advance_filings")
    assert (filed["status"], filed["variant"]) == ("pending", "default")
    assert (await one(ws, "shipment_pre_alerts"))["documents"] == []


async def test_duty_lines_go_with_their_declaration_line(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = await import_shipment(client, ws)
    line_1, line_2 = await bill_of_entry(ws, sid)
    await add(ws, duty(ws, line_1), duty(ws, line_2))
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(delete(CustomsDeclarationLine).where(CustomsDeclarationLine.id == line_1))
    async with tenant_session(ctx(ws), ws.sessions) as s:
        repo = CustomsDutyLineRepository(s)
        assert await repo.list_for_line(line_1) == []
        assert len(await repo.list_for_line(line_2)) == 1
