"""Import purchase orders and goods receipts through the API (ADR 0139): import defaults and guards,
requirements from the rule packs, partial receipts with rejections, exact unit conversion,
over-receipt, containers, If-Match, idempotency, reversal and its guards, permissions, tenant
isolation and history."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.buying.support import (
    API,
    GRN,
    LOTS,
    NOW,
    PO,
    SETTINGS,
    SHIP,
    SO,
    TODAY,
    Masters,
    batch,
    if_match,
    import_po,
    masters,
    ok,
    po_line,
    post,
    problem,
    receipt_line,
    receive,
    sales_order,
    warehouse,
)
from tests.integration.conftest import Workspace


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


@pytest.fixture
async def m(client: httpx.AsyncClient, ws: Workspace) -> Masters:
    return await masters(client, ws)


def line_id(po: dict[str, Any], n: int = 0) -> str:
    return str(po["lines"][n]["id"])


# ---------------------------------------------------------------- import purchase orders


async def test_import_po_takes_origin_from_the_supplier_and_destination_from_the_workspace(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    assert po["trade_direction"] == "import"
    assert (po["origin_country"], po["destination_country"]) == ("CN", "IN")
    assert (po["port_of_loading"], po["port_of_discharge"], po["transport_mode"]) == (
        "CNNGB",
        "INNSA",
        "sea",
    )
    assert po["status"] == "issued"
    assert po["receipt_status"] == "not_received"
    assert po["lines"][0]["balance_qty"] == "1000.0000"


async def test_an_import_needs_a_supplier_abroad(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    body = {
        "supplier_id": m.local_supplier,
        "trade_direction": "import",
        "currency": "USD",
        "lines": [po_line(m.sorbitol)],
    }
    problem(await client.post(PO, json=body, headers=ws.headers()), 422, "not_an_import")
    body["origin_country"] = "VN"
    made = await post(client, PO, body, ws.headers())
    assert made["origin_country"] == "VN"


async def test_an_import_po_is_issued_only_with_an_incoterm_and_its_place(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m, issue=False, incoterm=None, incoterm_place=None)
    r = await client.post(
        f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
    )
    problem(r, 409, "incoterm_required")
    patched = ok(
        await client.patch(
            f"{PO}/{po['id']}",
            json={"incoterm": "FOB"},
            headers=if_match(ws.headers(), po["version"]),
        )
    )
    r = await client.post(
        f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
    )
    assert r.status_code == 409, r.text
    ok(
        await client.patch(
            f"{PO}/{po['id']}",
            json={"incoterm_place": "Ningbo"},
            headers=if_match(ws.headers(), patched["version"]),
        )
    )
    issued = ok(
        await client.post(
            f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
        )
    )
    assert issued["status"] == "issued"


async def test_an_export_side_po_is_issued_without_an_incoterm(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await post(
        client,
        PO,
        {"supplier_id": m.local_supplier, "currency": "INR", "lines": [po_line(m.sorbitol)]},
        ws.headers(),
    )
    assert po["origin_country"] is None
    issued = ok(
        await client.post(
            f"{PO}/{po['id']}/transitions", json={"to": "issued"}, headers=ws.headers()
        )
    )
    assert issued["status"] == "issued"


async def test_expected_duty_is_a_manual_estimate_hidden_from_viewers(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(
        client,
        ws,
        m,
        expected_duty_amount="31500.00",
        expected_duty_currency="INR",
        expected_duty_note="BCD 7.5% + SWS + IGST, broker's estimate",
    )
    assert po["expected_duty_source"] == "manual"
    assert po["expected_duty_amount"] == "31500.0000"
    viewer = await ws.add_member(Role.VIEWER)
    seen = ok(await client.get(f"{PO}/{po['id']}", headers=viewer))
    assert seen["costs_visible"] is False
    assert seen["expected_duty_amount"] is None
    assert seen["expected_duty_note"] is None
    # An estimate changes after the order is issued; clearing it clears its source.
    cleared = ok(
        await client.patch(
            f"{PO}/{po['id']}",
            json={"expected_duty_amount": None, "expected_duty_currency": None},
            headers=if_match(ws.headers(), po["version"]),
        )
    )
    assert cleared["expected_duty_source"] is None
    assert cleared["expected_duty_note"] is None


async def test_expected_duty_needs_its_currency(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    r = await client.post(
        PO,
        json={
            "supplier_id": m.supplier,
            "trade_direction": "import",
            "currency": "USD",
            "expected_duty_amount": "10.00",
            "lines": [po_line(m.sorbitol)],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 422, r.text


async def test_requirements_of_an_import_come_from_the_rule_packs_and_the_destination_pack(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    req = ok(await client.get(f"{PO}/{po['id']}/requirements", headers=ws.headers()))
    assert req["facts"]["trade_direction"] == "import"
    assert (req["facts"]["origin_country"], req["facts"]["destination_country"]) == ("CN", "IN")
    assert req["facts"]["hs_codes"] == ["290544"]
    assert "IMPORT_DECL" in {d["document_type_code"] for d in req["documents"]}
    assert {"code": "BILL_OF_ENTRY", "name": "Bill of entry", "system": "ICEGATE"} in req[
        "declarations"
    ]
    air = ok(
        await client.get(
            f"{PO}/{po['id']}/requirements", params={"mode": "air"}, headers=ws.headers()
        )
    )
    assert air["facts"]["transport_mode"] == "air"


async def test_requirements_are_for_imports_only(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await post(
        client,
        PO,
        {"supplier_id": m.local_supplier, "currency": "INR", "lines": [po_line(m.sorbitol)]},
        ws.headers(),
    )
    problem(
        await client.get(f"{PO}/{po['id']}/requirements", headers=ws.headers()),
        409,
        "not_an_import",
    )


# ---------------------------------------------------------------- receipts


async def test_partial_receipt_with_a_rejection_then_the_rest(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    first = await receive(
        client,
        ws,
        po,
        [
            receipt_line(
                line_id(po),
                "400",
                "380",
                "20",
                rejection_reason="Torn bags",
                lot=batch("NB-2611-01", TODAY + timedelta(days=400), TODAY - timedelta(days=20)),
            )
        ],
    )
    assert first["status"] == "posted"
    assert first["ref"].startswith("GRN/")
    assert first["purchase_order_ref"] == po["ref"]
    [ln] = first["lines"]
    assert (ln["received_qty"], ln["accepted_qty"], ln["rejected_qty"]) == (
        "400.0000",
        "380.0000",
        "20.0000",
    )
    assert ln["rejection_reason"] == "Torn bags"
    lot = ok(await client.get(f"{LOTS}/{ln['lot_id']}", headers=ws.headers()))
    assert (lot["on_hand_qty"], lot["unit"], lot["source"]) == ("380.0000", "KGM", "receipt")
    assert (lot["batch_number"], lot["origin_country"]) == ("NB-2611-01", "CN")
    assert lot["goods_receipt_ref"] == first["ref"]
    assert (lot["unit_cost"], lot["cost_currency"]) == ("2.5000", "USD")
    assert [mv["kind"] for mv in lot["movements"]] == ["receipt"]

    after = ok(await client.get(f"{PO}/{po['id']}", headers=ws.headers()))
    pl = after["lines"][0]
    assert (pl["received_qty"], pl["accepted_qty"], pl["rejected_qty"], pl["balance_qty"]) == (
        "400.0000",
        "380.0000",
        "20.0000",
        "620.0000",
    )
    assert after["receipt_status"] == "partially_received"
    assert after["version"] == po["version"] + 1

    await receive(client, ws, po, [receipt_line(line_id(po), "620")])
    done = ok(await client.get(f"{PO}/{po['id']}", headers=ws.headers()))
    assert done["receipt_status"] == "received"
    assert done["lines"][0]["balance_qty"] == "0.0000"
    listed = ok(await client.get(GRN, params={"purchase_order_id": po["id"]}, headers=ws.headers()))
    assert len(listed["items"]) == 2


async def test_a_receipt_counted_in_bags_converts_exactly(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    made = await receive(client, ws, po, [receipt_line(line_id(po), "16", unit="XBG")])
    [ln] = made["lines"]
    assert (ln["unit"], ln["po_unit"], ln["po_received_qty"]) == ("XBG", "KGM", "400.0000")
    lot = ok(await client.get(f"{LOTS}/{ln['lot_id']}", headers=ws.headers()))
    assert (lot["on_hand_qty"], lot["unit"]) == ("400.0000", "KGM")


async def test_a_conversion_that_would_need_rounding_is_refused(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m, [po_line(m.sorbitol, "40", "75.0000", unit="XDR")])
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "lines": [receipt_line(line_id(po), "100", unit="KGM")],
        },
        headers=ws.headers(),
    )
    problem(r, 422, "quantity_not_exact")
    # 90 kg is exactly 3 drums.
    made = await receive(client, ws, po, [receipt_line(line_id(po), "90", unit="KGM")])
    assert made["lines"][0]["po_received_qty"] == "3.0000"


async def test_units_that_dont_convert_are_refused(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "lines": [receipt_line(line_id(po), "10", unit="C62")],
        },
        headers=ws.headers(),
    )
    problem(r, 422, "unit_not_convertible")


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (
            {"received_qty": "10", "accepted_qty": "8", "rejected_qty": "1"},
            "quantities_dont_add_up",
        ),
        ({"received_qty": "10", "accepted_qty": "8", "rejected_qty": "2"}, "rejection_reason"),
    ],
)
async def test_receipt_line_rules(
    client: httpx.AsyncClient, ws: Workspace, m: Masters, line: dict[str, str], code: str
) -> None:
    po = await import_po(client, ws, m)
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "lines": [{"purchase_order_line_id": line_id(po), **line}],
        },
        headers=ws.headers(),
    )
    body = problem(r, 422, code)
    assert body["details"]["line"] == 1


async def test_a_line_of_another_purchase_order_is_refused(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    other = await import_po(client, ws, m)
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "lines": [receipt_line(line_id(other), "10")],
        },
        headers=ws.headers(),
    )
    problem(r, 422, "po_line_not_found")


async def test_over_receipt_needs_the_workspace_allowance(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    await receive(client, ws, po, [receipt_line(line_id(po), "600")])
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "lines": [receipt_line(line_id(po), "410")],
        },
        headers=ws.headers(),
    )
    body = problem(r, 409, "over_receipt")
    assert (body["details"]["received"], body["details"]["ordered"]) == ("1010", "1000")
    settings = ok(await client.get(SETTINGS, headers=ws.headers()))
    ok(
        await client.put(
            SETTINGS,
            json={**{k: v for k, v in settings.items() if k != "version"}, "over_receipt_pct": "1"},
            headers=ws.headers(),
        )
    )
    await receive(client, ws, po, [receipt_line(line_id(po), "410")])


async def test_only_an_issued_open_po_receives(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    draft = await import_po(client, ws, m, issue=False)
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": draft["id"],
            "location_id": await warehouse(client, ws),
            "lines": [receipt_line(line_id(draft), "10")],
        },
        headers=ws.headers(),
    )
    problem(r, 409, "po_not_receivable")


async def test_goods_are_not_received_in_the_future(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "received_on": (TODAY + timedelta(days=1)).isoformat(),
            "lines": [receipt_line(line_id(po), "10")],
        },
        headers=ws.headers(),
    )
    problem(r, 422, "future_date")


async def test_expired_goods_are_rejected_not_accepted(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    old = batch("OLD-1", TODAY - timedelta(days=1))
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "lines": [receipt_line(line_id(po), "10", lot=old)],
        },
        headers=ws.headers(),
    )
    problem(r, 422, "expired_on_receipt")
    made = await receive(
        client,
        ws,
        po,
        [receipt_line(line_id(po), "10", "0", "10", rejection_reason="Expired", lot=old)],
    )
    assert made["lines"][0]["lot_id"] is None


async def test_a_warehouse_receipt_needs_its_location(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    r = await client.post(
        GRN,
        json={"purchase_order_id": po["id"], "lines": [receipt_line(line_id(po), "10")]},
        headers=ws.headers(),
    )
    assert r.status_code == 422, r.text


async def test_goods_go_straight_into_a_container(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    so = await sales_order(client, ws, m, m.sorbitol)
    ok(await client.post(f"{SO}/{so['id']}/issue-proforma", json={}, headers=ws.headers()))
    ok(
        await client.post(
            f"{SO}/{so['id']}/transitions", json={"to": "confirmed"}, headers=ws.headers()
        )
    )
    ship = await post(
        client, f"{SO}/{so['id']}/shipments", {"pol": "INNSA", "pod": "NLRTM"}, ws.headers()
    )
    container = await post(
        client, f"{SHIP}/{ship['id']}/containers", {"size_type": "22G1"}, ws.headers()
    )
    made = await receive(
        client,
        ws,
        po,
        [receipt_line(line_id(po), "500")],
        destination="container",
        location_id=None,
        container_id=container["id"],
    )
    assert made["destination"] == "container"
    assert made["container_id"] == container["id"]
    lot = ok(await client.get(f"{LOTS}/{made['lines'][0]['lot_id']}", headers=ws.headers()))
    assert (lot["destination"], lot["container_id"]) == ("container", container["id"])
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "destination": "container",
            "container_id": po["id"],
            "lines": [receipt_line(line_id(po), "10")],
        },
        headers=ws.headers(),
    )
    problem(r, 422, "container_not_found")


async def test_edit_needs_if_match_and_only_changes_references(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    made = await receive(client, ws, po, [receipt_line(line_id(po), "10")])
    url = f"{GRN}/{made['id']}"
    assert (await client.patch(url, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(url, json={"notes": "x"}, headers=if_match(ws.headers(), 99))
    assert stale.status_code == 412
    r = await client.patch(
        url, json={"received_qty": "5"}, headers=if_match(ws.headers(), made["version"])
    )
    assert r.status_code == 422
    edited = ok(
        await client.patch(
            url,
            json={"delivery_reference": "BL-NGB-7781", "notes": "Seal intact"},
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert (edited["delivery_reference"], edited["version"]) == ("BL-NGB-7781", made["version"] + 1)
    got = await client.get(url, headers=ws.headers())
    assert got.headers["ETag"] == f'W/"{edited["version"]}"'
    history = ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "goods_receipt", "subject_id": made["id"]},
            headers=ws.headers(),
        )
    )
    assert {e["action"] for e in history["items"]} >= {"create", "update"}


async def test_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await import_po(client, ws, m)
    body = {
        "purchase_order_id": po["id"],
        "location_id": await warehouse(client, ws),
        "lines": [receipt_line(line_id(po), "100")],
    }
    headers = {**ws.headers(), "Idempotency-Key": "grn-once-1"}
    a = await post(client, GRN, body, headers)
    b = await post(client, GRN, body, headers)
    assert a["id"] == b["id"]
    after = ok(await client.get(f"{PO}/{po['id']}", headers=ws.headers()))
    assert after["lines"][0]["received_qty"] == "100.0000"


async def test_reversal_puts_the_po_back_and_reverses_the_lots(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    made = await receive(
        client, ws, po, [receipt_line(line_id(po), "300", "290", "10", rejection_reason="Wet")]
    )
    lot_id = made["lines"][0]["lot_id"]
    r = await client.post(f"{GRN}/{made['id']}/reverse", json={}, headers=ws.headers())
    assert r.status_code == 422
    reversed_ = ok(
        await client.post(
            f"{GRN}/{made['id']}/reverse",
            json={"reason": "Posted against the wrong order"},
            headers=if_match(ws.headers(), made["version"]),
        )
    )
    assert reversed_["status"] == "reversed"
    assert reversed_["reversal_reason"] == "Posted against the wrong order"
    lot = ok(await client.get(f"{LOTS}/{lot_id}", headers=ws.headers()))
    assert (lot["status"], lot["on_hand_qty"]) == ("reversed", "0.0000")
    assert [(mv["kind"], mv["quantity"]) for mv in lot["movements"]] == [
        ("receipt", "290.0000"),
        ("receipt_reversal", "-290.0000"),
    ]
    after = ok(await client.get(f"{PO}/{po['id']}", headers=ws.headers()))
    assert after["receipt_status"] == "not_received"
    assert after["lines"][0]["received_qty"] == "0.0000"
    again = await client.post(
        f"{GRN}/{made['id']}/reverse", json={"reason": "again"}, headers=ws.headers()
    )
    problem(again, 409, "already_reversed")
    edit = await client.patch(
        f"{GRN}/{made['id']}",
        json={"notes": "late note"},
        headers=if_match(ws.headers(), reversed_["version"]),
    )
    problem(edit, 409, "receipt_reversed")
    # Reversed lots stay out of lists unless asked for.
    listed = ok(await client.get(LOTS, params={"product_id": m.sorbitol}, headers=ws.headers()))
    assert lot_id not in {x["id"] for x in listed["items"]}
    asked = ok(
        await client.get(
            LOTS, params={"product_id": m.sorbitol, "status": "reversed"}, headers=ws.headers()
        )
    )
    assert lot_id in {x["id"] for x in asked["items"]}


async def test_reversal_is_refused_while_a_lot_is_allocated_or_has_moved(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    made = await receive(client, ws, po, [receipt_line(line_id(po), "300")])
    lot_id = made["lines"][0]["lot_id"]
    so = await sales_order(client, ws, m, m.sorbitol)
    lot = await post(
        client,
        f"{LOTS}/{lot_id}/allocations",
        {"sales_order_line_id": so["lines"][0]["id"], "quantity": "100"},
        ws.headers(),
    )
    r = await client.post(
        f"{GRN}/{made['id']}/reverse", json={"reason": "wrong"}, headers=ws.headers()
    )
    body = problem(r, 409, "lots_in_use")
    assert body["details"]["refs"] == [lot["ref"]]
    ok(
        await client.delete(
            f"{LOTS}/{lot_id}/allocations/{lot['allocations'][0]['id']}", headers=ws.headers()
        )
    )
    # Moved since the receipt (adjusted down and back up): still in use.
    for qty in ("-5", "5"):
        await post(
            client,
            f"{LOTS}/{lot_id}/movements",
            {"kind": "adjustment", "quantity": qty, "reason": "Recount"},
            ws.headers(),
        )
    r = await client.post(
        f"{GRN}/{made['id']}/reverse", json={"reason": "wrong"}, headers=ws.headers()
    )
    problem(r, 409, "lots_in_use")


async def test_a_po_with_receipts_cant_be_cancelled(
    client: httpx.AsyncClient, ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    await receive(client, ws, po, [receipt_line(line_id(po), "10")])
    r = await client.post(
        f"{PO}/{po['id']}/transitions",
        json={"to": "cancelled", "reason": "Supplier failed"},
        headers=ws.headers(),
    )
    problem(r, 409, "po_has_receipts")


async def test_permissions(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await import_po(client, ws, m)
    viewer = await ws.add_member(Role.VIEWER)
    ops = await ws.add_member(Role.OPS)
    body = {
        "purchase_order_id": po["id"],
        "location_id": await warehouse(client, ws),
        "lines": [receipt_line(line_id(po), "10")],
    }
    assert (await client.post(GRN, json=body, headers=viewer)).status_code == 403
    made = await post(client, GRN, body, ops)
    assert ok(await client.get(f"{GRN}/{made['id']}", headers=viewer))["id"] == made["id"]
    r = await client.post(f"{GRN}/{made['id']}/reverse", json={"reason": "x"}, headers=viewer)
    assert r.status_code == 403


async def test_another_workspace_sees_nothing(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, m: Masters
) -> None:
    po = await import_po(client, ws, m)
    made = await receive(client, ws, po, [receipt_line(line_id(po), "10")])
    assert (await client.get(f"{GRN}/{made['id']}", headers=other_ws.headers())).status_code == 404
    assert ok(await client.get(GRN, headers=other_ws.headers()))["items"] == []
    r = await client.post(
        GRN,
        json={
            "purchase_order_id": po["id"],
            "location_id": await warehouse(client, ws),
            "lines": [receipt_line(line_id(po), "10")],
        },
        headers=other_ws.headers(),
    )
    problem(r, 422, "po_not_found")
    r = await client.post(
        f"{GRN}/{made['id']}/reverse", json={"reason": "x"}, headers=other_ws.headers()
    )
    assert r.status_code == 404


async def test_list_filters_and_pages(client: httpx.AsyncClient, ws: Workspace, m: Masters) -> None:
    po = await import_po(client, ws, m)
    made = [await receive(client, ws, po, [receipt_line(line_id(po), "10")]) for _ in range(3)]
    ok(
        await client.post(
            f"{GRN}/{made[0]['id']}/reverse", json={"reason": "dup"}, headers=ws.headers()
        )
    )
    page = ok(await client.get(GRN, params={"limit": 2}, headers=ws.headers()))
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    rest = ok(
        await client.get(
            GRN, params={"limit": 2, "cursor": page["next_cursor"]}, headers=ws.headers()
        )
    )
    assert len(rest["items"]) == 1
    posted = ok(await client.get(GRN, params={"status": "posted"}, headers=ws.headers()))
    assert {x["id"] for x in posted["items"]} == {made[1]["id"], made[2]["id"]}
    found = ok(
        await client.get(GRN, params={"q": made[2]["delivery_reference"]}, headers=ws.headers())
    )
    assert [x["id"] for x in found["items"]] == [made[2]["id"]]
    assert (await client.get(f"{GRN}/{po['id']}", headers=ws.headers())).status_code == 404
