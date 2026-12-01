"""The modules' opening-balance entry points on a real database (ADR 0113, 0114): the coordinator
sets a shipment's opening balance once, on a shipment whose tracks never moved; an imported
order's shipped-before quantity is a floor for amendments; refusals are clear. Synthetic data."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core.exceptions import ConflictError
from app.core.integration_constants import ImportKind
from app.core.shipment_constants import Track
from app.services.shipments.proposals import OpeningBalanceRecorded, TransitionRequested
from tests.integration.conftest import Workspace
from tests.integration.imports.opening import master_data, one, order_rows, run
from tests.integration.shipments.helpers import apply, create_shipment

SO = "/api/v1/orders/sales-orders"


async def test_the_opening_balance_is_set_once_on_a_shipment_that_never_moved(
    ws: Workspace,
) -> None:
    shipment = await create_shipment(ws)
    opening = OpeningBalanceRecorded(
        states={Track.OPS: "sailed", Track.REGULATORY: "cleared"}, reason="From the old system"
    )
    result = await apply(ws, shipment.id, opening)
    assert result.changed
    assert result.shipment.version == shipment.version + 1
    assert (result.shipment.tracks.ops.state, result.shipment.phase) == ("sailed", "in_transit")
    with pytest.raises(ConflictError) as again:
        await apply(ws, shipment.id, opening)
    assert again.value.details["code"] == "opening_balance_refused"


async def test_a_shipment_whose_tracks_moved_refuses_an_opening_balance(ws: Workspace) -> None:
    shipment = await create_shipment(ws)
    await apply(
        ws,
        shipment.id,
        TransitionRequested(track=Track.REGULATORY, to="not_applicable", reason="Courier"),
    )
    await apply(
        ws,
        shipment.id,
        TransitionRequested(track=Track.REGULATORY, to="not_started", reason="Back"),
    )
    with pytest.raises(ConflictError):
        await apply(
            ws, shipment.id, OpeningBalanceRecorded(states={Track.MONEY: "invoiced"}, reason="x")
        )


async def test_states_that_contradict_each_other_are_refused_by_the_coordinator(
    ws: Workspace,
) -> None:
    shipment = await create_shipment(ws)
    with pytest.raises(ConflictError) as exc:
        await apply(
            ws, shipment.id, OpeningBalanceRecorded(states={Track.OPS: "sailed"}, reason="x")
        )
    assert exc.value.details["missing"] == ["track:regulatory:cleared"]


async def test_an_amendment_cannot_go_below_what_shipped_before(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    await master_data(client, h)
    _, lines = await run(client, h, ImportKind.OPEN_ORDERS, *order_rows("OB-SO-555"))
    so: dict[str, Any] = await one(client, h, f"{SO}/{lines[0]['entity_id']}")
    first = so["lines"][0]
    body = {
        "reason": "Buyer cut the order",
        "changes": {
            "lines": [
                {
                    "id": ln["id"],
                    "product_id": ln["product_id"],
                    "description": ln["description"],
                    "quantity": "3000" if ln["id"] == first["id"] else ln["quantity"],
                    "unit": ln["unit"],
                    "unit_price": ln["unit_price"],
                }
                for ln in so["lines"]
            ]
        },
    }
    r = await client.post(
        f"{SO}/{so['id']}/amend", json=body, headers={**h, "If-Match": f'W/"{so["version"]}"'}
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "quantity_below_committed"
    assert Decimal(r.json()["details"]["minimum"]) == Decimal(4000)
    # The line can't be removed either: it shipped.
    body["changes"]["lines"] = [b for b in body["changes"]["lines"] if b["id"] != first["id"]]
    r = await client.post(
        f"{SO}/{so['id']}/amend", json=body, headers={**h, "If-Match": f'W/"{so["version"]}"'}
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "line_in_use"
