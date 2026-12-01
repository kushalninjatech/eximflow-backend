"""Row-level security for every table migration 0055 adds (ADR 0006): another workspace can't
read, change, delete or move these rows, even with SQL as the app role; nothing is visible without
a tenant. Plus the subject CHECKs now accept the new record kinds."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import (
    IRMS,
    allocate,
    ctx,
    ebrc_json,
    ebrc_record,
    import_ebrcs,
    irm,
    note,
)
from tests.integration.payments.support import (
    API,
    NOW,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
)

TABLES = (
    "invoice_notes",
    "inward_remittances",
    "inward_remittance_allocations",
    "realisation_certificates",
    "workspace_country_packs",
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> Workspace:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="100.00")
    await note(client, ws, inv["id"], "credit", "1.00")
    p = await payment(client, ws, "99.00")
    await allocate(client, ws, p["id"], inv["id"], "99.00")
    remittance = await irm(client, ws, "99.00")
    ok(
        await client.post(
            f"{IRMS}/{remittance['id']}/allocations",
            json={"lines": [{"amount": "99.00", "invoice_id": inv["id"]}]},
            headers=if_match(ws.headers(), remittance["version"]),
        )
    )
    await import_ebrcs(client, ws, ebrc_json(ebrc_record("SYN-RLS-1", "99.00", bill=inv["ref"])))
    ok(
        await client.put(
            f"{API}/workspace/country-packs", json={"codes": ["AE"]}, headers=ws.headers()
        )
    )
    return ws


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(
    filled: Workspace, other_ws: Workspace, table: str
) -> None:
    async with tenant_session(ctx(filled), filled.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET updated_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert (theirs, updated, deleted) == (0, [], [])
    async with tenant_session(ctx(filled), filled.sessions) as s:
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == mine


@pytest.mark.parametrize("table", TABLES)
async def test_cannot_move_rows_into_another_tenant(filled: Workspace, table: str) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(filled), filled.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :other"), {"other": uuid.uuid4()})


async def test_cannot_insert_for_another_tenant(filled: Workspace, other_ws: Workspace) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO workspace_country_packs (id, tenant_id, pack_code)"
                    " VALUES (:id, :t, 'US')"
                ),
                {"id": uuid.uuid4(), "t": filled.tenant_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: Workspace, app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_new_records_carry_comments_and_files(
    client: httpx.AsyncClient, filled: Workspace
) -> None:
    async with tenant_session(ctx(filled), filled.sessions) as s:
        remittance_id = (await s.execute(text("SELECT id FROM inward_remittances"))).scalar_one()
        note_id = (await s.execute(text("SELECT id FROM invoice_notes"))).scalar_one()
        cert_id = (await s.execute(text("SELECT id FROM realisation_certificates"))).scalar_one()
    for subject_type, subject_id in (
        ("inward_remittance", remittance_id),
        ("invoice_note", note_id),
        ("realisation_certificate", cert_id),
    ):
        made = await post(
            client,
            f"{API}/comments",
            {"subject_type": subject_type, "subject_id": str(subject_id), "body": "Checked"},
            filled.headers(),
        )
        assert made["subject_type"] == subject_type
        history = ok(
            await client.get(
                f"{API}/audit",
                params={"subject_type": subject_type, "subject_id": str(subject_id)},
                headers=filled.headers(),
            )
        )
        assert history["items"], subject_type
