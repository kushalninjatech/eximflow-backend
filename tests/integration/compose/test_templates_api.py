"""Document templates per workspace (ADR 0052): CRUD, If-Match, validation before saving, and
templates used by generation."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.services.compose.agreement import extract_fields
from tests.integration.compose.support import GENERATED, TEMPLATES, generate, get, post, world
from tests.integration.conftest import Workspace


async def _builtin(client: httpx.AsyncClient, ws: Workspace, code: str) -> str:
    builtins = await get(client, ws, f"{TEMPLATES}/builtin")
    assert {b["document_type_code"] for b in builtins} >= {"PI", "CI", "PL", "SI", "VGM"}
    return str(next(b["source"] for b in builtins if b["document_type_code"] == code))


def _body(code: str, source: str, **kw: Any) -> dict[str, Any]:
    return {"document_type_code": code, "name": f"Our {code}", "source": source, **kw}


async def test_a_workspace_template_is_used_with_its_letterhead(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = (await _builtin(client, ws, "CI")).replace("{{ t.ci.heading }}", "TAX INVOICE")
    r = await client.post(
        TEMPLATES,
        json=_body(
            "CI",
            source,
            letterhead_lines=["Plot 12, GIDC", "exports@example.test"],
            is_default=True,
        ),
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    assert r.headers["ETag"] == 'W/"1"'
    template = r.json()
    w = await world(client, ws)
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["template_id"] == template["id"]
    assert gen["template_ref"] == f"tenant:{template['id']}@1"
    html = (await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())).text
    assert "TAX INVOICE" in html
    assert "Plot 12, GIDC" in html
    assert extract_fields(html)["invoice.amount"] == ["20,000.00"]
    listed = await get(client, ws, f"{TEMPLATES}?type=CI")
    assert [t["id"] for t in listed["items"]] == [template["id"]]


async def test_templates_are_validated_before_saving(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ci = await _builtin(client, ws, "CI")
    cases = [
        ("<p>{% if %}</p>", "syntax"),
        ("{{ ''.__class__.__mro__ }}", "security"),
        ("{{ not_a_value }}", "undefined"),
        ("{% include '/etc/passwd' %}", "error"),
        (ci.replace('m.f("invoice.amount", totals.amount)', "totals.amount ~ '0'"), "agreement"),
        (ci.replace('m.block("consignee.text", consignee.lines)', "''"), "agreement"),
    ]
    for source, kind in cases:
        r = await client.post(TEMPLATES, json=_body("CI", source), headers=ws.headers())
        assert r.status_code == 422, (kind, r.text)
        assert r.json()["details"]["kind"] in (kind, "error", "undefined"), r.text
    r = await client.post(TEMPLATES, json=_body("CI", "<p>{% if %}</p>"), headers=ws.headers())
    assert r.json()["details"]["line"] == 1
    agreement = await client.post(
        TEMPLATES,
        json=_body("CI", ci.replace('m.block("consignee.text", consignee.lines)', "''")),
        headers=ws.headers(),
    )
    assert "consignee.text" in agreement.json()["details"]["fields"]
    # A template for a type without shared-field rules only has to render.
    ok = await client.post(
        TEMPLATES, json=_body("VGM", "<p>{{ doc.number }}</p>"), headers=ws.headers()
    )
    assert ok.status_code == 201
    logo = await client.post(
        TEMPLATES,
        json=_body("SI", "<p>x</p>", logo_document_id=str(uuid.uuid4())),
        headers=ws.headers(),
    )
    assert logo.status_code == 422


async def test_preview_renders_against_synthetic_data(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    r = await client.post(
        f"{TEMPLATES}/preview",
        json={"document_type_code": "PL", "source": await _builtin(client, ws, "PL")},
        headers=ws.headers(),
    )
    assert r.status_code == 200
    assert extract_fields(r.text)["doc.number"] == ["PL-SAMPLE-0001"]
    assert "Content-Security-Policy" in r.headers


async def test_crud_with_if_match_and_defaults(client: httpx.AsyncClient, ws: Workspace) -> None:
    source = await _builtin(client, ws, "PL")
    first = await post(client, ws, TEMPLATES, _body("PL", source, is_default=True))
    dup = await client.post(TEMPLATES, json=_body("PL", source), headers=ws.headers())
    assert dup.status_code == 409
    second = await post(client, ws, TEMPLATES, _body("PL", source, variant="lc", is_default=True))
    assert (await get(client, ws, f"{TEMPLATES}/{first['id']}"))["is_default"] is False
    assert second["is_default"] is True

    url = f"{TEMPLATES}/{first['id']}"
    r = await client.patch(url, json={"name": "Renamed"}, headers=ws.headers())
    assert r.status_code == 428
    r = await client.patch(
        url, json={"name": "Renamed"}, headers={**ws.headers(), "If-Match": 'W/"9"'}
    )
    assert r.status_code == 412
    r = await client.patch(
        url,
        json={"name": "Renamed", "source": source.replace("{{ t.pl.heading }}", "PACKING SPEC")},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2
    assert r.headers["ETag"] == 'W/"2"'
    bad = await client.patch(
        url, json={"source": "{{ nope }}"}, headers={**ws.headers(), "If-Match": 'W/"2"'}
    )
    assert bad.status_code == 422
    r = await client.patch(
        url, json={"is_default": True}, headers={**ws.headers(), "If-Match": 'W/"2"'}
    )
    assert r.json()["is_default"] is True
    assert (await get(client, ws, f"{TEMPLATES}/{second['id']}"))["is_default"] is False

    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    r = await client.delete(url, headers={**ws.headers(), "If-Match": 'W/"3"'})
    assert r.status_code == 204
    assert (await client.get(url, headers=ws.headers())).status_code == 404
    # The key is free again once deleted.
    assert (
        await client.post(TEMPLATES, json=_body("PL", source), headers=ws.headers())
    ).status_code == 201


async def test_explicit_templates_must_fit(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    vgm = await post(client, ws, TEMPLATES, _body("VGM", "<p>{{ doc.number }}</p>"))
    sid = w.shipment["id"]
    r = await client.post(
        "/api/v1/documents/generate",
        json={"type": "CI", "shipment_id": sid, "template_id": vgm["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 422
    r = await client.patch(
        f"{TEMPLATES}/{vgm['id']}",
        json={"is_active": False},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200
    r = await client.post(
        "/api/v1/documents/generate",
        json={"type": "VGM", "shipment_id": sid, "template_id": vgm["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 409
    # Inactive templates aren't picked automatically either: the built-in is used.
    gen = await generate(client, ws, "VGM", shipment_id=sid)
    assert gen["template_ref"].startswith("builtin:VGM")


async def test_templates_are_isolated_between_workspaces(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    t = await post(client, ws, TEMPLATES, _body("VGM", "<p>{{ doc.number }}</p>"))
    r = await client.get(f"{TEMPLATES}/{t['id']}", headers=other_ws.headers())
    assert r.status_code == 404
    assert (await get(client, other_ws, TEMPLATES))["items"] == []
