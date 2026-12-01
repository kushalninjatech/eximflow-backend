"""C1 products and pricing, accepted end to end over HTTP with AI switched off (SCOPE_OF_WORK §8,
ADRs 0082-0084), synthetic data only:

a product with an India classification, units and two packings -> a general and a buyer-specific
price list with quantity breaks -> the lookup prices the right list for buyer, date and quantity
(and the general list for another buyer) -> the general list is cloned into EUR and bulk-updated
-> once a quotation exists, the product's price history shows it. Another workspace sees none of
it.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.conftest import Workspace
from tests.integration.orders_support import line as quotation_line
from tests.integration.orders_support import sent_quotation
from tests.integration.products.support import (
    API,
    LISTS,
    PRODUCTS,
    line,
    lookup,
    match,
    ok,
    packing,
    party,
    price_list,
    product,
    save_lines,
)

pytestmark = pytest.mark.asyncio


async def test_products_and_pricing_by_hand_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, owner_engine: AsyncEngine
) -> None:
    h = ws.headers()
    # AI off for the whole workspace: everything below is the manual path.
    features = await ok(
        await client.put(f"{API}/ai/features/all", json={"enabled": False}, headers=h)
    )
    assert all(not f["enabled"] for f in features["features"])

    # 1. Product master with an IN classification, units and two packings.
    acetone = await product(
        client, ws, sku=f"ACE-{uuid.uuid4().hex[:6]}", cas_number="67-64-1",
        customs_description="Acetone (propan-2-one), industrial", grade="99.5% min",
    )  # fmt: skip
    pid = acetone["id"]
    codes = await ok(
        await client.put(
            f"{PRODUCTS}/{pid}/classifications/IN", json={"export_code": "2914.11.00"}, headers=h
        ),
        201,
    )
    assert (codes["export_tariff"]["code"], codes["export_policy"]["policy"]) == (
        "29141100",
        "free",
    )
    assert codes["incentive_rates"][0]["programme"] == "RODTEP"
    units = await ok(
        await client.put(
            f"{PRODUCTS}/{pid}/units",
            json={"conversions": [{"unit": "TNE"}, {"unit": "XDR", "factor": "160"}]},
            headers={**h, **match(acetone["version"])},
        )
    )
    assert [c["unit"] for c in units["conversions"]] == ["TNE", "XDR"]
    drum = await packing(client, ws, pid)
    ibc = await packing(
        client, ws, pid, name="1000 L IBC", package_type="WA", quantity_per_package="800",
        net_weight="800", tare_weight="60", length="120", width="100", height="116",
        packages_per_pallet=None, container_fill=[{"container_type": "22G1", "packages": 20}],
    )  # fmt: skip
    assert (drum["is_default"], ibc["is_default"], ibc["gross_weight"]) == (True, False, "860.0000")

    # 2. A general list and a buyer-specific list, both with quantity breaks.
    rhein = await party(client, ws, country="DE", legal_name="Rhein Chemie Synthetic GmbH")
    busan = await party(client, ws, country="KR", legal_name="Busan Synthetic Co")
    general = await price_list(client, ws, name="General FOB 2026")
    general = await save_lines(
        client, ws, general,
        [line(pid, "1.3000", moq="320", breaks=[
            {"min_quantity": "3200", "unit_price": "1.2500"},
            {"min_quantity": "16000", "unit_price": "1.2000"},
        ])],
        activate=True,
    )  # fmt: skip
    special = await price_list(
        client, ws, name="Rhein 2026", buyer_ids=[rhein["id"]], valid_from="2026-03-01"
    )
    await save_lines(
        client, ws, special,
        [line(pid, "1.2600", breaks=[{"min_quantity": "12800", "unit_price": "1.1500"}]),
         line(pid, "205.0000", packing_id=drum["id"], unit="XDR")],
        activate=True,
    )  # fmt: skip

    # 3. The lookup: buyer list for Rhein (break by quantity and date), general for Busan.
    got = await lookup(
        client, ws, product=pid, buyer=rhein["id"], date="2026-06-15", qty="16", unit="TNE"
    )
    m = got["match"]
    assert (m["price_list_ref"], m["scope"], m["unit_price"], m["break_min_quantity"]) == (
        special["ref"], "buyer", "1.1500", "12800.0000",
    )  # fmt: skip
    assert m["unit_price_per_asked_unit"] == "1150.0000"
    small = await lookup(client, ws, product=pid, buyer=rhein["id"], date="2026-06-15", qty="1000")
    assert (small["match"]["price_list_ref"], small["match"]["unit_price"]) == (
        special["ref"],
        "1.2600",
    )
    before_start = await lookup(
        client, ws, product=pid, buyer=rhein["id"], date="2026-02-01", qty="4000"
    )
    assert (before_start["match"]["scope"], before_start["match"]["unit_price"]) == (
        "general",
        "1.2500",
    )
    drums = await lookup(
        client,
        ws,
        product=pid,
        buyer=rhein["id"],
        date="2026-06-15",
        qty="20",
        unit="XDR",
        packing=drum["id"],
    )
    assert (drums["match"]["unit"], drums["match"]["unit_price"]) == ("XDR", "205.0000")
    other = await lookup(client, ws, product=pid, buyer=busan["id"], date="2026-06-15", qty="20000")
    assert (other["match"]["price_list_ref"], other["match"]["unit_price"]) == (
        general["ref"],
        "1.2000",
    )
    assert {c["outcome"] for c in other["candidates"]} == {"matched", "buyer_not_covered"}

    # 4. Clone the general list into EUR, then raise it 3% rounded to 0.01.
    clone = await ok(
        await client.post(
            f"{LISTS}/{general['id']}/clone",
            json={"name": "General FOB 2026 EUR", "currency": "EUR", "exchange_rate": "0.92"},
            headers={**h, "Idempotency-Key": f"clone-{uuid.uuid4().hex}"},
        ),
        201,
    )
    assert [x["unit_price"] for x in clone["lines"]] == ["1.1960"]
    bumped = await ok(
        await client.post(
            f"{LISTS}/{clone['id']}/bulk-update",
            json={"method": "percent", "value": "3", "rounding": {"step": "0.01"}},
            headers={**h, **match(clone["version"])},
        )
    )
    assert [c["new_price"] for c in bumped["changes"]] == ["1.2300", "1.1800", "1.1400"]
    eur = await lookup(
        client, ws, product=pid, buyer=busan["id"], date="2026-06-15", qty="500", currency="EUR"
    )
    assert eur["found"] is False  # the clone is still a draft
    activated = await ok(
        await client.patch(
            f"{LISTS}/{clone['id']}", json={"status": "active"},
            headers={**h, **match(bumped["price_list"]["version"])},
        )
    )  # fmt: skip
    assert activated["status"] == "active"
    eur = await lookup(
        client, ws, product=pid, buyer=busan["id"], date="2026-06-15", qty="500", currency="EUR"
    )
    assert (eur["match"]["currency"], eur["match"]["unit_price"]) == ("EUR", "1.2300")

    # 5. A quotation at the looked-up price shows in the product's price history.
    assert (await ok(await client.get(f"{PRODUCTS}/{pid}/price-history", headers=h)))["items"] == []
    quote = await sent_quotation(
        client, ws, rhein["id"], [quotation_line(pid, "16000", m["unit_price"])]
    )
    history = await ok(await client.get(f"{PRODUCTS}/{pid}/price-history", headers=h))
    (entry,) = history["items"]
    assert (entry["kind"], entry["ref"], entry["buyer_id"], entry["unit_price"]) == (
        "quotation", quote["ref"], rhein["id"], "1.1500",
    )  # fmt: skip
    (summary,) = history["buyers"]
    assert (summary["buyer_name"], summary["last_price"]) == (
        "Rhein Chemie Synthetic GmbH",
        "1.1500",
    )

    # 6. Another workspace sees none of it; with AI off no model ran for this workspace.
    other_h = other_ws.headers()
    assert (await client.get(f"{PRODUCTS}/{pid}", headers=other_h)).status_code == 404
    assert (await client.get(f"{LISTS}/{general['id']}", headers=other_h)).status_code == 404
    assert (await ok(await client.get(LISTS, headers=other_h)))["items"] == []
    async with owner_engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ws.tenant_id)}
        )
        runs = (await conn.execute(text("SELECT count(*) FROM ai_runs"))).scalar_one()
    assert runs == 0
