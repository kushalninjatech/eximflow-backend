"""C5 + C6 acceptance, AI off, over HTTP (SCOPE_OF_WORK §8; ADRs 0102-0105). Synthetic data.

C5: invoice drafted -> finalised -> part receipt with bank charges -> matched -> ageing right in
USD and INR -> credit note -> a match undone and redone.
C6: IRMs mapped to the invoice and the shipping bill -> the DGFT e-BRC data imported and matched
-> RoDTEP and IGST refund credits recorded -> the shipment closes. A close attempted before the
e-BRC and the credits is refused, naming them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import (
    AGEING,
    IRMS,
    allocate,
    ebrc_json,
    ebrc_record,
    finalize,
    get,
    import_ebrcs,
    irm,
    note,
    scalar,
    undo,
)
from tests.integration.payments.support import (
    API,
    FX,
    INCENTIVES,
    INVOICES,
    NOW,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    party,
    payment,
    post,
    sales_order,
    shipment,
)

SHIP = f"{API}/shipments"
SB = "7800421"
SB_DATE = "2026-10-14"


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def bucket(block: dict[str, Any], code: str) -> str | None:
    found: str | None = next(b for b in block["buckets"] if b["bucket"] == code)["amount"]
    return found


async def _transition(
    client: httpx.AsyncClient, ws: Workspace, sid: str, track: str, to: str
) -> httpx.Response:
    return await client.post(
        f"{SHIP}/{sid}/transitions", json={"track": track, "to": to}, headers=ws.headers()
    )


async def _milestone(
    client: httpx.AsyncClient, ws: Workspace, sid: str, code: str, hours: int
) -> None:
    at = (NOW - timedelta(hours=hours)).isoformat()
    await post(
        client, f"{SHIP}/{sid}/milestones", {"code": code, "actual_at": at}, ws.headers(), 200
    )


async def _waive(client: httpx.AsyncClient, ws: Workspace, sid: str, *, every: bool) -> None:
    reqs = await get(client, f"{SHIP}/{sid}/requirements", ws.headers())
    codes = (
        [
            d["document_type_code"]
            for d in reqs["documents"]
            if d["level"] == "mandatory" and d["status"] not in ("approved", "waived")
        ]
        if every
        else reqs["outstanding_for_customs"]
    )
    for code in codes:
        await post(
            client,
            f"{SHIP}/{sid}/requirements/{code}/waive",
            {"reason": "Synthetic acceptance: handled outside EximFlow"},
            ws.headers(),
            200,
        )


async def _ship_it(client: httpx.AsyncClient, ws: Workspace, sid: str) -> None:
    """Paperwork waived, declaration filed, cleared, sailed, arrived, delivered, documents to
    the bank: operations and documents complete, regulatory waits for post-shipment work."""
    await _waive(client, ws, sid, every=False)
    assert (await _transition(client, ws, sid, "regulatory", "filed")).status_code == 200
    await _milestone(client, ws, sid, "CUSTOMS_CLEARED", 24 * 40)
    await _milestone(client, ws, sid, "SAILED", 24 * 38)
    await _milestone(client, ws, sid, "ARRIVED", 24 * 10)
    await _milestone(client, ws, sid, "DELIVERED", 24 * 8)
    await _waive(client, ws, sid, every=True)
    await _milestone(client, ws, sid, "DOCS_TO_BANK", 24 * 7)


async def test_money_and_india_post_shipment_acceptance(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    h = ws.headers()
    # AI off for the whole workspace: every step below is the manual path.
    r = await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=h)
    assert r.status_code == 200, r.text

    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)  # USD 12,450.00
    ship = await shipment(client, ws, cust, so["id"])
    sid = ship["id"]
    await _ship_it(client, ws, sid)
    tracks = (await get(client, f"{SHIP}/{sid}", h))["tracks"]
    assert (tracks["ops"]["state"], tracks["documents"]["state"]) == ("delivered", "released")
    assert tracks["regulatory"]["state"] == "post_shipment"  # India realises proceeds

    # ------------------------------------------------------------ C5: invoice drafted, finalised
    draft = await invoice(
        client,
        ws,
        so["id"],
        shipment_id=sid,
        draft=True,
        issue_date="2026-10-15",
        payment_terms_days=30,
    )
    assert (draft["status"], draft["ref"]) == ("draft", None)
    assert (await get(client, f"{SHIP}/{sid}", h))["tracks"]["money"]["state"] == "not_invoiced"
    inv = await finalize(client, ws, draft)
    assert inv["ref"].startswith("INV/26-27/")
    assert (inv["due_date"], inv["total_amount"]) == ("2026-11-14", "12450.0000")
    assert (await get(client, f"{SHIP}/{sid}", h))["tracks"]["money"]["state"] == "invoiced"

    # ------------------------------------------------------------ part receipt with charges
    first = await payment(
        client, ws, "8000.00", bank_reference="SYN-UTR-421-A", bank_charges="25.00"
    )
    matched = await allocate(client, ws, first["id"], inv["id"], "8000.00", charges="25.00")
    assert matched["invoices"][0]["status"] == "partially_paid"
    assert matched["invoices"][0]["outstanding_amount"] == "4425.0000"
    (first_record,) = matched["realisation_ids"]

    # ------------------------------------------------------------ ageing in USD and INR
    await post(
        client,
        FX,
        {
            "base": "USD",
            "quote": "INR",
            "rate_date": "2026-11-30",
            "rate": "84.00",
            "source": "bank",
        },
        h,
    )
    report = await get(client, f"{AGEING}?group_by=buyer", h)
    (usd,) = report["totals"]
    assert (usd["currency"], usd["total"], bucket(usd, "1_30")) == (
        "USD",
        "4425.0000",
        "4425.0000",
    )  # due 14 Nov, 17 days late
    assert report["base_currency"] == "INR"
    assert (bucket(report["base"], "1_30"), report["base"]["total"]) == (
        "371700.0000",
        "371700.0000",
    )
    assert report["rates"][0]["rate"] == "84.00000000"
    assert [g["key"] for g in report["groups"]] == [cust]

    # ------------------------------------------------------------ credit note
    credit = await note(client, ws, inv["id"], "credit", "25.00", reason="Quality claim, 2 drums")
    assert credit["ref"].startswith("CN/26-27/")
    after = await get(client, f"{INVOICES}/{inv['id']}", h)
    assert (after["credited_amount"], after["outstanding_amount"]) == ("25.0000", "4400.0000")
    report = await get(client, AGEING, h)
    assert report["base"]["total"] == "369600.0000"

    # ------------------------------------------------------------ the rest arrives; undo, redo
    second = await payment(client, ws, "4400.00", bank_reference="SYN-UTR-421-B")
    wrong = await allocate(client, ws, second["id"], inv["id"], "4400.00")
    assert wrong["invoices"][0]["status"] == "paid"
    (wrong_record,) = wrong["realisation_ids"]
    undone = await undo(
        client, ws, wrong["payment"], wrong["payment"]["allocations"][0]["id"], reason="Checking"
    )
    assert undone["status"] == "unallocated"
    reopened = await get(client, f"{INVOICES}/{inv['id']}", h)
    assert (reopened["status"], reopened["outstanding_amount"]) == ("partially_paid", "4400.0000")
    assert (
        await scalar(ws, "SELECT status FROM realisation_records WHERE id = :id", id=wrong_record)
        == "cancelled"
    )
    redone = await allocate(client, ws, second["id"], inv["id"], "4400.00")
    assert redone["invoices"][0]["status"] == "paid"
    (second_record,) = redone["realisation_ids"]
    assert (await get(client, f"{SHIP}/{sid}", h))["tracks"]["money"]["state"] == "paid"

    # ------------------------------------------------------------ C6: IRMs mapped
    for p, amount in ((first, "8000.00"), (second, "4400.00")):
        made = await irm(client, ws, amount, payment_id=p["id"], customer_id=cust)
        mapped = ok(
            await client.post(
                f"{IRMS}/{made['id']}/allocations",
                json={
                    "lines": [
                        {
                            "amount": amount,
                            "invoice_id": inv["id"],
                            "declaration_ref": SB,
                            "declaration_date": SB_DATE,
                            "port_code": "INNSA1",
                        }
                    ]
                },
                headers=if_match(h, made["version"]),
            )
        )
        assert mapped["status"] == "allocated"
    register = await get(client, f"{REALISATION}?shipment_id={sid}", h)
    assert {r["id"] for r in register["items"]} == {first_record, second_record}
    assert {r["declaration_ref"] for r in register["items"]} == {SB}
    # Deadline from the RBI period in force on the invoice date (15 October 2026: the 2026
    # Regulations, 9 months for an invoice in USD).
    assert {r["deadline"] for r in register["items"]} == {"2027-07-15"}

    # ------------------------------------------------------------ incentive claims recorded
    broker = await party(client, ws, "Synthetic CHA", ["customs_broker"], country="IN")
    facts = {"invoice_value": "12450.00", "invoice_currency": "USD"}
    rodtep = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": sid,
            "programme_code": "RODTEP",
            "declaration_ref": SB,
            "declaration_date": SB_DATE,
            "declaration_data": {**facts, "rodtep_claimed": True},
            "currency": "INR",
            "expected_amount": "8715.00",
            "broker_party_id": broker,
        },
        h,
    )
    igst = await post(
        client,
        INCENTIVES,
        {
            "shipment_id": sid,
            "programme_code": "IGST_REFUND",
            "declaration_ref": SB,
            "declaration_date": SB_DATE,
            "declaration_data": {**facts, "egm_filed": True},
            "currency": "INR",
            "expected_amount": "188244.00",
        },
        h,
    )
    assert (rodtep["status"], igst["status"]) == ("eligible", "eligible")

    # ------------------------------------------------------------ an early close is refused
    r = await _transition(client, ws, sid, "shipment", "closed")
    assert r.status_code == 409
    details = r.json()["details"]
    assert details["code"] == "guard_failed"
    assert details["missing"] == [
        "track:money:complete",
        "track:regulatory:complete",
        "realisation_certificate",
        "incentive_claims",
    ]
    assert "realisation certificate" in r.json()["detail"]
    assert "incentive claims" in r.json()["detail"]

    # ------------------------------------------------------------ e-BRC imported and matched
    result = await import_ebrcs(
        client,
        ws,
        ebrc_json(
            ebrc_record("SYNB0001234A00000421", "12400.00", sb=SB, bill=inv["ref"]),
            ebrc_record("SYNB0001234A00000499", "10.00", sb="7899999"),
        ),
    )
    assert (result["matched"], result["unmatched"]) == (1, 1)
    certificate = next(c for c in result["created"] if c["match_status"] == "matched")
    assert sorted(certificate["realisation_ids"]) == sorted([first_record, second_record])
    register = await get(client, f"{REALISATION}?shipment_id={sid}", h)
    assert {(r["status"], r["current_stage"]) for r in register["items"]} == {
        ("complete", "ebrc_issued")
    }
    tracks = (await get(client, f"{SHIP}/{sid}", h))["tracks"]
    assert tracks["money"]["state"] == "realised"
    assert tracks["regulatory"]["state"] == "post_shipment"  # the claims are still open
    r = await _transition(client, ws, sid, "shipment", "closed")
    assert r.json()["details"]["missing"] == ["track:regulatory:complete", "incentive_claims"]

    # ------------------------------------------------------------ RoDTEP and IGST credits
    for claim, scroll, amount in (
        (rodtep, "SYN-SCRIP-421", "8715.00"),
        (igst, "SYN-SCROLL-421", "188244.00"),
    ):
        claimed = ok(
            await client.patch(
                f"{INCENTIVES}/{claim['id']}",
                json={"status": "claimed", "claimed_amount": amount},
                headers=if_match(h, claim["version"]),
            )
        )
        no_amount = await client.patch(
            f"{INCENTIVES}/{claim['id']}",
            json={"status": "received"},
            headers=if_match(h, claimed["version"]),
        )
        assert no_amount.status_code == 422
        assert no_amount.json()["details"]["code"] == "credit_amount_required"
        received = ok(
            await client.patch(
                f"{INCENTIVES}/{claim['id']}",
                json={"status": "received", "received_amount": amount, "scrip_ref": scroll},
                headers=if_match(h, claimed["version"]),
            )
        )
        assert received["status"] == "received"

    # ------------------------------------------------------------ the shipment closes
    shipment_now = await get(client, f"{SHIP}/{sid}", h)
    assert shipment_now["tracks"]["regulatory"]["state"] == "complete"
    assert shipment_now["phase"] == "ready_to_close"
    r = await _transition(client, ws, sid, "shipment", "closed")
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["phase"]) == ("closed", "closed")

    # ------------------------------------------------------------ AI off, nothing leaked
    assert await scalar(ws, "SELECT count(*) FROM ai_runs") == 0
    assert (
        await scalar(ws, "SELECT count(*) FROM approvals WHERE action_type = 'government_filing'")
        == 0
    )
    other = other_ws.headers()
    assert (await get(client, IRMS, other))["items"] == []
    assert (await client.get(f"{INVOICES}/{inv['id']}", headers=other)).status_code == 404
    assert (await get(client, f"{API}/ebrcs", h))["items"]
