"""Export proceeds countdown per shipping bill (#865, RLS-01): the chain, IRM proof, due dates and
bands, prefilled extension / write-off drafts that `POST /realisation-requests` accepts as is,
filters, totals, paging, the detail, isolation, permissions and the query count. Read-only.
All data is synthetic. Today is 2026-12-01 (frozen)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.constants import Role
from app.core.pagination import encode_cursor
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import sb_body
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.payments.money_support import IRMS, allocate, get, irm, note, rows
from tests.integration.payments.support import (
    API,
    NOW,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    sales_order,
    shipment,
)
from tests.integration.test_query_counts import counting

URL = f"{API}/export-proceeds"
REQUESTS = f"{API}/realisation-requests"
DECLARATIONS = f"{API}/customs-declarations"
AD_CODE = "63900050000091"
IN_STEPS = [
    ("shipping_bill", "Shipping bill"),
    ("invoice", "Invoice"),
    ("payment_received", "Payment received"),
    ("bank_advice", "IRM / FIRA / bank advice received"),
    ("ebrc_filed", "e-BRC filed"),
    ("ebrc_issued", "e-BRC issued"),
]


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- builders


async def _shipment(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    currency: str = "USD",
    entity_id: str | None = None,
    cust: str | None = None,
) -> dict[str, Any]:
    cust = cust or await customer(client, ws)
    so_kw: dict[str, Any] = {"entity_id": entity_id} if entity_id else {}
    so = await sales_order(client, ws, cust, currency=currency, **so_kw)
    ship = await shipment(client, ws, cust, so["id"], origin_country="IN")
    return {"customer": cust, "so": so, "shipment": ship}


async def _sb(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    *,
    ad_code: str | None = AD_CODE,
    code: int = 201,
    **overrides: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "sb_type": "drawback",
        "igst_status": "lut",
        "lut_arn": "AD2704260012345",
    }
    if ad_code:
        data["ad_code"] = ad_code
    body = sb_body(shipment_id, data=data, **overrides)
    return ok(await client.post(DECLARATIONS, json=body, headers=ws.headers()), code)


async def _invoice(
    client: httpx.AsyncClient,
    ws: Workspace,
    made: dict[str, Any],
    *,
    amount: str = "1000.00",
    issued: str | None = None,
) -> dict[str, Any]:
    inv = await invoice(
        client, ws, made["so"]["id"], shipment_id=made["shipment"]["id"], amount=amount
    )
    if issued:
        # Synthetic back-dating: the countdown reads the issue date (the realisation rule's start).
        await rows(
            ws,
            "UPDATE invoices SET issue_date = :d WHERE id = :id RETURNING id",
            d=date.fromisoformat(issued),
            id=inv["id"],
        )
    return inv


async def _paid(
    client: httpx.AsyncClient,
    ws: Workspace,
    inv: dict[str, Any],
    amount: str,
    currency: str = "USD",
) -> list[str]:
    p = await payment(
        client, ws, amount, currency=currency, bank_reference=f"FT-{uuid.uuid4().hex[:8]}"
    )
    return list((await allocate(client, ws, p["id"], inv["id"], amount))["realisation_ids"])


async def _bill(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    amount: str | None = "1000.00",
    paid: str | None = None,
    issued: str | None = None,
    ad_code: str | None = AD_CODE,
    entity_id: str | None = None,
    cust: str | None = None,
) -> dict[str, Any]:
    """A filed shipping bill on a shipment; an invoice of `amount` (none when None), `paid` of it
    received."""
    made = await _shipment(client, ws, entity_id=entity_id, cust=cust)
    made["sb"] = await _sb(client, ws, made["shipment"]["id"], ad_code=ad_code)
    made["invoice"] = None
    made["records"] = []
    if amount is not None:
        made["invoice"] = await _invoice(client, ws, made, amount=amount, issued=issued)
        if paid:
            made["records"] = await _paid(client, ws, made["invoice"], paid)
    return made


async def _list(
    client: httpx.AsyncClient, ws: Workspace, query: str = "", headers: dict[str, str] | None = None
) -> dict[str, Any]:
    return await get(client, f"{URL}{query}", headers or ws.headers())


def _row(page: dict[str, Any], made: dict[str, Any]) -> dict[str, Any]:
    (row,) = [r for r in page["items"] if r["declaration_id"] == made["sb"]["id"]]
    found: dict[str, Any] = row
    return found


def _ids(page: dict[str, Any]) -> list[str]:
    return [r["declaration_id"] for r in page["items"]]


def _steps(row: dict[str, Any]) -> dict[str, str]:
    return {s["step"]: s["status"] for s in row["steps"]}


async def _map_irm(
    client: httpx.AsyncClient, ws: Workspace, amount: str, line: dict[str, Any]
) -> dict[str, Any]:
    remittance = await irm(client, ws, amount)
    return ok(
        await client.post(
            f"{IRMS}/{remittance['id']}/allocations",
            json={"lines": [{"amount": amount, **line}]},
            headers=if_match(ws.headers(), remittance["version"]),
        )
    )


async def _deadline(ws: Workspace, record_id: str, day: str) -> None:
    await rows(
        ws,
        "UPDATE realisation_records SET deadline = :d WHERE id = :id RETURNING id",
        d=date.fromisoformat(day),
        id=record_id,
    )


# ---------------------------------------------------------------- AC1: list and chain


async def test_lists_open_shipping_bills_with_their_chain(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    unpaid = await _bill(client, ws, amount="1000.00", paid="400.00")
    bare = await _bill(client, ws, amount=None)
    page = await _list(client, ws)
    assert page["tracked"] is True
    assert page["truncated"] is False
    assert page["as_of"] == "2026-12-01"
    assert list(page["step_labels"].items()) == IN_STEPS
    row = _row(page, unpaid)
    assert [(s["step"], s["label"]) for s in row["steps"]] == IN_STEPS
    assert _steps(row) == {
        "shipping_bill": "done",
        "invoice": "done",
        "payment_received": "partial",
        "bank_advice": "missing",
        "ebrc_filed": "missing",
        "ebrc_issued": "missing",
    }
    assert row["missing_step"] == "payment_received"
    assert row["amounts"] == [
        {
            "currency": "USD",
            "invoiced": "1000.0000",
            "received": "400.0000",
            "outstanding": "600.0000",
            "awaiting_proof": "400.0000",
        }
    ]
    assert row["customer_id"] == unpaid["customer"]
    assert row["customer_name"].startswith("Rhein Chemie Synthetic GmbH")
    assert (row["shipping_bill_number"], row["port_code"], row["bank_code"]) == (
        unpaid["sb"]["number"],
        "INNSA1",
        AD_CODE,
    )
    assert (row["shipment_id"], row["open"], row["shared_shipment"]) == (
        unpaid["shipment"]["id"],
        True,
        False,
    )
    assert row["next_action"] == "collect_payment"
    # A bill with no invoice yet: open, invoice missing, no due date.
    empty = _row(page, bare)
    assert _steps(empty)["invoice"] == "missing"
    assert _steps(empty)["payment_received"] == "not_yet"
    assert (empty["missing_step"], empty["next_action"], empty["band"]) == (
        "invoice",
        "add_invoice",
        "no_due_date",
    )
    assert (empty["due_date"], empty["days_left"], empty["amounts"]) == (None, None, [])
    assert (empty["customer_id"], empty["customer_name"]) == (None, None)


async def test_drafts_cancelled_and_closed_bills_are_not_listed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    live = await _bill(client, ws)
    # Draft: no number yet.
    made = await _shipment(client, ws)
    draft = await _sb(client, ws, made["shipment"]["id"], number=None, declaration_date=None)
    assert draft["status"] == "draft"
    # Cancelled.
    cancelled = await _bill(client, ws)
    ok(
        await client.post(
            f"{DECLARATIONS}/{cancelled['sb']['id']}/transitions",
            json={"to": "cancelled", "reason": "Filed against the wrong invoice (synthetic)"},
            headers=if_match(ws.headers(), cancelled["sb"]["version"]),
        )
    )
    # Import (synthetic flip of the direction).
    imported = await _bill(client, ws)
    await rows(
        ws,
        "UPDATE customs_declarations SET trade_direction = 'import' WHERE id = :id RETURNING id",
        id=imported["sb"]["id"],
    )
    # Closed: its only invoice is fully credited (nothing outstanding, no realisation records).
    closed = await _bill(client, ws, amount="500.00")
    await note(client, ws, closed["invoice"]["id"], "credit", "500.00")
    listed = _ids(await _list(client, ws))
    assert live["sb"]["id"] in listed
    for gone in (draft["id"], cancelled["sb"]["id"], imported["sb"]["id"], closed["sb"]["id"]):
        assert gone not in listed


# ---------------------------------------------------------------- AC2: IRM mapping


async def test_a_mapped_irm_proves_the_payment(client: httpx.AsyncClient, ws: Workspace) -> None:
    by_invoice = await _bill(client, ws, amount="1000.00", paid="1000.00")
    by_bill = await _bill(client, ws, amount="1000.00", paid="1000.00")
    reversed_ = await _bill(client, ws, amount="1000.00", paid="1000.00")
    await _map_irm(client, ws, "1000.00", {"invoice_id": by_invoice["invoice"]["id"]})
    await _map_irm(client, ws, "1000.00", {"declaration_ref": by_bill["sb"]["number"]})
    undone = await _map_irm(client, ws, "1000.00", {"invoice_id": reversed_["invoice"]["id"]})
    await rows(
        ws,
        "UPDATE inward_remittance_allocations SET reversed_at = now(), "
        "reversal_reason = 'synthetic undo' WHERE remittance_id = :id RETURNING id",
        id=undone["id"],
    )
    page = await _list(client, ws)
    for made in (by_invoice, by_bill):
        row = _row(page, made)
        steps = _steps(row)
        assert (steps["payment_received"], steps["bank_advice"], steps["ebrc_filed"]) == (
            "done",
            "done",
            "missing",
        )
        assert (row["missing_step"], row["next_action"], row["next_stage"]) == (
            "ebrc_filed",
            "complete_stage",
            "ebrc_filed",
        )
    # A reversed mapping proves nothing.
    row = _row(page, reversed_)
    assert _steps(row)["bank_advice"] == "missing"
    assert row["next_action"] == "get_bank_advice"
    # The detail lists the live mapping only.
    detail = await get(client, f"{URL}/{by_invoice['sb']['id']}", ws.headers())
    (alloc,) = detail["remittance_allocations"]
    assert (alloc["invoice_id"], alloc["amount"], alloc["currency"]) == (
        by_invoice["invoice"]["id"],
        "1000.0000",
        "USD",
    )
    assert (await get(client, f"{URL}/{reversed_['sb']['id']}", ws.headers()))[
        "remittance_allocations"
    ] == []


async def test_received_without_irm_asks_for_bank_advice(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _bill(client, ws, amount="1200.00", paid="1200.00")
    row = _row(await _list(client, ws), made)
    steps = _steps(row)
    assert (steps["payment_received"], steps["bank_advice"], steps["ebrc_filed"]) == (
        "done",
        "missing",
        "missing",
    )
    assert (row["missing_step"], row["next_action"], row["next_stage"]) == (
        "bank_advice",
        "get_bank_advice",
        None,
    )
    (amount,) = row["amounts"]
    assert (amount["outstanding"], amount["received"], amount["awaiting_proof"]) == (
        "0.0000",
        "1200.0000",
        "1200.0000",
    )
    # Money fully received: only the proof is pending, so no due date and never overdue.
    assert (row["due_date"], row["due_date_basis"], row["days_left"], row["band"]) == (
        None,
        None,
        None,
        "ok",
    )
    assert row["request_drafts"] == []


# ---------------------------------------------------------------- AC3: due date and band


async def test_approved_extension_moves_the_row_due_date(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _bill(client, ws, amount="1000.00", paid="300.00")
    before = _row(await _list(client, ws), made)
    assert (before["due_date"], before["due_date_basis"]) == ("2027-09-01", "realisation_record")
    req = ok(
        await client.post(
            REQUESTS,
            json={
                "kind": "extension",
                "invoice_ids": [made["invoice"]["id"]],
                "realisation_ids": made["records"],
                "requested_date": "2027-12-31",
                "reason": "Buyer's bank delayed (synthetic)",
            },
            headers=ws.headers(),
        ),
        201,
    )
    for body, version in (
        ({"status": "sent"}, req["version"]),
        ({"status": "approved", "bank_reference": "ADB/EXT/0042"}, req["version"] + 1),
    ):
        ok(
            await client.patch(
                f"{REQUESTS}/{req['id']}", json=body, headers=if_match(ws.headers(), version)
            )
        )
    after = _row(await _list(client, ws), made)
    assert (after["due_date"], after["due_date_basis"], after["days_left"], after["band"]) == (
        "2027-12-31",
        "extension",
        395,
        "ok",
    )
    # An approved request isn't open; the detail still lists it.
    assert after["open_requests"] == []
    detail = await get(client, f"{URL}/{made['sb']['id']}", ws.headers())
    assert [(r["kind"], r["status"], r["extended_deadline"]) for r in detail["requests"]] == [
        ("extension", "approved", "2027-12-31")
    ]
    assert detail["invoices"][0]["due_date_basis"] == "extension"


async def test_overdue_and_due_soon_bands_from_the_invoice_date_and_records(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # Issued 2025-06-10 under the 9-month rule: due 2026-03-10, 266 days ago.
    overdue = await _bill(client, ws, amount="800.00", issued="2025-06-10")
    soon = await _bill(client, ws, amount="1000.00", paid="100.00")
    await _deadline(ws, soon["records"][0], "2026-12-31")
    edge = await _bill(client, ws, amount="1000.00", paid="100.00")
    await _deadline(ws, edge["records"][0], "2026-12-01")
    page = await _list(client, ws)
    row = _row(page, overdue)
    assert (row["due_date"], row["due_date_basis"], row["days_left"], row["band"]) == (
        "2026-03-10",
        "invoice_date",
        -266,
        "overdue",
    )
    # India carries no caution-list number: overdue, never caution.
    assert page["caution_rule"]["after_days_overdue"] is None
    assert page["caution_rule"]["verified"] is False
    assert row["next_action"] == "request_extension"
    assert (_row(page, soon)["days_left"], _row(page, soon)["band"]) == (30, "due_soon")
    assert (_row(page, edge)["days_left"], _row(page, edge)["band"]) == (0, "due_soon")


# ---------------------------------------------------------------- AC4: drafts


async def test_overdue_row_offers_drafts_that_post_as_is(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _bill(client, ws, amount="1000.00", paid="250.00", issued="2025-06-10")
    row = _row(await _list(client, ws), made)
    assert row["band"] == "overdue"
    drafts = {d["kind"]: d for d in row["request_drafts"]}
    assert set(drafts) == {"extension", "write_off"}
    ext = drafts["extension"]["body"]
    assert drafts["extension"]["currency"] == "USD"
    assert ext["invoice_ids"] == [made["invoice"]["id"]]
    assert ext["realisation_ids"] == made["records"]
    assert ext["amount"] is None
    assert made["sb"]["number"] in ext["reason"]
    wo = drafts["write_off"]["body"]
    assert (wo["amount"], wo["requested_date"], wo["realisation_ids"]) == ("750.0000", None, [])
    for kind in ("extension", "write_off"):
        created = ok(
            await client.post(REQUESTS, json=drafts[kind]["body"], headers=ws.headers()), 201
        )
        assert (created["kind"], created["status"]) == (kind, "draft")
    after = _row(await _list(client, ws), made)
    assert after["request_drafts"] == []
    assert sorted(r["kind"] for r in after["open_requests"]) == ["extension", "write_off"]


async def test_a_live_extension_hides_the_extension_draft(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _bill(client, ws, amount="1000.00", issued="2025-06-10")
    row = _row(await _list(client, ws), made)
    ext = next(d for d in row["request_drafts"] if d["kind"] == "extension")
    req = ok(await client.post(REQUESTS, json=ext["body"], headers=ws.headers()), 201)
    row = _row(await _list(client, ws), made)
    assert [d["kind"] for d in row["request_drafts"]] == ["write_off"]
    assert [(r["id"], r["kind"], r["status"]) for r in row["open_requests"]] == [
        (req["id"], "extension", "draft")
    ]
    # A live extension: the next action is to collect, not to ask again.
    assert row["next_action"] == "collect_payment"
    # Withdrawn: the draft comes back.
    ok(
        await client.patch(
            f"{REQUESTS}/{req['id']}",
            json={"status": "withdrawn"},
            headers=if_match(ws.headers(), req["version"]),
        )
    )
    row = _row(await _list(client, ws), made)
    assert sorted(d["kind"] for d in row["request_drafts"]) == ["extension", "write_off"]
    assert row["open_requests"] == []


# ---------------------------------------------------------------- AC5: filters, totals, paging


async def test_filters_sort_and_totals(client: httpx.AsyncClient, ws: Workspace) -> None:
    buyer = await customer(client, ws)
    overdue = await _bill(client, ws, amount="800.00", issued="2025-06-10", cust=buyer)
    soon = await _bill(client, ws, amount="1000.00", paid="100.00", ad_code="63900050000092")
    await _deadline(ws, soon["records"][0], "2026-12-20")
    fine = await _bill(client, ws, amount="500.00")
    bare = await _bill(client, ws, amount=None)
    everything = await _list(client, ws)
    assert _ids(everything) == [
        overdue["sb"]["id"],
        soon["sb"]["id"],
        fine["sb"]["id"],
        bare["sb"]["id"],
    ]
    totals = {t["band"]: t for t in everything["totals"]}
    assert set(totals) == {"ok", "due_soon", "overdue", "no_due_date"}
    assert totals["overdue"]["outstanding"] == [{"currency": "USD", "amount": "800.0000"}]
    assert totals["due_soon"]["outstanding"] == [{"currency": "USD", "amount": "900.0000"}]
    assert totals["ok"] == {
        "band": "ok",
        "count": 1,
        "outstanding": [{"currency": "USD", "amount": "500.0000"}],
    }
    assert totals["no_due_date"] == {"band": "no_due_date", "count": 1, "outstanding": []}
    # Band filter (repeatable); totals still count every band.
    two = await _list(client, ws, "?band=overdue&band=due_soon")
    assert _ids(two) == [overdue["sb"]["id"], soon["sb"]["id"]]
    assert two["totals"] == everything["totals"]
    assert _ids(await _list(client, ws, f"?customer_id={buyer}")) == [overdue["sb"]["id"]]
    assert _ids(await _list(client, ws, "?bank_code=63900050000092")) == [soon["sb"]["id"]]
    by_ship = await _list(client, ws, f"?shipment_id={fine['shipment']['id']}")
    assert _ids(by_ship) == [fine["sb"]["id"]]
    assert {t["band"] for t in by_ship["totals"]} == {"ok"}
    bad = await client.get(f"{URL}?band=late", headers=ws.headers())
    assert bad.status_code == 422
    long_code = await client.get(f"{URL}?bank_code={'9' * 33}", headers=ws.headers())
    assert long_code.status_code == 422


async def test_shared_shipment_counted_once_in_totals(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipment(client, ws)
    first = await _sb(client, ws, made["shipment"]["id"])
    second = await _sb(client, ws, made["shipment"]["id"])
    await _invoice(client, ws, made, amount="1000.00")
    page = await _list(client, ws)
    rows_ = [r for r in page["items"] if r["shipment_id"] == made["shipment"]["id"]]
    assert sorted(r["declaration_id"] for r in rows_) == sorted([first["id"], second["id"]])
    for r in rows_:
        assert r["shared_shipment"] is True
        assert r["amounts"][0]["outstanding"] == "1000.0000"
    (ok_total,) = [t for t in page["totals"] if t["band"] == "ok"]
    assert ok_total["count"] == 2
    assert ok_total["outstanding"] == [{"currency": "USD", "amount": "1000.0000"}]


async def test_shared_shipment_counted_once_when_a_filter_hides_its_first_bill(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await _shipment(client, ws)
    first = await _sb(client, ws, made["shipment"]["id"], ad_code="63900050000093")
    second = await _sb(client, ws, made["shipment"]["id"], ad_code="63900050000094")
    await _invoice(client, ws, made, amount="1000.00")
    for code, kept in (("63900050000094", second), ("63900050000093", first)):
        page = await _list(client, ws, f"?bank_code={code}")
        assert _ids(page) == [kept["id"]]
        assert page["items"][0]["shared_shipment"] is True
        assert page["totals"] == [
            {
                "band": "ok",
                "count": 1,
                "outstanding": [{"currency": "USD", "amount": "1000.0000"}],
            }
        ]


async def test_fully_received_but_unproved_is_not_overdue(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # Issued 2025-06-10 (due 2026-03-10), paid in full, no bank advice or e-BRC yet.
    paid = await _bill(client, ws, amount="900.00", paid="900.00", issued="2025-06-10")
    # A second bill of the same buyer still owes money and is overdue.
    owed = await _bill(client, ws, amount="500.00", issued="2025-06-10")
    page = await _list(client, ws)
    row = _row(page, paid)
    assert (row["band"], row["due_date"], row["days_left"]) == ("ok", None, None)
    assert _steps(row)["payment_received"] == "done"
    assert _steps(row)["bank_advice"] == "missing"
    assert (row["next_action"], row["request_drafts"]) == ("get_bank_advice", [])
    assert row["amounts"][0]["outstanding"] == "0.0000"
    assert row["amounts"][0]["awaiting_proof"] == "900.0000"
    assert _row(page, owed)["band"] == "overdue"
    totals = {t["band"]: t for t in page["totals"]}
    assert totals["ok"]["outstanding"] == [{"currency": "USD", "amount": "0.0000"}]
    assert totals["overdue"]["outstanding"] == [{"currency": "USD", "amount": "500.0000"}]
    # The detail still shows the invoice's own (past) due date.
    detail = await get(client, f"{URL}/{paid['sb']['id']}", ws.headers())
    assert detail["invoices"][0]["due_date"] == "2026-03-10"


async def test_paging_and_bad_cursor(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = [await _bill(client, ws) for _ in range(3)]
    first = await _list(client, ws, "?limit=2")
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    second = await _list(client, ws, f"?limit=2&cursor={first['next_cursor']}")
    assert second["next_cursor"] is None
    assert sorted(_ids(first) + _ids(second)) == sorted(m["sb"]["id"] for m in made)
    for cursor in ("not-a-cursor", encode_cursor(("x",)), encode_cursor((-1,))):
        r = await client.get(f"{URL}?cursor={cursor}", headers=ws.headers())
        assert r.status_code == 400, cursor
    assert (await client.get(f"{URL}?limit=0", headers=ws.headers())).status_code == 422
    assert (await client.get(f"{URL}?limit=201", headers=ws.headers())).status_code == 422


# ---------------------------------------------------------------- AC6: detail


async def test_detail_links_every_step_record(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _bill(client, ws, amount="1000.00", paid="600.00")
    await _map_irm(client, ws, "600.00", {"invoice_id": made["invoice"]["id"]})
    detail = await get(client, f"{URL}/{made['sb']['id']}", ws.headers())
    assert detail["declaration_id"] == made["sb"]["id"]
    assert detail["open"] is True
    (inv,) = detail["invoices"]
    assert (inv["id"], inv["total_amount"], inv["outstanding_amount"], inv["currency"]) == (
        made["invoice"]["id"],
        "1000.0000",
        "400.0000",
        "USD",
    )
    assert (inv["due_date"], inv["due_date_basis"]) == ("2027-09-01", "realisation_record")
    (rec,) = detail["realisations"]
    assert (rec["id"], rec["invoice_id"], rec["amount"], rec["current_stage"], rec["status"]) == (
        made["records"][0],
        made["invoice"]["id"],
        "600.0000",
        "payment_received",
        "open",
    )
    assert rec["deadline"] == "2027-09-01"
    (alloc,) = detail["remittance_allocations"]
    assert alloc["amount"] == "600.0000"
    assert alloc["reference"].startswith("SYNIRM")
    assert detail["requests"] == []
    # Payment partial, but the received part is proved by the IRM.
    assert _steps(detail)["bank_advice"] == "partial"


async def test_detail_404s(client: httpx.AsyncClient, ws: Workspace, make_workspace: Any) -> None:
    made = await _shipment(client, ws)
    draft = await _sb(client, ws, made["shipment"]["id"], number=None, declaration_date=None)
    cancelled = await _bill(client, ws)
    ok(
        await client.post(
            f"{DECLARATIONS}/{cancelled['sb']['id']}/transitions",
            json={"to": "cancelled", "reason": "Wrong invoice (synthetic)"},
            headers=if_match(ws.headers(), cancelled["sb"]["version"]),
        )
    )
    imported = await _bill(client, ws)
    await rows(
        ws,
        "UPDATE customs_declarations SET trade_direction = 'import' WHERE id = :id RETURNING id",
        id=imported["sb"]["id"],
    )
    other = await make_workspace()
    theirs = await _bill(client, other)
    for declaration_id in (
        str(uuid.uuid4()),
        draft["id"],
        cancelled["sb"]["id"],
        imported["sb"]["id"],
        theirs["sb"]["id"],
    ):
        r = await client.get(f"{URL}/{declaration_id}", headers=ws.headers())
        assert r.status_code == 404, declaration_id
        assert r.json()["details"]["code"] == "shipping_bill_not_found"
    assert (await client.get(f"{URL}/not-a-uuid", headers=ws.headers())).status_code == 422


async def test_detail_of_a_closed_bill(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await _bill(client, ws, amount="500.00")
    await note(client, ws, made["invoice"]["id"], "credit", "500.00")
    detail = await get(client, f"{URL}/{made['sb']['id']}", ws.headers())
    assert detail["open"] is False
    assert (detail["next_action"], detail["missing_step"], detail["request_drafts"]) == (
        "none",
        None,
        [],
    )
    # Its last due date: the invoice date + 9 months.
    assert (detail["due_date"], detail["due_date_basis"], detail["band"]) == (
        "2027-09-01",
        "invoice_date",
        "ok",
    )
    assert detail["amounts"][0]["outstanding"] == "0.0000"
    assert made["sb"]["id"] not in _ids(await _list(client, ws))


# ---------------------------------------------------------------- AC7: isolation and more


async def test_other_tenant_sees_nothing(
    client: httpx.AsyncClient, ws: Workspace, make_workspace: Any
) -> None:
    mine = await _bill(client, ws)
    other = await make_workspace()
    page = await _list(client, other)
    assert page["tracked"] is True
    assert mine["sb"]["id"] not in _ids(page)
    assert page["items"] == []
    assert page["totals"] == []
    r = await client.get(f"{URL}/{mine['sb']['id']}", headers=other.headers())
    assert r.status_code == 404


async def test_entity_scope(client: httpx.AsyncClient, ws: Workspace) -> None:
    dxb = await dubai_entity(client, ws)
    home = await _bill(client, ws)
    dubai = await _bill(client, ws, entity_id=dxb["id"])
    finance, member_id = await member_headers(client, ws, Role.FINANCE)
    ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    everyone = _ids(await _list(client, ws))
    assert {home["sb"]["id"], dubai["sb"]["id"]} <= set(everyone)
    seen = await _list(client, ws, headers=finance)
    assert _ids(seen) == [dubai["sb"]["id"]]
    assert (await client.get(f"{URL}/{home['sb']['id']}", headers=finance)).status_code == 404
    assert ok(await client.get(f"{URL}/{dubai['sb']['id']}", headers=finance))["open"] is True


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.SALES])
async def test_needs_finance_read(client: httpx.AsyncClient, ws: Workspace, role: Role) -> None:
    made = await _bill(client, ws)
    headers = await ws.add_member(role)
    assert (await client.get(URL, headers=headers)).status_code == 403
    assert (await client.get(f"{URL}/{made['sb']['id']}", headers=headers)).status_code == 403
    finance = await ws.add_member(Role.FINANCE)
    assert (await client.get(URL, headers=finance)).status_code == 200


async def test_query_count_is_flat(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    await _bill(client, ws, amount="1000.00", paid="100.00")
    with counting(api_engine) as few:
        r = await client.get(URL, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 1
    for _ in range(11):
        await _bill(client, ws, amount="1000.00", paid="100.00")
    with counting(api_engine) as many:
        r = await client.get(URL, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 12
    assert len(many) == len(few), "\n".join(many)


async def test_untracked_pack(client: httpx.AsyncClient, other_ws: Workspace) -> None:
    page = await _list(client, other_ws)
    assert (page["tracked"], page["items"], page["totals"], page["caution_rule"]) == (
        False,
        [],
        [],
        None,
    )
    r = await client.get(f"{URL}/{uuid.uuid4()}", headers=other_ws.headers())
    assert r.status_code == 404
    assert r.json()["details"]["code"] == "shipping_bill_not_found"
