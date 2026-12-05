"""Retention per record type (ADR 0282): a workspace deletion keeps each statutory document for the
longest retention rule of the packs that apply to it, decided when the deletion is requested and
stored per document; the retention purge removes a document only after its date."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.clients.storage.base import tenant_root
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.data_rights_constants import DataRightsTimer
from app.db.session import tenant_session
from app.db.vectors import VectorRepository
from app.models.customs import CustomsDeclaration
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.data_rights.conftest import counts, ctx_of, jobs_for
from tests.integration.links_support import new_purchase_order, new_shipment
from tests.synthetic_documents import pdf

DELETION = "/api/v1/workspace/deletion-request"


async def _upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    code: str,
    shipment: uuid.UUID | None,
    issued: date | None = None,
) -> str:
    """A document of `code` with unique content (files are shared by content)."""
    data = {"document_type_code": code}
    if shipment is not None:
        data["shipment_id"] = str(shipment)
    r = await client.post(
        "/api/v1/documents",
        files={
            "file": (f"{code}.pdf", pdf([(f"{code} {uuid.uuid4().hex}", code)]), "application/pdf")
        },
        data=data,
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    doc_id: str = r.json()["id"]
    if issued is not None:
        async with tenant_session(ctx_of(ws), ws.sessions) as s:
            await s.execute(
                text("UPDATE documents SET issued_on = :d WHERE id = :id"),
                {"d": issued, "id": doc_id},
            )
    return doc_id


async def _schedule(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    name = (await client.get("/api/v1/workspace", headers=ws.headers())).json()["name"]
    r = await client.post(DELETION, json={"confirm_name": name}, headers=ws.headers())
    assert r.status_code == 202, r.text
    body: dict[str, Any] = r.json()
    return body


async def _stored(ws: Workspace) -> dict[str, tuple[date | None, str | None, bool]]:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT id, retain_until, retention_basis, retention_start_assumed"
                    " FROM documents"
                )
            )
        ).all()
    return {str(r.id): (r.retain_until, r.retention_basis, r.retention_start_assumed) for r in rows}


async def _declaration(ws: Workspace, shipment: uuid.UUID, **values: Any) -> None:
    """A customs declaration row on the shipment (the declaration API is pack-specific; only the
    country, direction and dates matter here)."""
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        entity = (
            await s.execute(
                text("SELECT entity_id FROM shipments WHERE id = :id"), {"id": shipment}
            )
        ).scalar_one()
        s.add(
            CustomsDeclaration(
                tenant_id=ws.tenant_id,
                entity_id=entity,
                shipment_id=shipment,
                type_code="EXPORT_DECLARATION",
                status_since=clock.now(),
                base_currency="USD",
                data={},
                **values,
            )
        )


def _at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=UTC)


def _files(storage: FakeStorage, ws: Workspace) -> set[str]:
    root = tenant_root(ctx_of(ws))
    return {k for k in storage.objects if k.startswith(root)}


# ---------------------------------------------------------------------- AC4, AC5, AC6


async def test_ac4_a_de_workspace_keeps_customs_10_years_and_invoices_8_then_purges_on_time(
    client: httpx.AsyncClient,
    make_workspace: WorkspaceFactory,
    other_ws: Workspace,
    storage: FakeStorage,
    vectors: VectorRepository,
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    shipment = await new_shipment(client, de)
    customs = await _upload(client, de, "CUSTOMS_DEC", shipment, date(2026, 6, 15))
    invoice = await _upload(client, de, "CI", shipment, date(2026, 6, 1))
    msds = await _upload(client, de, "MSDS", shipment, date(2026, 6, 1))
    elsewhere = await _upload(client, other_ws, "CI", None, date(2026, 6, 1))

    body = await _schedule(client, de)

    # Decided and stored at request time (EU pack rows for DE on dev: AO §147).
    stored = await _stored(de)
    assert stored[customs] == (date(2036, 12, 31), "EU:BOOKS_AND_CUSTOMS_DOCUMENTS:DE", False)
    assert stored[invoice] == (date(2034, 12, 31), "EU:ACCOUNTING_VOUCHERS:DE", False)
    assert stored[msds] == (None, None, False)  # not a statutory record
    assert (await _stored(other_ws))[elsewhere] == (None, None, False)  # another workspace

    # AC6: the response and the read list the retention per document type.
    expected = [
        {
            "document_type": "CI",
            "count": 1,
            "retain_until_max": "2034-12-31",
            "basis": "EU:ACCOUNTING_VOUCHERS:DE",
            "start_assumed": False,
        },
        {
            "document_type": "CUSTOMS_DEC",
            "count": 1,
            "retain_until_max": "2036-12-31",
            "basis": "EU:BOOKS_AND_CUSTOMS_DOCUMENTS:DE",
            "start_assumed": False,
        },
    ]
    assert body["retention_summary"] == expected
    read = await client.get(DELETION, headers=de.headers())
    assert read.status_code == 200, read.text
    assert read.json()["retention_summary"] == expected

    jobs = jobs_for(de, storage, vectors)
    request_id = uuid.UUID(body["id"])
    with clock.frozen_at(clock.now() + timedelta(days=15)):
        assert await jobs.purge(ctx_of(de), request_id) == "retaining"
    stored = await _stored(de)
    assert set(stored) == {customs, invoice}
    assert {t: n for t, n in (await counts(de)).items() if n} == {
        "tenant_data_requests": 1,
        "documents": 2,
        "timers": 1,
    }

    # AC5: kept through its date, removed only once the date has passed; reruns change nothing.
    with clock.frozen_at(_at(date(2034, 12, 31))):
        assert await jobs.retention_purge(ctx_of(de), request_id) == "retaining"
    assert set(await _stored(de)) == {customs, invoice}
    with clock.frozen_at(_at(date(2035, 1, 1))):
        assert await jobs.retention_purge(ctx_of(de), request_id) == "retaining"
        assert await jobs.retention_purge(ctx_of(de), request_id) == "retaining"
    assert set(await _stored(de)) == {customs}
    assert len(_files(storage, de)) == 1
    async with tenant_session(ctx_of(de), de.sessions) as s:
        due = (
            await s.execute(
                text(
                    "SELECT due_at FROM timers WHERE subject_id = :id AND kind = :k"
                    " AND status = 'pending'"
                ),
                {"id": body["id"], "k": DataRightsTimer.RETENTION_PURGE.value},
            )
        ).scalar_one()
    assert due.date() == date(2037, 1, 1)  # the day after the last retain_until

    with clock.frozen_at(_at(date(2036, 12, 31))):
        assert await jobs.retention_purge(ctx_of(de), request_id) == "retaining"
    with clock.frozen_at(_at(date(2037, 1, 1))):
        assert await jobs.retention_purge(ctx_of(de), request_id) == "completed"
        assert await jobs.retention_purge(ctx_of(de), request_id) == "completed"
    assert {t: n for t, n in (await counts(de)).items() if n} == {"tenant_data_requests": 1}
    assert _files(storage, de) == set()
    # The other workspace's document is untouched.
    assert (await _stored(other_ws))[elsewhere] == (None, None, False)


async def test_documents_added_after_the_request_are_decided_at_the_purge(
    client: httpx.AsyncClient,
    make_workspace: WorkspaceFactory,
    storage: FakeStorage,
    vectors: VectorRepository,
) -> None:
    de = await make_workspace(country="DE", currency="EUR", fiscal_year_start_month=1)
    shipment = await new_shipment(client, de)
    body = await _schedule(client, de)
    assert body["retention_summary"] == []
    bl = await _upload(client, de, "BL", shipment, date(2026, 3, 1))
    with clock.frozen_at(clock.now() + timedelta(days=15)):
        assert await jobs_for(de, storage, vectors).purge(ctx_of(de), uuid.UUID(body["id"])) == (
            "retaining"
        )
    # No DE row lists bills of lading: the default, 10 years from the end of the calendar year.
    assert (await _stored(de))[bl] == (date(2036, 12, 31), "default", False)


async def test_cancelling_forgets_the_decisions_and_a_new_request_decides_afresh(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    invoice = await _upload(client, ws, "CI", await new_shipment(client, ws), date(2026, 6, 15))
    await _schedule(client, ws)
    assert (await _stored(ws))[invoice] == (date(2035, 3, 31), "IN:BOOKS_OF_ACCOUNT", False)
    r = await client.delete(DELETION, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert (await _stored(ws))[invoice] == (None, None, False)
    again = await _schedule(client, ws)
    assert [i["document_type"] for i in again["retention_summary"]] == ["CI"]
    assert (await _stored(ws))[invoice] == (date(2035, 3, 31), "IN:BOOKS_OF_ACCOUNT", False)


# ------------------------------------------------------------- packs, directions and starts


async def test_ac3_an_assumed_start_is_stored_and_shown(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    ie = await make_workspace(country="IE", currency="EUR", fiscal_year_start_month=1)
    invoice = await _upload(client, ie, "CI", await new_shipment(client, ie), date(2026, 6, 1))
    body = await _schedule(client, ie)
    # TCA s.886: 6 years from the completion of the transaction, which the product doesn't hold
    # and which comes after the record: assumed a year after the end of the fiscal year.
    assert (await _stored(ie))[invoice] == (date(2033, 12, 31), "EU:TAX_RECORDS:IE", True)
    assert body["retention_summary"] == [
        {
            "document_type": "CI",
            "count": 1,
            "retain_until_max": "2033-12-31",
            "basis": "EU:TAX_RECORDS:IE",
            "start_assumed": True,
        }
    ]


async def test_customs_records_also_follow_the_declaration_country(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """An IN exporter's shipment declared at import in DE: the customs declaration document is
    kept for DE's 10 years; its invoice stays under the IN rules; a cancelled declaration's
    country doesn't count."""
    shipment = await new_shipment(client, ws)
    await _declaration(ws, shipment, country="DE", trade_direction="import")
    customs = await _upload(client, ws, "CUSTOMS_DEC", shipment, date(2026, 6, 15))
    invoice = await _upload(client, ws, "CI", shipment, date(2026, 6, 15))
    other = await new_shipment(client, ws)
    await _declaration(
        ws, other, country="DE", trade_direction="import", status="cancelled", cancel_reason="x"
    )
    customs_other = await _upload(client, ws, "CUSTOMS_DEC", other, date(2026, 6, 15))
    await _schedule(client, ws)
    stored = await _stored(ws)
    assert stored[customs] == (date(2036, 12, 31), "EU:BOOKS_AND_CUSTOMS_DOCUMENTS:DE", False)
    assert stored[invoice] == (date(2035, 3, 31), "IN:BOOKS_OF_ACCOUNT", False)
    assert stored[customs_other] == (date(2035, 3, 31), "IN:BOOKS_OF_ACCOUNT", False)


