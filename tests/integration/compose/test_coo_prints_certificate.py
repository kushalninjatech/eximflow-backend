"""The certificate-of-origin data sheet (COO) prints the shipment's latest certificate of origin
that isn't cancelled (#317, ADR 0359; PRN-12)."""

from __future__ import annotations

import html as html_lib
from typing import Any

import httpx
import pytest

from app.packs import origin
from app.packs.origin import GLOBAL_PACK, no_origin_forms
from tests.integration.compose.support import GENERATED, generate, party, post, world
from tests.integration.conftest import Workspace

SHIPMENTS = "/api/v1/shipments"
SECTION = "6. Certificate applied for"


@pytest.fixture(autouse=True)
def _no_pack_lists_forms(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every pack lists no forms (the `_global` default), so the synthetic form codes below are
    accepted; country packs register their real forms as E07 lands them."""
    monkeypatch.setattr(origin, "_PROVIDERS", {GLOBAL_PACK: no_origin_forms})


async def html_of(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> str:
    r = await client.get(f"{GENERATED}/{generated_id}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return html_lib.unescape(r.text)


async def transition(
    client: httpx.AsyncClient, ws: Workspace, url: str, cert: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(
        f"{url}/{cert['id']}/transitions",
        json=body,
        headers={**ws.headers(), "If-Match": f'W/"{cert["version"]}"'},
    )
    assert r.status_code == 200, r.text
    return dict(r.json())


async def test_ac6_coo_prints(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    url = f"{SHIPMENTS}/{sid}/origin-certificates"

    # Without a certificate the data sheet has no certificate section.
    plain = await html_of(client, ws, (await generate(client, ws, "COO", shipment_id=sid))["id"])
    assert SECTION not in plain

    chamber = await party(
        client, ws, "Synthetic Export Promotion Council", ["certifying_body"], "IN"
    )
    cert = await post(
        client,
        ws,
        url,
        {
            "kind": "preferential",
            "form_code": "SYN-PREF-1",
            "form_name": "Synthetic preferential certificate",
            "agreement_code": "SYN-FTA",
            "issuing_body_party_id": chamber,
            "lines": [{"shipment_line_id": w.lines[0]["id"], "origin_criterion": "WO"}],
        },
    )
    applied = await transition(
        client,
        ws,
        url,
        cert,
        {"to": "applied", "applied_on": "2026-12-01", "application_ref": "APP-SYN-0042"},
    )
    await transition(
        client,
        ws,
        url,
        applied,
        {"to": "issued", "certificate_no": "SYN-CERT-7781", "issued_on": "2026-12-03"},
    )
    # A later certificate that was cancelled is not the one printed.
    later = await post(
        client,
        ws,
        url,
        {
            "kind": "non_preferential",
            "form_code": "CANCELLED-FORM",
            "form_name": "Withdrawn application",
            "lines": [{"shipment_line_id": w.lines[0]["id"]}],
        },
    )
    await transition(client, ws, url, later, {"to": "cancelled", "reason": "Duplicate"})

    gen = await generate(client, ws, "COO", shipment_id=sid)
    html = await html_of(client, ws, gen["id"])
    for needle in (
        SECTION,
        "<th>Kind</th><td>Preferential</td>",
        "<th>Status</th><td>Issued</td>",
        "Synthetic preferential certificate (SYN-PREF-1)",
        "<th>Trade agreement</th><td>SYN-FTA</td>",
        "<th>Issuing body</th><td>Synthetic Export Promotion Council</td>",
        "IN → DE",
        "<th>Application reference</th><td>APP-SYN-0042</td>",
        "<th>Applied on</th><td>2026-12-01</td>",
        "<th>Certificate no.</th><td>SYN-CERT-7781</td>",
        "<th>Issued on</th><td>2026-12-03</td>",
        "<th>Origin criterion</th>",
        f"<td>{w.lines[0]['line_no']}</td><td>Acetone 99.5% min, 160 kg drums</td>",
        "<td>IN</td><td>WO</td>",
    ):
        assert needle in html, needle
    assert "CANCELLED-FORM" not in html
    # The rest of the data sheet is still printed from the shipment.
    assert "CERTIFICATE OF ORIGIN" in html


async def test_a_non_preferential_certificate_prints_no_criterion_column(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    await post(
        client,
        ws,
        f"{SHIPMENTS}/{sid}/origin-certificates",
        {
            "kind": "non_preferential",
            "form_code": "chamber_coo",
            "form_name": "Certificate of Origin (chamber of commerce)",
            "lines": [{"shipment_line_id": w.lines[0]["id"]}],
        },
    )
    html = await html_of(client, ws, (await generate(client, ws, "COO", shipment_id=sid))["id"])
    assert "<th>Kind</th><td>Non-preferential</td>" in html
    assert "<th>Status</th><td>Draft</td>" in html
    assert "Certificate of Origin (chamber of commerce) (chamber_coo)" in html
    assert "Origin criterion" not in html
