"""The container load plan as a generated document (CLP, SHP-03e, ADR 0356)."""

from __future__ import annotations

import httpx

from tests.integration.compose.support import generate, world
from tests.integration.conftest import Workspace

API = "/api/v1"


async def test_ac5_clp_document(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    [container] = w.containers
    line = w.lines[0]

    # No packing list yet: only CLP generation refuses (the endpoint shows empty containers).
    refused = await client.post(
        f"{API}/documents/generate",
        json={"type": "CLP", "shipment_id": sid},
        headers=ws.headers(),
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["details"]["code"] == "no_packing_list"

    saved = await client.put(
        f"{API}/shipments/{sid}/packing-list",
        json={
            "packages": [
                {
                    "shipment_line_id": line["id"],
                    "container_id": container["id"],
                    "package_from": 1,
                    "package_to": 90,
                    "package_type": "DR",
                    "gross_weight_per_package": "300",
                    "weight_unit": "KGM",
                    "length": "60",
                    "width": "60",
                    "height": "90",
                    "dimension_unit": "CMT",
                },
                {
                    "shipment_line_id": line["id"],
                    "container_id": None,
                    "package_from": 91,
                    "package_to": 100,
                    "package_type": "DR",
                },
            ]
        },
        headers=ws.headers(),
    )
    assert saved.status_code == 200, saved.text

    gen = await generate(client, ws, "CLP", shipment_id=sid)
    assert gen["doc_number"].startswith("CLP/")
    r = await client.get(f"{API}/generated-documents/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    page = r.text
    assert "CONTAINER LOAD PLAN" in page
    assert container["container_number"] in page
    assert "22G1" in page
    assert line["description"] in page
    assert "27000" in page  # 90 drums x 300 kg
    assert "28300" in page  # the typical 20 ft payload
    assert '<td class="num">29.16</td><td class="num">33.2</td>' in page  # 90 x 0.6 x 0.6 x 0.9 m3
    assert '<td class="num">87.8</td>' in page  # 29.16 of 33.2 m3
    # 27,000 of 28,300 kg is over 95 %: the container's own warning is on the page.
    assert "within 5% of the 28300.00 kg payload" in page
    assert "10 packages not in a container" in page
    assert "Capacities are typical" in page
