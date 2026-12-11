"""From the filed shipping bill's document to the money records (#648 AC7, ADR 0720): the proposal
is recorded unchanged, the customs hooks open the RoDTEP and drawback claims with the SB's
claimed amounts (#703), and the shipment's realisation record carries the SB number and date."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.customs.conftest import sb_date
from tests.integration.customs.test_declaration_proposal_api import (
    PROPOSALS,
    header,
    sb_document,
)
from tests.integration.payments.money_support import allocate, get
from tests.integration.payments.support import (
    API,
    INCENTIVES,
    NOW,
    REALISATION,
    customer,
    invoice,
    ok,
    payment,
    sales_order,
    shipment,
)

pytestmark = pytest.mark.asyncio

ITEMS = [
    {
        "line.description": "Black pepper whole",
        "line.hs_code": "0904.11.10",
        "line.quantity": "950 KGS",
        "line.amount": "11,875.00",
        "line.scheme_code": "60",
        "line.duty_remission_amount": "1,000.00",
        "line.drawback_amount": "880.00",
        "line.drawback_serial_no": "0904A",
    },
    {
        "line.description": "Pepper powder",
        "line.hs_code": "0904.12.00",
        "line.quantity": "50 KGS",
        "line.amount": "525.00",
        "line.scheme_code": "00",
        "line.duty_remission_amount": "234.50",
    },
]


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_sb_document_to_claims_and_realisation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    ship = await shipment(client, ws, cust, so["id"])
    sid = str(ship["id"])
    inv = await invoice(client, ws, so["id"], shipment_id=sid)

    doc = await sb_document(client, ws.headers(), sid, header(), ITEMS)
    proposal = ok(await client.post(PROPOSALS, json={"document_id": doc}, headers=ws.headers()))
    assert proposal["action"] == "create"
    assert [i for i in proposal["issues"] if i["severity"] == "error"] == []
    sb = ok(
        await client.post(
            f"{API}/customs-declarations", json=proposal["create"], headers=ws.headers()
        ),
        201,
    )
    assert (sb["number"], sb["declaration_date"]) == ("4821937", sb_date().isoformat())

    page = await get(client, f"{INCENTIVES}?shipment_id={sid}", ws.headers())
    claims = {c["programme_code"]: c for c in page["items"]}
    assert {"RODTEP", "DRAWBACK"} <= set(claims)
    for code, amount in (("RODTEP", "1234.5000"), ("DRAWBACK", "880.0000")):
        c = claims[code]
        assert (c["customs_declaration_id"], c["declaration_ref"]) == (sb["id"], sb["number"])
        assert c["declaration_date"] == sb_date().isoformat()
        assert (c["currency"], c["claimed_amount"]) == ("INR", amount)
        assert c["claimed_amount_source"] == "declaration"

    # A part payment: the shipment's realisation record stays open.
    p = await payment(client, ws, "6000.00")
    (record_id,) = (await allocate(client, ws, p["id"], inv["id"], "6000.00"))["realisation_ids"]
    records = (await get(client, f"{REALISATION}?invoice_id={inv['id']}", ws.headers()))["items"]
    rec = next(r for r in records if r["id"] == record_id)
    assert (rec["declaration_ref"], rec["declaration_date"], rec["customs_declaration_id"]) == (
        sb["number"],
        sb_date().isoformat(),
        sb["id"],
    )