async def test_a_declaration_country_never_shortens_the_entitys_retention(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    """No pack for NZ: its records get the default; KR's 3 years for export customs documents
    don't cut that short."""
    nz = await make_workspace(country="NZ", currency="NZD", fiscal_year_start_month=4)
    shipment = await new_shipment(client, nz)
    await _declaration(
        nz,
        shipment,
        country="KR",
        trade_direction="export",
        status="filed",
        number="KR-1",
        declaration_date=date(2026, 6, 20),
    )
    customs = await _upload(client, nz, "CUSTOMS_DEC", shipment, date(2026, 6, 15))
    await _schedule(client, nz)
    assert (await _stored(nz))[customs] == (date(2036, 12, 31), "default", False)


async def test_the_export_date_comes_from_the_declaration(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    """US: export records 5 years from the date of export (15 CFR 30.10), read from the export
    declaration's exit date; the export-control row's assumed start (a year after the fiscal
    year's end, or the later exit date held) ties and loses to it."""
    us = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    shipment = await new_shipment(client, us)
    await _declaration(
        us,
        shipment,
        country="US",
        trade_direction="export",
        status="completed",
        number="US-1",
        declaration_date=date(2026, 6, 20),
        exited_on=date(2028, 2, 1),  # after the assumed start of the export-control row
    )
    invoice = await _upload(client, us, "CI", shipment, date(2026, 6, 15))
    await _schedule(client, us)
    assert (await _stored(us))[invoice] == (date(2033, 2, 1), "US:EXPORT_RECORDS", False)


async def test_a_document_on_an_import_order_follows_import_rules(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    """No shipment: the direction comes from the purchase order. US import entry records:
    5 years from entry, which the product doesn't hold for this document: assumed a year after
    the end of the fiscal year, since the goods may enter in the next one."""
    us = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    order = await new_purchase_order(client, us)
    async with tenant_session(ctx_of(us), us.sessions) as s:
        await s.execute(
            text("UPDATE purchase_orders SET trade_direction = 'import' WHERE id = :id"),
            {"id": order},
        )
    r = await client.post(
        "/api/v1/documents",
        files={"file": ("CI.pdf", pdf([(f"CI {uuid.uuid4().hex}", "CI")]), "application/pdf")},
        data={"document_type_code": "CI", "purchase_order_id": str(order)},
        headers=us.headers(),
    )
    assert r.status_code == 201, r.text
    invoice = r.json()["id"]
    async with tenant_session(ctx_of(us), us.sessions) as s:
        await s.execute(
            text("UPDATE documents SET issued_on = '2026-06-15' WHERE id = :id"), {"id": invoice}
        )
    await _schedule(client, us)
    assert (await _stored(us))[invoice] == (date(2032, 12, 31), "US:CUSTOMS_ENTRY_RECORDS", True)
