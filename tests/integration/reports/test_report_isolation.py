"""Every report reads only the caller's workspace (RLS), and the number of SQL statements a report
runs doesn't grow with its rows (no N+1, ADR 0109)."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.report_constants import ReportKey
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.reports.support import (
    API,
    NOW,
    book_data,
    cargo,
    counting,
    invoice,
    ok,
    order,
    party,
    product,
    report,
    shipment,
    so_line,
)

pytestmark = pytest.mark.asyncio

P0_REPORTS = (
    ReportKey.ORDER_BOOK,
    ReportKey.SHIPMENT_REGISTER,
    ReportKey.PENDING_DOCUMENTS,
    ReportKey.RECEIVABLES_AGEING,
    ReportKey.REALISATION_PENDING,
    ReportKey.INCENTIVES_PENDING,
    ReportKey.EXPORT_REGISTER,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _trade(client: httpx.AsyncClient, ws: Workspace, n: int = 1) -> None:
    """`n` orders, each with a shipment (cargo, requirements), an invoice and an incentive claim."""
    customer = await party(client, ws, "Isolation Synthetic GmbH", ["customer"])
    item = await product(client, ws)
    for _ in range(n):
        so = await order(client, ws, customer, [so_line(item, "100", "10.0000")])
        sid = await shipment(client, ws, customer, so_id=so["id"])
        await cargo(client, ws, sid, so["lines"][0]["id"], "40", hs="29141100")
        await invoice(client, ws, so["id"], shipment_id=sid, issue_date="2026-11-01")
        await ok(
            await client.post(
                f"{API}/incentives",
                json={
                    "shipment_id": sid,
                    "programme_code": "RODTEP",
                    "declaration_ref": "7800421",
                    "declaration_date": "2026-10-14",
                    "currency": "INR",
                    "expected_amount": "100.00",
                },
                headers=ws.headers(),
            ),
            201,
        )


async def test_every_report_sees_only_its_workspace(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: WorkspaceFactory
) -> None:
    other = await make_workspace()  # also Indian: every report exists there
    await _trade(client, ws)
    # The seven P0 reports, which `_trade` gives rows; each P1 report ticket brings its own
    # isolation test with the records its report reads (an LC, a margin, ...).
    for key in P0_REPORTS:
        mine = await report(client, ws.headers(), key.value)
        assert mine["rows"], key
        theirs = await report(client, other.headers(), key.value)
        assert theirs["rows"] == [], key
        assert theirs["totals"]["count"] == 0, key
    # Another workspace's party id as a filter finds nothing either.
    ids = await ok(await client.get(f"{API}/parties", headers=ws.headers()))
    party_id = ids["items"][0]["id"]
    leaked = await report(
        client, other.headers(), "receivables-ageing", filters={"customer_id": party_id}
    )
    assert leaked["rows"] == []


@pytest.mark.parametrize(
    ("key", "group"),
    [
        ("order-book", "customer"),
        ("shipment-register", "phase"),
        ("pending-documents", "shipment"),
        ("receivables-ageing", "customer"),
        ("realisation-pending", "customer"),
        ("incentives-pending", "programme"),
        ("export-register", "invoice_month"),
    ],
)
async def test_statement_count_does_not_grow_with_rows(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine, key: str, group: str
) -> None:
    await _trade(client, ws, 1)
    with counting(api_engine) as few:
        small = await report(client, ws.headers(), key, group_by=group)
    await _trade(client, ws, 4)
    with counting(api_engine) as many:
        large = await report(client, ws.headers(), key, group_by=group)
    assert large["totals"]["count"] > small["totals"]["count"]
    assert len(many) == len(few), (key, len(few), len(many))


async def test_order_book_pages_are_fast_enough(client: httpx.AsyncClient, ws: Workspace) -> None:
    """A smoke check of the read path on a demo-sized book (the load test measures p95)."""
    import time

    await book_data(client, ws)
    await _trade(client, ws, 3)
    started = time.perf_counter()
    for _ in range(5):
        await report(client, ws.headers(), "order-book", group_by="customer")
    assert (time.perf_counter() - started) / 5 < 1.5
