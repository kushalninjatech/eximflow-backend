"""#894 custom package types on a shipment's packing list (SHP-11, ADR 0092): a row in the
workspace's own package type, and a row filled from a product packing in that type."""

from __future__ import annotations

import uuid

import httpx
import pytest

from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import URL, add_line, booked, call, make_shipment

pytestmark = pytest.mark.asyncio

CRATE = {
    "code": "CRT-L",
    "name": "Large crate",
    "length_cm": "120",
    "width_cm": "80",
    "height_cm": "100",
    "tare_kg": "12.5",
}


async def add_crate(client: httpx.AsyncClient, ws: Workspace) -> None:
    await call(client, ws, "POST", "/api/v1/master-lists/package_types", CRATE, code=201)


async def test_ac7_packing_list_row_in_custom_type(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await add_crate(client, ws)
    w = await booked(client, ws)
    sid, line = w["id"], w["line"]
    row = {
        "shipment_line_id": line["id"],
        "package_from": 1,
        "package_to": 10,
        "package_type": "crt-l",
        "quantity_per_package": "500",
        "quantity_unit": "KGM",
        "net_weight_per_package": "500",
        "gross_weight_per_package": "512.5",
        "weight_unit": "KGM",
    }
    pl = await call(client, ws, "PUT", f"{URL}/{sid}/packing-list", {"packages": [row]})
    [saved] = pl["packages"]
    assert saved["package_type"] == "CRT-L"
    assert saved["gross_weight_kg"] == "5125.0000"
    again = await call(client, ws, "GET", f"{URL}/{sid}/packing-list")
    assert [p["package_type"] for p in again["packages"]] == ["CRT-L"]


async def test_ac7_packing_list_row_from_custom_packing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await add_crate(client, ws)
    tag = uuid.uuid4().hex[:6]
    product = await call(
        client,
        ws,
        "POST",
        "/api/v1/products",
        {"sku": f"RES-{tag}", "name": "Synthetic resin", "category": "chemicals", "unit": "KGM"},
        code=201,
    )
    crate = await call(
        client,
        ws,
        "POST",
        f"/api/v1/products/{product['id']}/packings",
        {
            "name": "Crate of 500 kg",
            "package_type": "CRT-L",
            "quantity_per_package": "500",
            "net_weight": "500",
            "is_default": True,
        },
        code=201,
    )
    assert (crate["tare_weight"], crate["gross_weight"]) == ("12.5000", "512.5000")
    s = await make_shipment(client, ws)
    sid = s["id"]
    line = await add_line(
        client,
        ws,
        sid,
        product_id=product["id"],
        quantity="5000",
        packages_count=10,
        package_type="CRT-L",
        net_weight="5000",
        gross_weight="5125",
    )
    assert line["package_type"] == "CRT-L"
    pl = await call(
        client,
        ws,
        "PUT",
        f"{URL}/{sid}/packing-list",
        {
            "packages": [
                {
                    "shipment_line_id": line["id"],
                    "package_from": 1,
                    "package_to": 10,
                    "product_packing_id": crate["id"],
                }
            ]
        },
    )
    [row] = pl["packages"]
    assert row["product_packing_id"] == crate["id"]
    assert row["package_type"] == "CRT-L"
    assert row["gross_weight_per_package"] == "512.5000"
    assert row["gross_weight_kg"] == "5125.0000"
    assert row["volume_m3"] == "9.6000"
