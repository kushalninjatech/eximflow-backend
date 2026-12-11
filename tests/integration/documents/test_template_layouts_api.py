"""Template layouts stored as validated data (#333), through the real API."""

from __future__ import annotations

from typing import Any

import httpx

from tests.integration.conftest import Workspace

TEMPLATES = "/api/v1/document-templates"


def if_match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


def full_layout(title: str = "COMMERCIAL INVOICE", **meta_label: str) -> dict[str, Any]:
    def on(*pairs: tuple[str, str]) -> list[dict[str, Any]]:
        return [{"key": k, "label": label, "on": True} for k, label in pairs]

    return {
        "version": 1,
        "page": {"size": "A4", "margins_mm": 15},
        "blocks": [
            {"id": "b1", "kind": "letterhead"},
            {"id": "b2", "kind": "title", "align": "center", "options": {"text": title}},
            {
                "id": "b3",
                "kind": "meta",
                "items": on(
                    ("doc.number", meta_label.get("number", "Invoice no.")), ("doc.date", "Date")
                ),
            },
            {
                "id": "b4",
                "kind": "parties",
                "items": on(
                    ("seller", "Seller"),
                    ("buyer", "Buyer"),
                    ("consignee", "Consignee"),
                    ("notify", "Notify"),
                ),
            },
            {"id": "b10", "kind": "goods", "options": {"heading": "Goods"}},
            {
                "id": "b11",
                "kind": "references",
                "items": on(("lc.number", "Credit no.")),
            },
            {
                "id": "b5",
                "kind": "route",
                "items": on(("transport.pol", "Loading"), ("transport.pod", "Discharge")),
            },
            {
                "id": "b6",
                "kind": "lines",
                "items": on(
                    ("line.description", "Description"),
                    ("line.hs_code", "HS code"),
                    ("line.quantity", "Qty"),
                    ("line.unit_price", "Price"),
                    ("line.amount", "Amount"),
                ),
            },
            {"id": "b7", "kind": "totals", "items": on(("totals.amount", "Total"))},
            {"id": "b8", "kind": "terms", "items": on(("terms.incoterm", "Delivery"))},
            {"id": "b9", "kind": "signature"},
        ],
    }


async def create(client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]) -> httpx.Response:
    base = {"document_type_code": "CI", "name": "Designer CI"}
    return await client.post(TEMPLATES, json=base | body, headers=ws.headers())


