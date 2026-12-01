"""The money module reads customs declarations through `ShippingBillDirectory` (ADR 0104 §3):
realisations, IRM mappings and incentive claims link the shipping bill recorded in customs and
use its number, date, port and facts; without one they keep working from typed references."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import SB_DATE, event, sb_body
from tests.integration.payments.money_support import IRMS, allocate, get, irm
from tests.integration.payments.support import (
    API,
    INCENTIVES,
    NOW,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    post,
    sales_order,
    shipment,
)

DECLARATIONS = f"{API}/customs-declarations"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _sb(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, **overrides: Any
) -> dict[str, Any]:
    return ok(
        await client.post(
            DECLARATIONS, json=sb_body(shipment_id, **overrides), headers=ws.headers()
        ),
        201,
    )


async def _shipped(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    return {"customer": cust, "so": so, "shipment": ship, "invoice": inv}


async def test_a_realisation_names_the_shipping_bill_in_customs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sb = await _sb(client, ws, made["shipment"]["id"])
    p = await payment(client, ws, "12450.00")
    (record_id,) = (await allocate(client, ws, p["id"], made["invoice"]["id"], "12450.00"))[
        "realisation_ids"
    ]
    rec = (await get(client, f"{REALISATION}?invoice_id={made['invoice']['id']}", ws.headers()))[
        "items"
    ][0]
    assert rec["id"] == record_id
    assert (rec["declaration_ref"], rec["declaration_date"], rec["customs_declaration_id"]) == (
        sb["number"],
        SB_DATE.isoformat(),
        sb["id"],
    )


async def test_irm_mapping_by_declaration_id_and_by_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sb = await _sb(client, ws, made["shipment"]["id"])
    remittance = await irm(client, ws, "12450.00")
    by_id = ok(
        await client.post(
            f"{IRMS}/{remittance['id']}/allocations",
            json={
                "lines": [
                    {
                        "amount": "6000.00",
                        "invoice_id": made["invoice"]["id"],
                        "customs_declaration_id": sb["id"],
                    }
                ]
            },
            headers=if_match(ws.headers(), remittance["version"]),
        )
    )
    (line,) = by_id["allocations"]
    assert (line["customs_declaration_id"], line["declaration_ref"], line["port_code"]) == (
        sb["id"],
        sb["number"],
        "INNSA1",
    )
    assert (line["declaration_date"], line["shipment_id"]) == (
        SB_DATE.isoformat(),
        made["shipment"]["id"],
    )
    by_number = ok(
        await client.post(
            f"{IRMS}/{remittance['id']}/allocations",
            json={"lines": [{"amount": "100.00", "declaration_ref": sb["number"]}]},
            headers=if_match(ws.headers(), by_id["version"]),
        )
    )
    second = by_number["allocations"][1]
    assert (second["customs_declaration_id"], second["shipment_id"]) == (
        sb["id"],
        made["shipment"]["id"],
    )
    unknown = ok(
        await client.post(
            f"{IRMS}/{remittance['id']}/allocations",
            json={"lines": [{"amount": "1.00", "declaration_ref": "9999999"}]},
            headers=if_match(ws.headers(), by_number["version"]),
        )
    )
    assert unknown["allocations"][2]["customs_declaration_id"] is None  # typed text only


async def test_irm_mapping_refuses_other_shipments_and_drafts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    other = await _shipped(client, ws)
    theirs = await _sb(client, ws, other["shipment"]["id"])
    draft = await _sb(client, ws, made["shipment"]["id"], number=None, declaration_date=None)
    remittance = await irm(client, ws, "100.00")
    for declaration_id, code in (
        (theirs["id"], "declaration_other_shipment"),
        (draft["id"], "declaration_not_found"),
        (str(uuid.uuid4()), "declaration_not_found"),
    ):
        r = await client.post(
            f"{IRMS}/{remittance['id']}/allocations",
            json={
                "lines": [
                    {
                        "amount": "1.00",
                        "invoice_id": made["invoice"]["id"],
                        "customs_declaration_id": declaration_id,
                    }
                ]
            },
            headers=if_match(ws.headers(), remittance["version"]),
        )
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == code


async def test_incentive_claims_link_the_shipping_bill_and_read_its_facts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)  # its line claims RoDTEP
    rodtep = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": sid,
            "programme_code": "RODTEP",
            "declaration_data": {"invoice_value": "12450.00", "invoice_currency": "USD"},
        },
        ws.headers(),
    )
    assert (rodtep["customs_declaration_id"], rodtep["declaration_ref"]) == (sb["id"], sb["number"])
    assert rodtep["declaration_date"] == SB_DATE.isoformat()
    assert rodtep["declaration_data"]["rodtep_claimed"] is True
    assert rodtep["status"] == "eligible"
    assert rodtep["blockers"] == []

    # IGST refund waits for the EGM; once customs records it, the claim's next write sees it.
    igst = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": sid,
            "programme_code": "IGST_REFUND",
            "declaration_ref": sb["number"],
            "declaration_data": {"invoice_value": "12450.00", "invoice_currency": "USD"},
        },
        ws.headers(),
    )
    assert igst["customs_declaration_id"] == sb["id"]
    assert {b["code"] for b in igst["blockers"]} == {"egm_pending"}
    assert (await event(client, ws, sb["id"], "leo")).status_code in (200, 201)
    r = await event(client, ws, sb["id"], "egm", ref="EGM-SYN-1")
    assert r.status_code in (200, 201), r.text
    updated = ok(
        await client.patch(
            f"{INCENTIVES}/{igst['id']}",
            json={"notes": "EGM filed"},
            headers=if_match(ws.headers(), igst["version"]),
        )
    )
    assert updated["declaration_data"]["egm_filed"] is True
    assert (updated["status"], updated["blockers"]) == ("eligible", [])


async def test_explicit_links_and_free_text_without_customs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    # No declaration in customs: the claim works from what was typed, as before.
    typed = await post(
        client,
        INCENTIVES,
        {"shipment_id": sid, "programme_code": "DRAWBACK", "declaration_ref": "7700001"},
        ws.headers(),
    )
    assert typed["customs_declaration_id"] is None
    assert "drawback_declaration_missing" in {b["code"] for b in typed["blockers"]}
    # The shipping bill is recorded later; linking it by id brings its number and facts.
    sb = await _sb(client, ws, sid)
    linked = ok(
        await client.patch(
            f"{INCENTIVES}/{typed['id']}",
            json={"customs_declaration_id": sb["id"]},
            headers=if_match(ws.headers(), typed["version"]),
        )
    )
    assert (linked["customs_declaration_id"], linked["declaration_ref"]) == (sb["id"], sb["number"])
    assert linked["declaration_data"]["drawback_claimed"] is True
    assert "drawback_declaration_missing" not in {b["code"] for b in linked["blockers"]}
    other = await _shipped(client, ws)
    theirs = await _sb(client, ws, other["shipment"]["id"])
    r = await client.patch(
        f"{INCENTIVES}/{typed['id']}",
        json={"customs_declaration_id": theirs["id"]},
        headers=if_match(ws.headers(), linked["version"]),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "declaration_other_shipment"
    unlinked = ok(
        await client.patch(
            f"{INCENTIVES}/{typed['id']}",
            json={"customs_declaration_id": None, "declaration_ref": "7700009"},
            headers=if_match(ws.headers(), linked["version"]),
        )
    )
    assert (unlinked["customs_declaration_id"], unlinked["declaration_ref"]) == (None, "7700009")
