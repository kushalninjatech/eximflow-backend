"""Inward remittances (India: IRMs) and their mapping to invoices and shipping bills (ADR 0104):
pack rules, limits, the customs seam, undo, If-Match, idempotency, roles, other workspaces."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import IRMS, allocate, get, irm, rows, scalar
from tests.integration.payments.support import (
    NOW,
    REALISATION,
    customer,
    if_match,
    invoice,
    ok,
    payment,
    sales_order,
    shipment,
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _map(
    client: httpx.AsyncClient,
    ws: Workspace,
    remittance: dict[str, Any],
    lines: list[dict[str, Any]],
    *,
    code: int = 200,
) -> dict[str, Any]:
    r = await client.post(
        f"{IRMS}/{remittance['id']}/allocations",
        json={"lines": lines},
        headers=if_match(ws.headers(), remittance["version"]),
    )
    return ok(r, code)


async def test_record_and_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    p = await payment(client, ws, "12405.00", payer_party_id=cust)
    made = await irm(
        client,
        ws,
        "12405.00",
        reference="49580B04E2396763PAY001",
        payment_id=p["id"],
        customer_id=cust,
        remitter_name="Rhein Chemie Synthetic GmbH",
        remitter_country="DE",
        issue_date="2026-12-01",
    )
    assert (made["scheme"], made["reference_label"], made["pack_code"]) == (
        "IRM",
        "IRM number",
        "IN",
    )
    assert (made["status"], made["available_amount"], made["certificate_eligible"]) == (
        "unallocated",
        "12405.0000",
        True,
    )
    assert made["purpose_label"].startswith("Realisation of export bills")
    got = await client.get(f"{IRMS}/{made['id']}", headers=ws.headers())
    assert got.headers["etag"] == 'W/"1"'
    page = await get(client, f"{IRMS}?payment_id={p['id']}", ws.headers())
    assert [x["id"] for x in page["items"]] == [made["id"]]
    assert (await get(client, f"{IRMS}?q=E2396763", ws.headers()))["items"][0]["id"] == made["id"]
    assert (await get(client, f"{IRMS}?status=allocated", ws.headers()))["items"] == []
    audit = await rows(
        ws, "SELECT subject_type, summary FROM audit_log WHERE subject_id = :id", id=made["id"]
    )
    assert audit[0][0] == "inward_remittance"
    assert "IRM 49580B04E2396763PAY001" in audit[0][1]


@pytest.mark.parametrize(
    ("override", "code"),
    [
        ({"bank_code": "BADIFSC"}, "remittance_bank_code_format"),
        ({"branch_code": "12345678"}, "remittance_branch_code_format"),
        ({"purpose_code": "X0102"}, "remittance_purpose_format"),
        ({"reference": "has spaces!"}, "remittance_reference_format"),
        ({"amount": "10.001"}, "amount_precision"),
        ({"customer_id": str(uuid.uuid4())}, "payer_not_found"),
    ],
)
async def test_pack_shapes_are_checked(
    client: httpx.AsyncClient, ws: Workspace, override: dict[str, Any], code: str
) -> None:
    amount = override.pop("amount", "100.00")
    body = await irm(client, ws, amount, code=422, **override)
    assert body["details"]["code"] == code


async def test_duplicates_and_payment_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    await irm(client, ws, "100.00", reference="IRM-DUP-1")
    dup = await irm(client, ws, "50.00", reference="irm-dup-1", code=409)
    assert dup["details"]["code"] == "duplicate_remittance"
    eur = await payment(client, ws, "100.00", currency="EUR")
    other = await irm(client, ws, "100.00", payment_id=eur["id"], code=422)
    assert other["details"]["code"] == "remittance_payment_currency"
    missing = await client.post(
        IRMS,
        json={
            "reference": "IRM-X",
            "remittance_date": "2026-12-01",
            "currency": "USD",
            "amount": "1",
            "payment_id": str(uuid.uuid4()),
        },
        headers=ws.headers(),
    )
    assert missing.status_code == 404


async def test_purpose_codes_that_cannot_make_an_ebrc(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await irm(client, ws, "100.00", purpose_code="P0101")
    assert made["certificate_eligible"] is False


async def test_creating_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    body = {
        "reference": "IRM-IDEM-1",
        "remittance_date": "2026-12-01",
        "currency": "USD",
        "amount": "10.00",
    }
    headers = {**ws.headers(), "Idempotency-Key": "irm-idem-0001"}
    first = ok(await client.post(IRMS, json=body, headers=headers), 201)
    second = ok(await client.post(IRMS, json=body, headers=headers), 201)
    assert first["id"] == second["id"]
    assert await scalar(ws, "SELECT count(*) FROM inward_remittances") == 1


async def test_map_to_invoice_and_shipping_bill(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=ship["id"])
    p = await payment(client, ws, "12405.00")
    result = await allocate(client, ws, p["id"], inv["id"], "12405.00", charges="45.00")
    (record_id,) = result["realisation_ids"]
    made = await irm(client, ws, "12405.00", payment_id=p["id"])
    url = f"{IRMS}/{made['id']}/allocations"
    no_match = await client.post(
        url, json={"lines": [{"amount": "1", "invoice_id": inv["id"]}]}, headers=ws.headers()
    )
    assert no_match.status_code == 428
    mapped = await _map(
        client,
        ws,
        made,
        [
            {
                "amount": "12000.00",
                "invoice_id": inv["id"],
                "declaration_ref": "7800001",
                "declaration_date": "2026-11-20",
                "port_code": "innsa1",
            }
        ],
    )
    assert (mapped["status"], mapped["allocated_amount"], mapped["available_amount"]) == (
        "partially_allocated",
        "12000.0000",
        "405.0000",
    )
    (line,) = mapped["allocations"]
    assert (
        line["invoice_ref"],
        line["declaration_ref"],
        line["port_code"],
        line["shipment_id"],
    ) == (
        inv["ref"],
        "7800001",
        "INNSA1",
        ship["id"],
    )
    # The invoice's open realisation now names the shipping bill (for its e-BRC).
    rec = (await get(client, REALISATION, ws.headers()))["items"][0]
    assert (rec["id"], rec["declaration_ref"], rec["declaration_date"]) == (
        record_id,
        "7800001",
        "2026-11-20",
    )
    stale = await client.post(
        url,
        json={"lines": [{"amount": "1", "declaration_ref": "7800002"}]},
        headers=if_match(ws.headers(), made["version"]),
    )
    assert stale.status_code == 412
    # A shipping bill alone (no invoice) is a valid mapping.
    rest = await _map(client, ws, mapped, [{"amount": "405.00", "declaration_ref": "7800002"}])
    assert (rest["status"], rest["available_amount"]) == ("allocated", "0.0000")
    over = await _map(
        client, ws, rest, [{"amount": "0.01", "declaration_ref": "7800003"}], code=422
    )
    assert over["details"]["code"] == "remittance_exceeds_available"


async def test_mapping_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)  # USD 12,450.00
    inv = await invoice(client, ws, so["id"], amount="1000.00")
    draft = await invoice(client, ws, so["id"], amount="1000.00", draft=True)
    so_eur = await sales_order(client, ws, cust, currency="EUR", qty="10", price="10.0000")
    eur = await invoice(client, ws, so_eur["id"])
    made = await irm(client, ws, "5000.00")
    cases = [
        ([{"amount": "1000.01", "invoice_id": inv["id"]}], "remittance_exceeds_invoice"),
        (
            [
                {"amount": "600.00", "invoice_id": inv["id"]},
                {"amount": "400.01", "invoice_id": inv["id"], "declaration_ref": "1"},
            ],
            "remittance_exceeds_invoice",
        ),
        ([{"amount": "10.00", "invoice_id": eur["id"]}], "remittance_currency"),
        ([{"amount": "10.00", "invoice_id": draft["id"]}], "remittance_invoice_not_issued"),
        ([{"amount": "10.001", "declaration_ref": "1"}], "amount_precision"),
        (
            [{"amount": "10.00", "customs_declaration_id": str(uuid.uuid4())}],
            "declaration_not_found",
        ),
        ([{"amount": "6000.00", "declaration_ref": "1"}], "remittance_exceeds_available"),
    ]
    for lines, code in cases:
        body = await _map(client, ws, made, lines, code=422)
        assert body["details"]["code"] == code, lines
    unknown = await client.post(
        f"{IRMS}/{made['id']}/allocations",
        json={"lines": [{"amount": "1", "invoice_id": str(uuid.uuid4())}]},
        headers=if_match(ws.headers(), made["version"]),
    )
    assert unknown.status_code == 404
    shape = await client.post(
        f"{IRMS}/{made['id']}/allocations",
        json={"lines": [{"amount": "1", "port_code": "INNSA1"}]},
        headers=if_match(ws.headers(), made["version"]),
    )
    assert shape.status_code == 422
    # Nothing was mapped by the refused requests.
    assert (await get(client, f"{IRMS}/{made['id']}", ws.headers()))["allocations"] == []


async def test_undo_a_mapping(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await irm(client, ws, "100.00")
    mapped = await _map(client, ws, made, [{"amount": "100.00", "declaration_ref": "7800009"}])
    (line,) = mapped["allocations"]
    url = f"{IRMS}/{made['id']}/allocations/{line['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    undone = ok(
        await client.delete(
            url,
            params={"reason": "Wrong shipping bill"},
            headers=if_match(ws.headers(), mapped["version"]),
        )
    )
    assert (undone["status"], undone["allocated_amount"], undone["allocations"]) == (
        "unallocated",
        "0.0000",
        [],
    )
    (reversed_,) = undone["reversed_allocations"]
    assert reversed_["reversal_reason"] == "Wrong shipping bill"
    again = await client.delete(url, headers=if_match(ws.headers(), undone["version"]))
    assert again.json()["details"]["code"] == "remittance_allocation_reversed"
    missing = await client.delete(
        f"{IRMS}/{made['id']}/allocations/{made['id']}",
        headers=if_match(ws.headers(), undone["version"]),
    )
    assert missing.status_code == 404


async def test_a_mapped_invoice_cannot_be_cancelled(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    inv = await invoice(client, ws, so["id"], amount="100.00")
    made = await irm(client, ws, "100.00")
    await _map(client, ws, made, [{"amount": "100.00", "invoice_id": inv["id"]}])
    r = await client.post(
        f"/api/v1/invoices/{inv['id']}/transitions",
        json={"to": "cancelled", "reason": "x"},
        headers=if_match(ws.headers(), inv["version"]),
    )
    assert r.json()["details"]["code"] == "invoice_has_remittances"


async def test_a_workspace_without_remittances(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    body = await irm(client, other_ws, "100.00", code=422)
    assert body["details"]["code"] == "remittances_not_in_pack"


@pytest.mark.parametrize("role", [Role.OPS, Role.VIEWER, Role.SALES])
async def test_finance_only(client: httpx.AsyncClient, ws: Workspace, role: Role) -> None:
    made = await irm(client, ws, "100.00")
    headers = await ws.add_member(role)
    assert (await client.get(IRMS, headers=headers)).status_code == 403
    assert (await client.get(f"{IRMS}/{made['id']}", headers=headers)).status_code == 403
    r = await client.post(
        f"{IRMS}/{made['id']}/allocations",
        json={"lines": [{"amount": "1", "declaration_ref": "1"}]},
        headers=if_match(headers, made["version"]),
    )
    assert r.status_code == 403


async def test_other_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    made = await irm(client, ws, "100.00")
    assert (await client.get(f"{IRMS}/{made['id']}", headers=other_ws.headers())).status_code == 404
    r = await client.post(
        f"{IRMS}/{made['id']}/allocations",
        json={"lines": [{"amount": "1", "declaration_ref": "1"}]},
        headers=if_match(other_ws.headers(), made["version"]),
    )
    assert r.status_code == 404
    assert (await get(client, IRMS, other_ws.headers()))["items"] == []
