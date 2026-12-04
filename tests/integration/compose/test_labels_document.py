"""Package labels as a generated document (LABELS, PRN-19, ADR 0360, #324)."""

from __future__ import annotations

import os
import re
import uuid
from typing import Any

import httpx
import pypdfium2 as pdfium
import pytest

from app.clients.pdf.weasyprint import WeasyPrintRenderer, weasyprint_available
from tests.integration.compose.support import GEN, generate, post, world
from tests.integration.conftest import Workspace

API = "/api/v1"
LABELLING = 'Print <b>"FRAGILE"</b> in red & {{ 7*7 }}'


async def dg_line(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    tag = uuid.uuid4().hex[:6]
    product = await post(
        client,
        ws,
        f"{API}/products",
        {"sku": f"EA-{tag}", "name": f"Ethyl acetate {tag}", "unit": "KGM"},
    )
    r = await client.put(
        f"{API}/products/{product['id']}/dangerous-goods",
        json={"un_number": "1173", "proper_shipping_name": "ETHYL ACETATE", "imdg_class": "3"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    return await post(
        client,
        ws,
        f"{API}/shipments/{sid}/lines",
        {
            "product_id": product["id"],
            "description": "Ethyl acetate",
            "quantity": "1800",
            "quantity_unit": "KGM",
            "packages_count": 10,
            "package_type": "DR",
            "value_amount": "2000.00",
            "value_currency": "USD",
        },
    )


async def save_packing_list(
    client: httpx.AsyncClient, ws: Workspace, sid: str, first: dict[str, Any], dg: dict[str, Any]
) -> None:
    def row(line: dict[str, Any], a: int, b: int, pallet: str, batch: str) -> dict[str, Any]:
        return {
            "shipment_line_id": line["id"],
            "package_from": a,
            "package_to": b,
            "package_type": "DR",
            "pallet_no": pallet,
            "batch": batch,
            "net_weight_per_package": "180",
            "gross_weight_per_package": "200",
            "weight_unit": "KGM",
        }

    saved = await client.put(
        f"{API}/shipments/{sid}/packing-list",
        json={
            "packages": [
                row(first, 1, 10, "P1", "B-1"),
                row(first, 11, 20, "P2", "B-1"),
                row(dg, 21, 30, "P3", "B-2611"),
            ]
        },
        headers=ws.headers(),
    )
    assert saved.status_code == 200, saved.text


async def html_of(client: httpx.AsyncClient, ws: Workspace, gen: dict[str, Any]) -> str:
    r = await client.get(f"{API}/generated-documents/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.text


async def labelled_world(client: httpx.AsyncClient, ws: Workspace) -> tuple[Any, str]:
    w = await world(client, ws)
    sid = w.shipment["id"]
    dg = await dg_line(client, ws, sid)
    await save_packing_list(client, ws, sid, w.lines[0], dg)
    return w, sid


async def test_ac1_one_label_per_package(client: httpx.AsyncClient, ws: Workspace) -> None:
    w, sid = await labelled_world(client, ws)
    await post(
        client,
        ws,
        f"{API}/parties/{w.customer}/document-requirements",
        {"document_type_code": "LABELS", "labelling": LABELLING},
    )
    gen = await generate(client, ws, "LABELS", shipment_id=sid)
    assert gen["doc_number"].startswith("LBL-")
    page = await html_of(client, ws, gen)
    numbers = re.findall(r'class="no">(\d+ / \d+)<', page)
    assert numbers == [f"{n} / 30" for n in range(1, 31)]  # exactly 1..30, in order
    assert page.count('class="label"') == 30
    assert "Batch B-2611" in page
    assert "RSC/HAM/1-100" in page  # the line's marks
    assert "N 180.0 KG / G 200.0 KG" in page
    assert "Rhein &lt;Synthetic&gt; Chemie" in page  # the consignee, escaped
    assert "DEHAM" in page or "Hamburg" in page
    assert page.count("UN1173 ETHYL ACETATE CLASS 3") == 10  # labels 21-30 only


async def test_ac2_per_pallet(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, sid = await labelled_world(client, ws)
    gen = await generate(
        client, ws, "LABELS", shipment_id=sid, options={"per": "pallet", "labels_per_page": 8}
    )
    page = await html_of(client, ws, gen)
    assert page.count('class="label"') == 3
    for text in ("Pallet P1 &middot; Packages 1-10", "Packages 11-20", "Packages 21-30"):
        assert text in page
    assert page.count("UN1173 ETHYL ACETATE CLASS 3") == 1


async def test_ac3_pagination_and_sizes(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, sid = await labelled_world(client, ws)
    four = await html_of(
        client,
        ws,
        await generate(client, ws, "LABELS", shipment_id=sid, options={"labels_per_page": 4}),
    )
    assert four.count('class="sheet"') == 8  # ceil(30 / 4)
    assert "size: A4" in four
    thermal = await html_of(
        client,
        ws,
        await generate(
            client,
            ws,
            "LABELS",
            shipment_id=sid,
            options={"page_size": "100x150mm", "package_range": "1-5"},
        ),
    )
    assert thermal.count('class="sheet"') == 5
    assert "size: 100mm 150mm" in thermal


async def test_preview_takes_the_label_options(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, sid = await labelled_world(client, ws)
    body = {
        "type": "LABELS",
        "shipment_id": sid,
        "options": {"per": "pallet", "page_size": "100x150mm"},
    }
    r = await client.post(f"{GEN}/preview", json=body, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.text.count('class="label"') == 3
    assert "size: 100mm 150mm" in r.text
    other = await client.post(
        f"{GEN}/preview",
        json={"type": "PL", "shipment_id": sid, "options": {"per": "pallet"}},
        headers=ws.headers(),
    )
    assert other.status_code == 422, other.text
    assert other.json()["details"]["code"] == "options_not_supported"


async def test_ac3_the_pdf_has_the_pages_and_size(client: httpx.AsyncClient, ws: Workspace) -> None:
    """The real PDF of the generated labels: 8 A4 pages of 4, then one 100 x 150 mm page each."""
    if not weasyprint_available():
        if os.environ.get("EXIMFLOW_REQUIRE_DOCKER") == "1":
            pytest.fail("WeasyPrint is required here but its libraries can't load")
        pytest.skip("WeasyPrint needs Pango")
    _, sid = await labelled_world(client, ws)

    async def pages(options: dict[str, Any]) -> list[tuple[float, float]]:
        gen = await generate(client, ws, "LABELS", shipment_id=sid, options=options)
        out = await WeasyPrintRenderer().render(await html_of(client, ws, gen))
        doc = pdfium.PdfDocument(out.data)
        try:
            return [doc[i].get_size() for i in range(len(doc))]
        finally:
            doc.close()

    a4 = await pages({"labels_per_page": 4})
    assert len(a4) == 8
    assert all(abs(w - 595) < 3 and abs(h - 842) < 3 for w, h in a4)
    thermal = await pages({"page_size": "100x150mm", "package_range": "1-5"})
    assert len(thermal) == 5
    assert all(abs(w - 283.5) < 3 and abs(h - 425.2) < 3 for w, h in thermal)


async def test_ac4_buyer_labelling_escaped(client: httpx.AsyncClient, ws: Workspace) -> None:
    w, sid = await labelled_world(client, ws)
    await post(
        client,
        ws,
        f"{API}/parties/{w.customer}/document-requirements",
        {"document_type_code": "LABELS", "labelling": LABELLING},
    )
    page = await html_of(client, ws, await generate(client, ws, "LABELS", shipment_id=sid))
    escaped = "Print &lt;b&gt;&#34;FRAGILE&#34;&lt;/b&gt; in red &amp; {{ 7*7 }}"
    assert page.count(escaped) == 30
    assert "<b>" not in page.split("<body>")[1]


async def test_ac5_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    refused = await client.post(
        GEN, json={"type": "LABELS", "shipment_id": sid}, headers=ws.headers()
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["details"]["code"] == "no_packing_list"

    dg = await dg_line(client, ws, sid)
    await save_packing_list(client, ws, sid, w.lines[0], dg)

    async def refuse(body: dict[str, Any], code: int = 422) -> dict[str, Any]:
        r = await client.post(GEN, json=body, headers=ws.headers())
        assert r.status_code == code, r.text
        out: dict[str, Any] = r.json()
        return out

    bad = await refuse({"type": "LABELS", "shipment_id": sid, "options": {"package_range": "9-3"}})
    assert bad["details"]["code"] == "package_range_invalid"
    long_range = await refuse(
        {"type": "LABELS", "shipment_id": sid, "options": {"package_range": ",".join(["1"] * 101)}}
    )
    assert long_range["details"]["code"] == "package_range_invalid"
    partial = await refuse(
        {"type": "LABELS", "shipment_id": sid, "options": {"package_range": "1-5,40-50"}}
    )
    assert partial["details"]["code"] == "package_range_invalid"
    beyond = await refuse(
        {"type": "LABELS", "shipment_id": sid, "options": {"package_range": "40-50"}}
    )
    assert beyond["details"]["code"] == "package_range_invalid"
    other = await refuse({"type": "PL", "shipment_id": sid, "options": {"per": "package"}})
    assert other["details"]["code"] == "options_not_supported"
    await refuse({"type": "LABELS", "shipment_id": sid, "options": {"colour": "red"}})
    await refuse({"type": "LABELS", "shipment_id": sid, "options": {"labels_per_page": 5}})

    big = await client.put(
        f"{API}/shipments/{sid}/packing-list",
        json={
            "packages": [
                {
                    "shipment_line_id": w.lines[0]["id"],
                    "package_from": 1,
                    "package_to": 2001,
                    "package_type": "CT",
                }
            ]
        },
        headers=ws.headers(),
    )
    assert big.status_code == 200, big.text
    many = await refuse({"type": "LABELS", "shipment_id": sid})
    assert many["details"]["code"] == "labels_too_many"
    ranged = await generate(
        client, ws, "LABELS", shipment_id=sid, options={"package_range": "1-2000"}
    )
    assert ranged["document_type_code"] == "LABELS"


async def test_ac6_tenant(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    _, sid = await labelled_world(client, ws)
    r = await client.post(
        GEN, json={"type": "LABELS", "shipment_id": sid}, headers=other_ws.headers()
    )
    assert r.status_code == 404, r.text
    gen = await generate(client, ws, "LABELS", shipment_id=sid)
    r = await client.get(f"{API}/generated-documents/{gen['id']}", headers=other_ws.headers())
    assert r.status_code == 404
