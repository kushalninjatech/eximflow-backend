"""The CoO of a preferential certificate prints in its form's own layout (#686, ADR 0713 "Draft
print and criteria"; DOC-14, PRN-12), generated, checked and frozen on issue like every compose
document. A test provider for India's pack on the synthetic agreement; never India's real forms."""

from __future__ import annotations

import html as html_lib
import re
from typing import Any

import httpx

from app.packs.origin import OriginFormSpec, OriginKind
from tests.integration.compose.support import GENERATED, generate, post
from tests.integration.conftest import Workspace
from tests.integration.documents import test_origin_criteria as criteria
from tests.integration.documents.test_origin_criteria import (
    DECLARATION,
    FORM_CODE,
    Methanol,
    form_spec,
    methanol_world,
    worksheet,
)
from tests.integration.origin.conftest import if_match, ok

API = "/api/v1"
DRAFT_NOTICE = "Draft \u2013 not valid until certified by the issuing authority"
SECTION = "6. Certificate applied for"

# The fixtures of the criteria tests: the synthetic agreement, the frozen clock, the test provider.
app = criteria.app
frozen = criteria.frozen
forms = criteria.forms


async def html_of(client: httpx.AsyncClient, ws: Workspace, generated_id: str) -> str:
    r = await client.get(f"{GENERATED}/{generated_id}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return html_lib.unescape(r.text)


async def certificate(
    client: httpx.AsyncClient, ws: Workspace, m: Methanol, lines: list[dict[str, Any]], **kw: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": "preferential",
        "form_code": FORM_CODE,
        "form_name": "x",
        "agreement_code": "SYNTH-FTA",
        "lines": lines,
        **kw,
    }
    return await post(client, ws, m.url, body)


# ------------------------------------------------------------------ AC1


async def test_coo_prints_the_forms_boxes(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    await worksheet(client, ws, m.product_id)
    ci = await generate(client, ws, "CI", shipment_id=m.sid)
    await certificate(
        client,
        ws,
        m,
        [
            {"shipment_line_id": m.acetone["id"], "origin_criterion": "WO"},
            # No criterion: prefilled from the product's confirmed worksheet.
            {"shipment_line_id": m.methanol["id"]},
        ],
    )
    gen = await generate(client, ws, "COO", shipment_id=m.sid)
    html = await html_of(client, ws, gen["id"])

    assert DRAFT_NOTICE in html
    assert SECTION not in html
    labels = [
        "1 Exporter",
        "2 Consignee",
        "3 Transport",
        "4 For official use",
        "5 Item",
        "6 Marks",
        "7 Packages and description",
        "8 HS code",
        "9 Origin criterion",
        "10 Gross weight or quantity",
        "11 FOB value",
        "12 Invoice",
        "13 Declaration by the exporter",
        "14 Certification",
    ]
    at = [html.index(f"<th>{label}</th>") for label in labels]
    assert at == sorted(at)
    for needle in (
        "Rhein <Synthetic> Chemie",  # the consignee
        "INNSA → DEHAM",  # transport
        "SYNTHETIC STAR 026W",
        "<td>1</td>",
        "<td>2</td>",
        "<td>RSC/HAM/1-100</td>",
        "<td>SYN/1-20</td>",
        "<td>100 DR Acetone 99.5% min, 160 kg drums</td>",
        "<td>20 DR Methanol, ISO tank</td>",
        "<td>WO</td>",
        "<td>CTH</td>",
        "<td>17250.5 KGM</td>",
        "<td>3200 KGM</td>",
        "<td>USD 20,000.00</td>",
        "<td>USD 100,000.00</td>",
        ci["doc_number"],
        DECLARATION,
        "<th>14 Certification</th><td></td>",
        "<th>4 For official use</th><td></td>",
    ):
        assert needle in html, needle
    # The shared fields keep their markers, so the document check still compares them.
    assert 'data-field="doc.number"' in html
    assert 'data-field="consignee.text"' in html
    # The HS code cells carry the markers of the shipment's lines (0 acetone, 1 methanol).
    assert re.search(r'data-field="lines\.0\.hs_code">2914\.?11<', html)
    assert re.search(r'data-field="lines\.1\.hs_code">2905\.?11<', html)


async def test_fob_value_is_empty_for_other_incoterms(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    r = await client.get(f"{API}/shipments/{m.sid}", headers=ws.headers())
    shipment = ok(r)
    patched = await client.patch(
        f"{API}/shipments/{m.sid}",
        json={"incoterm": "CIF"},
        headers=if_match(ws.headers(), shipment["version"]),
    )
    ok(patched)
    await certificate(
        client, ws, m, [{"shipment_line_id": m.acetone["id"], "origin_criterion": "WO"}]
    )
    html = await html_of(client, ws, (await generate(client, ws, "COO", shipment_id=m.sid))["id"])
    assert "<th>11 FOB value</th>" in html
    assert "USD 20,000.00" not in html


# ------------------------------------------------------------------ AC2


async def test_non_preferential_and_self_certified_print_as_before(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    m = await methanol_world(client, ws)
    line = [{"shipment_line_id": m.acetone["id"]}]
    forms.append(
        form_spec(
            code="chamber_coo",
            kind=OriginKind.NON_PREFERENTIAL,
            agreement_code=None,
            boxes=(),
            criteria=(),
            criterion_for_rule=(),
            declaration=None,
            sources=(),
        )
    )

    async def printed() -> str:
        gen = await generate(client, ws, "COO", shipment_id=m.sid)
        return await html_of(client, ws, gen["id"])

    # No certificate.
    assert SECTION not in await printed()

    # Non-preferential.
    plain = await certificate(
        client, ws, m, line, kind="non_preferential", form_code="chamber_coo", agreement_code=None
    )
    html = await printed()
    assert SECTION in html
    assert DRAFT_NOTICE not in html
    assert "Origin criterion" not in html

    # Cancelled: as if there were none.
    r = await client.post(
        f"{m.url}/{plain['id']}/transitions",
        json={"to": "cancelled", "reason": "Wrong form"},
        headers=if_match(ws.headers(), plain["version"]),
    )
    ok(r)
    assert SECTION not in await printed()

    # A preferential form without boxes.
    forms[:] = [
        form_spec(boxes=(), criteria=(), criterion_for_rule=(), declaration=None, sources=())
    ]
    cert = await certificate(
        client, ws, m, [{"shipment_line_id": m.acetone["id"], "origin_criterion": "ZZ"}]
    )
    html = await printed()
    assert SECTION in html
    assert DRAFT_NOTICE not in html
    assert "<th>Origin criterion</th>" in html
    r = await client.post(
        f"{m.url}/{cert['id']}/transitions",
        json={"to": "cancelled", "reason": "Test"},
        headers=if_match(ws.headers(), cert["version"]),
    )
    ok(r)

    # A self-certified form is never printed as a CoO layout (REX statements are #685's).
    forms[:] = [form_spec(self_certified=True)]
    await certificate(
        client, ws, m, [{"shipment_line_id": m.acetone["id"], "origin_criterion": "WO"}]
    )
    html = await printed()
    assert SECTION in html
    assert DRAFT_NOTICE not in html


# ------------------------------------------------------------------ AC5


async def test_issued_draft_is_frozen(
    client: httpx.AsyncClient, ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    cert = await certificate(
        client,
        ws,
        m,
        [
            {"shipment_line_id": m.acetone["id"], "origin_criterion": "WO"},
            {"shipment_line_id": m.methanol["id"], "origin_criterion": "CTH"},
        ],
    )
    first = await generate(client, ws, "COO", shipment_id=m.sid)
    before = await html_of(client, ws, first["id"])
    assert "<td>20 DR Methanol, ISO tank</td>" in before
    r = await client.post(f"{API}/documents/{first['document_id']}/finalize", headers=ws.headers())
    assert r.status_code == 200, r.text

    # The certificate is still a draft: its lines change.
    r = await client.patch(
        f"{m.url}/{cert['id']}",
        json={"lines": [{"shipment_line_id": m.acetone["id"], "origin_criterion": "WO"}]},
        headers=if_match(ws.headers(), cert["version"]),
    )
    ok(r)

    # The finalised document still prints what it was issued with.
    assert await html_of(client, ws, first["id"]) == before
    # A new generation prints the new lines.
    second = await generate(client, ws, "COO", shipment_id=m.sid)
    assert second["id"] != first["id"]
    after = await html_of(client, ws, second["id"])
    assert "<td>20 DR Methanol, ISO tank</td>" not in after
    assert "<td>100 DR Acetone 99.5% min, 160 kg drums</td>" in after


# ------------------------------------------------------------------ AC6


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, forms: list[OriginFormSpec]
) -> None:
    del forms
    m = await methanol_world(client, ws)
    await certificate(
        client, ws, m, [{"shipment_line_id": m.acetone["id"], "origin_criterion": "WO"}]
    )
    r = await client.post(
        "/api/v1/documents/generate",
        json={"type": "COO", "shipment_id": m.sid},
        headers=other_ws.headers(),
    )
    assert r.status_code == 404, r.text