async def test_ac1_create_stores_layout_and_generates_source(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await create(client, ws, {"layout": full_layout()})
    assert r.status_code == 201, r.text
    got = r.json()
    assert got["source_generated"] is True
    assert got["layout_version"] == 1
    assert got["layout"]["blocks"][1]["options"]["text"] == "COMMERCIAL INVOICE"
    assert 'data-block="b6"' in got["source"]
    # The stored template reads back the same, and previews on sample data.
    again = await client.get(f"{TEMPLATES}/{got['id']}", headers=ws.headers())
    assert again.json()["layout"] == got["layout"]
    pv = await client.post(
        f"{TEMPLATES}/preview",
        json={"document_type_code": "CI", "layout": full_layout()},
        headers=ws.headers(),
    )
    assert pv.status_code == 200, pv.text
    assert "COMMERCIAL INVOICE" in pv.text
    assert "Invoice no." in pv.text


async def test_ac2_unknown_key_and_layout_with_source(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    bad = full_layout()
    bad["blocks"][2]["items"].append({"key": "doc.secret", "label": "x", "on": True})
    r = await create(client, ws, {"layout": bad})
    assert r.status_code == 422, r.text
    assert "doc.secret" in r.text
    assert "layout_key_unknown" in r.text
    r = await create(client, ws, {"layout": full_layout(), "source": "<p>x</p>"})
    assert r.status_code == 422, r.text
    assert "layout_and_source" in r.text
    dup = full_layout()
    dup["blocks"].append({"id": "b2", "kind": "note"})
    r = await create(client, ws, {"layout": dup})
    assert r.status_code == 422
    assert "layout_invalid" in r.text
    r = await create(client, ws, {})
    assert r.status_code == 422


async def test_ac3_labels_are_escaped(client: httpx.AsyncClient, ws: Workspace) -> None:
    lay = full_layout(number="<img src=x onerror=alert(1)>")
    r = await create(client, ws, {"layout": lay})
    assert r.status_code == 201, r.text
    assert "<img src=x" not in r.json()["source"]
    pv = await client.post(
        f"{TEMPLATES}/preview",
        json={"document_type_code": "CI", "layout": lay},
        headers=ws.headers(),
    )
    assert pv.status_code == 200
    assert "<img src=x" not in pv.text
    assert "&lt;img src=x" in pv.text


async def test_ac4_layout_schema(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(f"{TEMPLATES}/layout-schema", headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert "en" in body["languages"]
    kinds = {b["kind"] for b in body["blocks"]}
    assert {"letterhead", "lines", "totals", "signature", "footer"} <= kinds
    lines = next(b for b in body["blocks"] if b["kind"] == "lines")
    keys = {i["key"] for i in lines["items"]}
    assert "line.hs_code" in keys
    assert all(set(i["default_labels"]) == set(body["languages"]) for i in lines["items"])


async def test_ac5_hand_written_templates_are_unchanged_and_updates_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        TEMPLATES,
        json={"document_type_code": "VGM", "name": "Hand", "source": "<p>x</p>"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    hand = r.json()
    assert hand["layout"] is None
    assert hand["source_generated"] is False
    # A layout template: a new layout regenerates the source and bumps the version.
    made = (await create(client, ws, {"layout": full_layout()})).json()
    new = full_layout("TAX INVOICE")
    r = await client.patch(
        f"{TEMPLATES}/{made['id']}",
        json={"layout": new},
        headers=ws.headers() | if_match(made["version"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == made["version"] + 1
    assert "TAX INVOICE" in r.json()["source"]
    # A stale ETag is still refused.
    r = await client.patch(
        f"{TEMPLATES}/{made['id']}",
        json={"layout": new},
        headers=ws.headers() | if_match(made["version"]),
    )
    assert r.status_code == 412
    # Both on update is refused.
    got = (await client.get(f"{TEMPLATES}/{made['id']}", headers=ws.headers())).json()
    both = await client.patch(
        f"{TEMPLATES}/{made['id']}",
        json={"layout": new, "source": "<p>x</p>"},
        headers=ws.headers() | if_match(got["version"]),
    )
    assert both.status_code == 422
    assert "layout_and_source" in both.text
    # A hand-written source drops the layout. It must still print the values the
    # agreement check needs, so edit the generated source rather than replace it.
    cur = (await client.get(f"{TEMPLATES}/{made['id']}", headers=ws.headers())).json()
    edited = cur["source"] + "<p>y</p>"
    raw = await client.patch(
        f"{TEMPLATES}/{made['id']}",
        json={"source": edited},
        headers=ws.headers() | if_match(cur["version"]),
    )
    assert raw.status_code == 200, raw.text
    for body in (
        raw.json(),
        (await client.get(f"{TEMPLATES}/{made['id']}", headers=ws.headers())).json(),
    ):
        assert body["source"] == edited
        assert body["layout"] is None
        assert body["layout_version"] is None
        assert body["source_generated"] is False
    # A hand-written template stays hand-written.
    hand_edit = await client.patch(
        f"{TEMPLATES}/{hand['id']}",
        json={"source": "<p>z</p>"},
        headers=ws.headers() | if_match(hand["version"]),
    )
    assert hand_edit.status_code == 200
    assert hand_edit.json()["layout"] is None


async def test_null_layout_keeps_the_source_and_clears_the_layout(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = (await create(client, ws, {"layout": full_layout()})).json()
    r = await client.patch(
        f"{TEMPLATES}/{made['id']}",
        json={"layout": None},
        headers=ws.headers() | if_match(made["version"]),
    )
    assert r.status_code == 200, r.text
    for body in (
        r.json(),
        (await client.get(f"{TEMPLATES}/{made['id']}", headers=ws.headers())).json(),
    ):
        assert body["source"] == made["source"]
        assert body["layout"] is None
        assert body["layout_version"] is None
        assert body["source_generated"] is False
