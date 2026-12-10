"""#47 custom units in buying: a goods receipt counted in a workspace's own unit (BAG50 = 50 KGM)
converts exactly; an archived unit keeps converting existing records; other tenants can't use it."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.integration.buying.support import (
    GRN,
    LOTS,
    Masters,
    import_po,
    masters,
    ok,
    po_line,
    problem,
    receipt_line,
    receive,
    warehouse,
)
from tests.integration.conftest import Workspace
from tests.integration.masters.support import with_etag

pytestmark = pytest.mark.asyncio

LISTS = "/api/v1/master-lists"
BAG50 = {
    "code": "BAG50",
    "name": "Bag of 50 kg",
    "unit_kind": "weight",
    "base_code": "KGM",
    "factor_to_base": "50",
}


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Masters:
    return await masters(client, ws)


def _line_id(po: dict[str, Any]) -> str:
    return str(po["lines"][0]["id"])


async def _add_unit(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    r = await client.post(f"{LISTS}/units", json=BAG50, headers=ws.headers())
    return dict(ok(r, 201))


async def test_ac1_receipt_in_custom_unit_converts_exactly(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    await _add_unit(client, ws)
    po = await import_po(client, ws, m)
    made = await receive(client, ws, po, [receipt_line(_line_id(po), "12", unit="BAG50")])
    [ln] = made["lines"]
    assert (ln["unit"], ln["po_unit"], ln["po_received_qty"]) == ("BAG50", "KGM", "600.0000")
    lot = ok(await client.get(f"{LOTS}/{ln['lot_id']}", headers=ws.headers()))
    assert (lot["on_hand_qty"], lot["unit"]) == ("600.0000", "KGM")


async def test_ac3_archived_unit_still_converts_existing_records(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    entry = await _add_unit(client, ws)
    po = await import_po(client, ws, m)  # the PO line exists before the archive
    r = await client.delete(
        f"{LISTS}/units/{entry['id']}", headers=with_etag(ws.headers(), entry["version"])
    )
    assert r.status_code == 204, r.text
    made = await receive(client, ws, po, [receipt_line(_line_id(po), "12", unit="BAG50")])
    assert made["lines"][0]["po_received_qty"] == "600.0000"


async def test_ac4_other_tenant_receipt_refused(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _add_unit(client, ws)
    theirs = await masters(client, other_ws)
    po = await import_po(client, other_ws, theirs, [po_line(theirs.sorbitol)])
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, other_ws),
            "lines": [receipt_line(_line_id(po), "12", unit="BAG50")],
        },
        headers=other_ws.headers(),
    )
    problem(r, 422, "unit_not_convertible")
