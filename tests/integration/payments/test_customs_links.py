"""The money module reads customs declarations through `ShippingBillDirectory` (ADR 0104 §3):
realisations, IRM mappings and incentive claims link the shipping bill recorded in customs and
use its number, date, port and facts; without one they keep working from typed references."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import event, sb_body, sb_date
from tests.integration.payments.money_support import IRMS, allocate, get, irm, rows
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
        sb_date().isoformat(),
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
        sb_date().isoformat(),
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
    assert rodtep["declaration_date"] == sb_date().isoformat()
    assert rodtep["declaration_data"]["rodtep_claimed"] is True
    assert rodtep["status"] == "eligible"
    assert rodtep["blockers"] == []

    # IGST refund waits for the EGM; customs recording it clears the blocker in the same
    # transaction (ADR 0104 amendment 2), with no write to the claim.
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
    after_leo = await get(client, f"{INCENTIVES}/{igst['id']}", ws.headers())
    assert after_leo["version"] == igst["version"]  # nothing the claim reads changed
    r = await event(client, ws, sb["id"], "egm", ref="EGM-SYN-1")
    assert r.status_code in (200, 201), r.text
    updated = await get(client, f"{INCENTIVES}/{igst['id']}", ws.headers())
    assert updated["declaration_data"]["egm_filed"] is True
    assert (updated["status"], updated["blockers"]) == ("eligible", [])
    assert updated["version"] == igst["version"] + 1
    (entry,) = await rows(
        ws,
        "SELECT summary, changes FROM audit_log WHERE subject_id = :id"
        " AND summary LIKE '%updated from customs'",
        id=igst["id"],
    )
    assert entry[1]["status"] == {"from": "blocked", "to": "eligible"}
    assert entry[1]["blockers"] == {"from": ["egm_pending"], "to": []}
    assert entry[1]["declaration_data"]["to"]["egm_filed"] is True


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


async def _patch_sb(
    client: httpx.AsyncClient, ws: Workspace, sb: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any]:
    return ok(
        await client.patch(
            f"{DECLARATIONS}/{sb['id']}", json=body, headers=if_match(ws.headers(), sb["version"])
        )
    )


async def test_an_amended_shipping_bill_updates_claims_realisations_and_mappings(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    claim = await post(
        client,
        INCENTIVES,
        {"shipment_id": sid, "programme_code": "RODTEP", "customs_declaration_id": sb["id"]},
        ws.headers(),
    )
    p = await payment(client, ws, "12450.00")
    await allocate(client, ws, p["id"], made["invoice"]["id"], "12450.00")
    remittance = await irm(client, ws, "12450.00")
    mapped = ok(
        await client.post(
            f"{IRMS}/{remittance['id']}/allocations",
            json={"lines": [{"amount": "12450.00", "customs_declaration_id": sb["id"]}]},
            headers=if_match(ws.headers(), remittance["version"]),
        )
    )
    new_date = (sb_date() - timedelta(days=1)).isoformat()
    amended = await _patch_sb(
        client,
        ws,
        sb,
        {"number": "7654321", "declaration_date": new_date, "customs_office": "INMUN1"},
    )
    assert amended["number"] == "7654321"
    after = await get(client, f"{INCENTIVES}/{claim['id']}", ws.headers())
    assert (after["declaration_ref"], after["declaration_date"]) == ("7654321", new_date)
    assert after["customs_declaration_id"] == sb["id"]
    rec = (await get(client, f"{REALISATION}?invoice_id={made['invoice']['id']}", ws.headers()))[
        "items"
    ][0]
    assert (rec["declaration_ref"], rec["declaration_date"]) == ("7654321", new_date)
    line = (await get(client, f"{IRMS}/{remittance['id']}", ws.headers()))["allocations"][0]
    assert line["id"] == mapped["allocations"][0]["id"]
    assert (line["declaration_ref"], line["declaration_date"], line["port_code"]) == (
        "7654321",
        new_date,
        "INMUN1",
    )
    audit = await rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id AND summary LIKE '%from customs'",
        id=claim["id"],
    )
    assert audit[-1][0]["declaration_ref"]["to"] == "7654321"
    # Recording the same facts again changes nothing (idempotent).
    again = await get(client, f"{INCENTIVES}/{claim['id']}", ws.headers())
    r = await event(client, ws, sb["id"], "amendment", ref="AMD-1")
    assert r.status_code in (200, 201), r.text
    assert (await get(client, f"{INCENTIVES}/{claim['id']}", ws.headers()))["version"] == again[
        "version"
    ]


async def test_a_cancelled_shipping_bill_blocks_the_claim_and_keeps_the_link(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    sb = await _sb(client, ws, sid)
    claim = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": sid,
            "programme_code": "RODTEP",
            "declaration_data": {"invoice_value": "12450.00", "invoice_currency": "USD"},
        },
        ws.headers(),
    )
    assert claim["status"] == "eligible"
    r = await client.post(
        f"{DECLARATIONS}/{sb['id']}/transitions",
        json={"to": "cancelled", "reason": "Filed against the wrong port"},
        headers=if_match(ws.headers(), sb["version"]),
    )
    assert r.status_code == 200, r.text
    after = await get(client, f"{INCENTIVES}/{claim['id']}", ws.headers())
    assert after["customs_declaration_id"] == sb["id"]  # flagged, not silently unlinked
    assert after["status"] == "blocked"
    assert "declaration_cancelled" in {b["code"] for b in after["blockers"]}
    # A replacement filed later is not linked behind the person's back.
    replacement = await _sb(client, ws, sid)
    still = await get(client, f"{INCENTIVES}/{claim['id']}", ws.headers())
    assert still["customs_declaration_id"] == sb["id"]
    relinked = ok(
        await client.patch(
            f"{INCENTIVES}/{claim['id']}",
            json={"customs_declaration_id": replacement["id"]},
            headers=if_match(ws.headers(), still["version"]),
        )
    )
    assert relinked["declaration_ref"] == replacement["number"]
    assert relinked["status"] == "eligible"


async def test_a_shipping_bill_filed_after_the_claim_is_linked_by_its_number(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipped(client, ws)
    sid = made["shipment"]["id"]
    number = f"{uuid.uuid4().int % 10_000_000:07d}"
    claim = await post(
        client,
        INCENTIVES,
        {"shipment_id": sid, "programme_code": "DRAWBACK", "declaration_ref": number},
        ws.headers(),
    )
    assert claim["customs_declaration_id"] is None
    assert "drawback_declaration_missing" in {b["code"] for b in claim["blockers"]}
    sb = await _sb(client, ws, sid, number=number)
    after = await get(client, f"{INCENTIVES}/{claim['id']}", ws.headers())
    assert after["customs_declaration_id"] == sb["id"]
    assert after["declaration_data"]["drawback_claimed"] is True
    assert "drawback_declaration_missing" not in {b["code"] for b in after["blockers"]}
