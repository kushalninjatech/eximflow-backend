"""Shipment register (RPT-04) and pending documents (RPT-05) on the real database: tracks and
phase, ETD/ETA in the workspace's time zone, parties, booking and BL; required documents still
missing or in review on open shipments, by owner and due date (ADR 0109)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core import clock
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.reports.support import (
    NOW,
    SHIP,
    cargo,
    every_row,
    ok,
    order,
    party,
    product,
    report,
    sail,
    shipment,
    so_line,
    values,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _set_timezone(ws: Workspace, zone: str) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        await s.execute(
            text("UPDATE tenants SET timezone = :z WHERE id = :t"), {"z": zone, "t": ws.tenant_id}
        )


async def test_shipment_register(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _set_timezone(ws, "Asia/Kolkata")
    h = ws.headers()
    alpha = await party(client, ws, "Alpha Chemie Synthetic GmbH", ["customer"])
    busan = await party(client, ws, "Busan Synthetic Co", ["customer"], country="KR")
    forwarder = await party(
        client, ws, "Synthetic Forwarding Ltd", ["freight_forwarder"], country="IN"
    )
    acetone = await product(client, ws)
    so = await order(client, ws, alpha, [so_line(acetone, "1000", "2.5000")])
    # ETD 30 Nov 20:00 UTC is 1 Dec 01:30 in Kolkata: the register's date filters use local days.
    first = await shipment(
        client,
        ws,
        alpha,
        so_id=so["id"],
        forwarder_id=forwarder,
        etd="2026-11-30T20:00:00Z",
        eta="2026-12-28T08:00:00Z",
    )
    await cargo(client, ws, first, so["lines"][0]["id"], "1000")
    await ok(
        await client.post(
            f"{SHIP}/{first}/transport-documents",
            json={"number": "SYNBL0001", "on_board_date": "2026-11-21"},
            headers=h,
        ),
        201,
    )
    await sail(client, ws, first)
    second = await shipment(
        client, ws, busan, destination_country="KR", pod="KRPUS", etd="2026-12-15T06:00:00Z"
    )
    data = await report(client, h, "shipment-register")
    assert data["time_zone"] == "Asia/Kolkata"
    rows = {r["id"]: r["values"] for r in data["rows"]}
    assert set(rows) == {first, second}
    one = rows[first]
    assert one["etd"] == "2026-12-01T01:30:00+05:30"
    assert (one["ops_state"], one["regulatory_state"]) == ("sailed", "post_shipment")
    assert one["order_ref"] == so["ref"]
    assert one["forwarder"].startswith("Synthetic Forwarding Ltd")
    assert one["bl_number"] == "SYNBL0001"
    assert one["customer"].startswith("Alpha Chemie")
    assert (one["pol"], one["pod"], one["destination_country"]) == ("INNSA", "DEHAM", "DE")
    assert rows[second]["ops_state"] == "planning"
    # Local-day filter: 1 Dec in Kolkata holds the first shipment's ETD.
    dec1 = await report(
        client, h, "shipment-register", filters={"etd": {"from": "2026-12-01", "to": "2026-12-01"}}
    )
    assert [r["id"] for r in dec1["rows"]] == [first]
    sailed = await report(client, h, "shipment-register", filters={"ops_state": ["sailed"]})
    assert [r["id"] for r in sailed["rows"]] == [first]
    kr = await report(client, h, "shipment-register", filters={"destination_country": "kr"})
    assert [r["id"] for r in kr["rows"]] == [second]
    by_phase = await report(client, h, "shipment-register", group_by="phase")
    labels = {g["key"]: g["label"] for g in by_phase["groups"]}
    assert labels["planning"] == "Planning"
    by_month = await report(client, h, "shipment-register", group_by="etd_month")
    assert [g["key"] for g in by_month["groups"]] == ["2026-12"]
    assert by_month["groups"][0]["count"] == 2
    search = await report(client, h, "shipment-register", filters={"q": "synbl0001"})
    assert [r["id"] for r in search["rows"]] == [first]
    assert values(await report(client, h, "shipment-register", sort="-etd"), "etd")[0].startswith(
        "2026-12-15"
    )


async def test_pending_documents(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    alpha = await party(client, ws, "Alpha Chemie Synthetic GmbH", ["customer"])
    sid = await shipment(
        client, ws, alpha, payment_method="lc_sight", incoterm="CIF", etd="2026-12-20T06:00:00Z"
    )
    reqs = await ok(await client.get(f"{SHIP}/{sid}/requirements", headers=h))
    pending: list[dict[str, Any]] = [
        d for d in reqs["documents"] if d["status"] not in ("approved", "waived")
    ]
    assert len(pending) >= 2
    late, later = pending[0]["document_type_code"], pending[1]["document_type_code"]
    await ok(
        await client.patch(
            f"{SHIP}/{sid}/requirements/{late}",
            json={"owner_user_id": str(ws.owner_id), "due_at": "2026-11-28T10:00:00Z"},
            headers=h,
        )
    )
    await ok(
        await client.patch(
            f"{SHIP}/{sid}/requirements/{later}", json={"due_at": "2026-12-05T10:00:00Z"}, headers=h
        )
    )
    data = await report(client, h, "pending-documents")
    rows = [r["values"] for r in data["rows"]]
    assert data["totals"]["count"] == len(pending)
    # Earliest due first; documents without a due date last.
    assert [r["document_type"] for r in rows[:2]] == [late, later]
    first = rows[0]
    assert (first["overdue"], first["days_to_due"]) == (True, -3)
    assert first["owner"] == "Synthetic Owner"
    assert first["status"] == "missing"
    assert rows[1]["days_to_due"] == 4
    assert rows[-1]["due_at"] is None
    overdue = await report(client, h, "pending-documents", filters={"overdue_only": True})
    assert [r["values"]["document_type"] for r in overdue["rows"]] == [late]
    mine = await report(client, h, "pending-documents", filters={"owner_id": str(ws.owner_id)})
    assert mine["totals"]["count"] == 1
    # Keyset pages over a column that is mostly NULL (NULLs last, both directions).
    for sort in ("due_at", "-due_at", "-days_to_due"):
        walked = await every_row(client, h, "pending-documents", sort=sort, limit=2)
        assert len(walked) == len(pending)
        assert len({r["id"] for r in walked}) == len(pending)
        assert walked[-1]["values"]["due_at"] is None
    by_shipment = await report(client, h, "pending-documents", group_by="shipment")
    assert by_shipment["groups"][0]["count"] == len(pending)
    # Waiving a document takes it off the report.
    await ok(
        await client.post(
            f"{SHIP}/{sid}/requirements/{later}/waive",
            json={"reason": "Synthetic test: not needed"},
            headers=h,
        )
    )
    after = await report(client, h, "pending-documents")
    assert later not in {r["values"]["document_type"] for r in after["rows"]}
