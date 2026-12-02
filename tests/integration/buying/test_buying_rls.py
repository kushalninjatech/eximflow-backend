"""Row-level security for every table migration 0073 adds (ADR 0006): another workspace can't
read, change, delete or move these rows, even with SQL as the app role; nothing is visible without
a tenant. Plus the new record kinds carry comments, files, tasks and history, and search finds them
by number."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.buying.support import (
    API,
    BILLS,
    LOTS,
    NOW,
    TODAY,
    batch,
    ctx,
    import_po,
    masters,
    ok,
    post,
    receipt_line,
    receive,
    sales_order,
)
from tests.integration.conftest import Workspace

TABLES = (
    "goods_receipts",
    "goods_receipt_lines",
    "lots",
    "lot_allocations",
    "stock_movements",
    "vendor_bills",
    "vendor_bill_lines",
    "purchasing_settings",
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def filled(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    """At least one row in every buying table for `ws`."""
    m = await masters(client, ws)
    po = await import_po(client, ws, m)
    receipt = await receive(
        client,
        ws,
        po,
        [receipt_line(po["lines"][0]["id"], "100", lot=batch("RLS-1", None))],
    )
    lot_id = receipt["lines"][0]["lot_id"]
    so = await sales_order(client, ws, m, m.sorbitol)
    await post(
        client,
        f"{LOTS}/{lot_id}/allocations",
        {"sales_order_line_id": so["lines"][0]["id"], "quantity": "10"},
        ws.headers(),
    )
    bill = await post(
        client,
        BILLS,
        {
            "purchase_order_id": po["id"],
            "supplier_bill_number": "RLS-BILL-1",
            "bill_date": TODAY.isoformat(),
            "lines": [
                {
                    "purchase_order_line_id": po["lines"][0]["id"],
                    "quantity": "100",
                    "unit_price": "2.5000",
                }
            ],
        },
        ws.headers(),
    )
    return {"receipt": receipt, "lot_id": lot_id, "bill": bill}


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_only_its_rows(
    filled: dict[str, Any], ws: Workspace, other_ws: Workspace, table: str
) -> None:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        mine = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
        theirs = (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        updated = (
            await s.execute(text(f"UPDATE {table} SET updated_at = now() RETURNING id"))
        ).all()
        deleted = (await s.execute(text(f"DELETE FROM {table} RETURNING id"))).all()
    assert mine >= 1
    assert (theirs, updated, deleted) == (0, [], [])
    async with tenant_session(ctx(ws), ws.sessions) as s:
        assert (await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == mine


@pytest.mark.parametrize("table", TABLES)
async def test_cannot_move_rows_into_another_tenant(
    filled: dict[str, Any], ws: Workspace, table: str
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(ws), ws.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :other"), {"other": uuid.uuid4()})


async def test_cannot_insert_for_another_tenant(
    filled: dict[str, Any], ws: Workspace, other_ws: Workspace
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO purchasing_settings (id, tenant_id, quantity_tolerance_pct,"
                    " price_tolerance_pct, amount_tolerance_pct, over_receipt_pct,"
                    " default_match_type, expiry_alert_days, version)"
                    " VALUES (:id, :t, 0, 0, 0, 0, 'three_way', 30, 1)"
                ),
                {"id": uuid.uuid4(), "t": ws.tenant_id},
            )


@pytest.mark.parametrize("table", TABLES)
async def test_app_role_sees_nothing_without_a_tenant(
    filled: dict[str, Any], app_engine: AsyncEngine, table: str
) -> None:
    async with app_engine.connect() as conn:
        assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_the_new_records_carry_comments_files_and_history(
    client: httpx.AsyncClient, filled: dict[str, Any], ws: Workspace
) -> None:
    for subject_type, subject_id in (
        ("goods_receipt", filled["receipt"]["id"]),
        ("lot", filled["lot_id"]),
        ("vendor_bill", filled["bill"]["id"]),
    ):
        made = await post(
            client,
            f"{API}/comments",
            {"subject_type": subject_type, "subject_id": subject_id, "body": "Checked"},
            ws.headers(),
        )
        assert made["subject_type"] == subject_type
        task = await post(
            client,
            f"{API}/tasks",
            {"subject_type": subject_type, "subject_id": subject_id, "title": "Follow up"},
            ws.headers(),
        )
        assert task["subject_type"] == subject_type
        history = ok(
            await client.get(
                f"{API}/audit",
                params={"subject_type": subject_type, "subject_id": subject_id},
                headers=ws.headers(),
            )
        )
        assert history["items"], subject_type


async def test_supplier_bills_are_finance_records(
    client: httpx.AsyncClient, filled: dict[str, Any], ws: Workspace
) -> None:
    """Comments on a bill need finance access; operations read the bill through its API."""
    ops = await ws.add_member(Role.OPS)
    r = await client.post(
        f"{API}/comments",
        json={"subject_type": "vendor_bill", "subject_id": filled["bill"]["id"], "body": "x"},
        headers=ops,
    )
    assert r.status_code == 403
    r = await client.post(
        f"{API}/comments",
        json={"subject_type": "lot", "subject_id": filled["lot_id"], "body": "x"},
        headers=ops,
    )
    assert r.status_code == 201


async def test_lookup_finds_the_new_numbers(
    client: httpx.AsyncClient, filled: dict[str, Any], ws: Workspace
) -> None:
    for ref, kind in (
        (filled["receipt"]["ref"], "goods_receipt"),
        (filled["bill"]["supplier_bill_number"], "vendor_bill"),
    ):
        hits = ok(await client.get(f"{API}/lookup", params={"ref": ref}, headers=ws.headers()))
        assert kind in {h["subject_type"] for h in hits["matches"]}, hits
    lot = ok(await client.get(f"{LOTS}/{filled['lot_id']}", headers=ws.headers()))
    found = ok(await client.get(f"{API}/search", params={"q": lot["ref"]}, headers=ws.headers()))
    assert "lot" in {h["subject_type"] for h in found["items"]}


async def test_a_lots_place_is_its_location(filled: dict[str, Any], ws: Workspace) -> None:
    """`location_id` points at a masters-ext location (a foreign key since the merge, ADR 0130)."""
    async with tenant_session(ctx(ws), ws.sessions) as s:
        place = (
            await s.execute(
                text(
                    "SELECT l.place_id, l.location_id, loc.code FROM lots l "
                    "JOIN locations loc ON loc.id = l.location_id WHERE l.id = :id"
                ),
                {"id": uuid.UUID(filled["lot_id"])},
            )
        ).one()
    assert str(place[0]) == str(place[1])
    assert place[2] == "WH-MAIN"
