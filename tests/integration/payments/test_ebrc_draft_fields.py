"""The e-BRC draft carries the mapped inward remittance (#641, DGFT eBRC spec v1.3 §4.3):
which IRM is used, the port code fallback, isolation and who can see the draft."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.customs.conftest import sb_body
from tests.integration.payments.money_support import IRMS, allocate, get, irm
from tests.integration.payments.support import (
    API,
    NOW,
    REALISATION,
    customer,
    invoice,
    ok,
    payment,
    sales_order,
    shipment,
)

DECLARATIONS = f"{API}/customs-declarations"
NEW_KEYS = (
    "port_code",
    "irm_number",
    "irm_date",
    "irm_ifsc_code",
    "irm_ad_code",
    "irm_currency",
    "irm_mapped_amount",
    "irm_purpose_code",
)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def _invoice(
    client: httpx.AsyncClient, ws: Workspace, *, bill: bool = False
) -> dict[str, Any]:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    if bill:
        body = sb_body(ship["id"], customs_office="INNSA1")
        ok(await client.post(DECLARATIONS, json=body, headers=ws.headers()), 201)
    return await invoice(client, ws, so["id"], shipment_id=ship["id"])


async def _pay(
    client: httpx.AsyncClient, ws: Workspace, inv: dict[str, Any], amount: str
) -> tuple[dict[str, Any], str]:
    p = await payment(client, ws, amount)
    result = await allocate(client, ws, p["id"], inv["id"], amount)
    (record_id,) = result["realisation_ids"]
    return p, record_id


async def _map(
    client: httpx.AsyncClient,
    ws: Workspace,
    made: dict[str, Any],
    inv: dict[str, Any],
    amount: str,
    **line: Any,
) -> dict[str, Any]:
    r = await client.post(
        f"{IRMS}/{made['id']}/allocations",
        json={"lines": [{"amount": amount, "invoice_id": inv["id"], **line}]},
        headers={**ws.headers(), "If-Match": f'"{made["version"]}"'},
    )
    return ok(r)


async def _advice(client: httpx.AsyncClient, ws: Workspace, record_id: str) -> dict[str, Any]:
    r = await client.post(
        f"{REALISATION}/{record_id}/stages",
        json={"stage": "bank_advice", "reference": "FIRA-SYN-001"},
        headers=ws.headers(),
    )
    return ok(r)["filing_draft"]


def _port(code: str, ref: str) -> dict[str, str]:
    """A shipping bill reference on a mapping: the port code needs the number and date."""
    return {"declaration_ref": ref, "declaration_date": "2026-11-20", "port_code": code}


def _irm_keys(draft: dict[str, Any]) -> list[Any]:
    return [draft[k] for k in NEW_KEYS if k != "port_code"]


async def test_ac1_facts_from_mapped_irm(client: httpx.AsyncClient, ws: Workspace) -> None:
    # One live allocation: its IRM and port code flow into the draft.
    inv = await _invoice(client, ws)
    _, record = await _pay(client, ws, inv, "12405.00")
    made = await irm(
        client,
        ws,
        "12405.00",
        reference="IRM-SYN-0001",
        bank_code="HDFC0000123",
        branch_code="06037",
    )
    await _map(client, ws, made, inv, "12405.00", **_port("INMUN1", "7800001"))
    draft = await _advice(client, ws, record)
    assert draft["fira_number"] == "FIRA-SYN-001"
    assert draft["port_code"] == "INMUN1"
    assert draft["irm_number"] == "IRM-SYN-0001"
    assert draft["irm_date"] == "2026-12-01"
    assert draft["irm_ifsc_code"] == "HDFC0000123"
    assert draft["irm_ad_code"] == "06037"
    assert draft["irm_currency"] == "USD"
    assert draft["irm_mapped_amount"] == "12405.0000"
    assert draft["irm_purpose_code"] == "P0102"
    assert draft["fields_to_check"] is None

    # A 14-digit customs AD code is left out and flagged.
    inv = await _invoice(client, ws)
    _, record = await _pay(client, ws, inv, "12405.00")
    made = await irm(client, ws, "12405.00", branch_code="12345678901234")
    await _map(client, ws, made, inv, "12405.00", **_port("INMUN1", "7800002"))
    draft = await _advice(client, ws, record)
    assert (draft["irm_currency"], draft["irm_ad_code"]) == ("USD", None)
    assert draft["fields_to_check"] == "irm_ad_code"

    # Two live allocations: each payment's record uses the IRM that payment arrived on.
    inv = await _invoice(client, ws)
    p1, rec1 = await _pay(client, ws, inv, "6000.00")
    p2, rec2 = await _pay(client, ws, inv, "6405.00")
    irm1 = await irm(client, ws, "6000.00", reference="IRM-P1", payment_id=p1["id"])
    irm2 = await irm(client, ws, "6405.00", reference="IRM-P2", payment_id=p2["id"])
    await _map(client, ws, irm1, inv, "6000.00", **_port("INMUN1", "7800003"))
    await _map(client, ws, irm2, inv, "6405.00", **_port("INNSA1", "7800004"))
    d1, d2 = await _advice(client, ws, rec1), await _advice(client, ws, rec2)
    assert (d1["irm_number"], d1["port_code"]) == ("IRM-P1", "INMUN1")
    assert (d2["irm_number"], d2["port_code"]) == ("IRM-P2", "INNSA1")

    # Two unrelated IRMs (neither tied to the payment): nothing is guessed.
    inv = await _invoice(client, ws)
    _, record = await _pay(client, ws, inv, "12405.00")
    a = await irm(client, ws, "6000.00")
    b = await irm(client, ws, "6405.00")
    await _map(client, ws, a, inv, "6000.00", **_port("INMUN1", "7800005"))
    await _map(client, ws, b, inv, "6405.00", **_port("INNSA1", "7800006"))
    draft = await _advice(client, ws, record)
    assert _irm_keys(draft) == [None] * 7
    assert draft["port_code"] is None

    # A reversed allocation is ignored.
    inv = await _invoice(client, ws)
    _, record = await _pay(client, ws, inv, "12405.00")
    made = await irm(client, ws, "12405.00")
    mapped = await _map(client, ws, made, inv, "12405.00", **_port("INMUN1", "7800007"))
    (line,) = mapped["allocations"]
    r = await client.delete(
        f"{IRMS}/{made['id']}/allocations/{line['id']}",
        headers={**ws.headers(), "If-Match": f'"{mapped["version"]}"'},
    )
    ok(r)
    draft = await _advice(client, ws, record)
    assert _irm_keys(draft) == [None] * 7

    # No port code on the allocation: the linked shipping bill's customs office.
    inv = await _invoice(client, ws, bill=True)
    _, record = await _pay(client, ws, inv, "12405.00")
    made = await irm(client, ws, "12405.00", reference="IRM-SB")
    await _map(client, ws, made, inv, "12405.00")
    draft = await _advice(client, ws, record)
    assert (draft["irm_number"], draft["port_code"]) == ("IRM-SB", "INNSA1")

    # One IRM mapped in two lines of the invoice: the amounts are summed; same port is kept.
    inv = await _invoice(client, ws)
    _, record = await _pay(client, ws, inv, "12405.00")
    made = await irm(client, ws, "12405.00", reference="IRM-TWO")
    mapped = await _map(client, ws, made, inv, "5000.00", **_port("INMUN1", "7800011"))
    await _map(client, ws, mapped, inv, "7405.00", **_port("INMUN1", "7800012"))
    draft = await _advice(client, ws, record)
    assert draft["irm_mapped_amount"] == "12405.0000"
    assert (draft["port_code"], draft["fields_to_check"]) == ("INMUN1", None)

    # The lines name different ports: port code left out and listed.
    inv = await _invoice(client, ws)
    _, record = await _pay(client, ws, inv, "12405.00")
    made = await irm(client, ws, "12405.00", reference="IRM-SPLIT")
    mapped = await _map(client, ws, made, inv, "5000.00", **_port("INMUN1", "7800013"))
    await _map(client, ws, mapped, inv, "7405.00", **_port("INNSA1", "7800014"))
    draft = await _advice(client, ws, record)
    assert (draft["irm_number"], draft["irm_mapped_amount"]) == ("IRM-SPLIT", "12405.0000")
    assert draft["port_code"] is None
    assert draft["fields_to_check"] == "port_code"


async def test_ac5_isolation_and_visibility(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    make_workspace: WorkspaceFactory,
) -> None:
    inv = await _invoice(client, ws)
    _, record = await _pay(client, ws, inv, "12405.00")
    made = await irm(client, ws, "12405.00", reference="IRM-SYN-0002")
    await _map(client, ws, made, inv, "12405.00", **_port("INMUN1", "7800008"))
    # Workspace B can't reach A's record, nor map B's IRM to A's invoice.
    r = await client.post(
        f"{REALISATION}/{record}/stages",
        json={"stage": "bank_advice"},
        headers=other_ws.headers(),
    )
    assert r.status_code == 404
    assert (await get(client, REALISATION, other_ws.headers()))["items"] == []
    r = await client.post(
        f"{IRMS}/{made['id']}/allocations",
        json={"lines": [{"amount": "1", "invoice_id": inv["id"]}]},
        headers={**other_ws.headers(), "If-Match": f'"{made["version"]}"'},
    )
    assert r.status_code == 404
    # The other direction: tenant B's own IRM can't be mapped to A's invoice.
    ws_b = await make_workspace()
    theirs = await irm(client, ws_b, "100.00", reference="IRM-B-0001")
    r = await client.post(
        f"{IRMS}/{theirs['id']}/allocations",
        json={"lines": [{"amount": "1", "invoice_id": inv["id"]}]},
        headers={**ws_b.headers(), "If-Match": f'"{theirs["version"]}"'},
    )
    assert r.status_code == 404

    draft = await _advice(client, ws, record)
    assert draft["irm_number"] == "IRM-SYN-0002"
    # A role without finance access sees the record without the draft, new keys included.
    viewer = await ws.add_member(Role.VIEWER)
    seen = (await get(client, REALISATION, viewer))["items"]
    assert [i["id"] for i in seen] == [record]
    assert seen[0]["filing_draft"] is None
    assert "IRM-SYN-0002" not in str(seen[0])
    assert (await get(client, REALISATION, ws.headers()))["items"][0]["filing_draft"][
        "port_code"
    ] == "INMUN1"
