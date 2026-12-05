"""Invoices and PIs print the tax treatment's legend and the e-invoice reference (#66, ADR 0230
"Findings", ADR 0281), end to end through the compose API: the CI or PI finds its invoice, takes
the legend from the treatment snapshot (finalised) or the pack (draft), prints it once instead of
the old IN rule 46 declaration, and prints the e-invoice reference under the scheme's label.
Invoices without a treatment keep the old declarations. All data is synthetic.

Until #60 lands, finalising doesn't fill `invoices.tax_treatment`: the snapshot path sets it
directly, as finalise will."""

from __future__ import annotations

import dataclasses
import json
from types import MappingProxyType
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.compose_constants import ComposeDocType
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.packs import registry
from app.packs.base import CountryPack
from app.packs.in_.facts import LUT_LEGEND
from app.packs.registry import PACKS, get_pack
from app.services.compose.agreement import extract_fields
from tests.integration.compose.support import GEN, GENERATED, World, generate, post, world
from tests.integration.conftest import Workspace
from tests.integration.payments.support import live_lut

API = "/api/v1"
PREVIEW = f"{GEN}/preview"
LUT_ARN = "AD270426001234X"
OLD_LUT = "SUPPLY MEANT FOR EXPORT UNDER BOND OR LETTER OF UNDERTAKING WITHOUT PAYMENT OF"
OLD_IGST = "SUPPLY MEANT FOR EXPORT ON PAYMENT OF INTEGRATED TAX"
IRN = "7f3c" + "a1b2c3d4" * 7 + "e5f6"  # 64 hex characters, as the IRP returns (synthetic)
QR = "eyJhbGciOiJSUzI1NiJ9.SYNTHETIC-SIGNED-QR.c2ln"
REWORDED = "REWORDED SYNTHETIC LEGEND FROM A LATER PACK RELEASE"


# ---------------------------------------------------------------- helpers


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _sql(ws: Workspace, sql: str, **params: Any) -> None:
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        await s.execute(text(sql), params)


async def _confirmed(client: httpx.AsyncClient, ws: Workspace, w: World) -> None:
    so = w.sales_order
    if so["status"] == "draft":
        await post(client, ws, f"{API}/orders/sales-orders/{so['id']}/issue-proforma", {}, 200)
    await post(
        client, ws, f"{API}/orders/sales-orders/{so['id']}/transitions", {"to": "confirmed"}, 200
    )


async def _invoice(client: httpx.AsyncClient, ws: Workspace, w: World, **kw: Any) -> dict[str, Any]:
    if not kw.get("draft"):
        await live_lut(ws)  # issued on create: #60's finalise checks need a live LUT (IN)
    body = {"sales_order_id": w.sales_order["id"], "shipment_id": w.shipment["id"], **kw}
    return await post(client, ws, f"{API}/invoices", body)


async def _lut(client: httpx.AsyncClient, ws: Workspace) -> None:
    await post(
        client,
        ws,
        f"{API}/registrations",
        {"type_code": "LUT", "number": LUT_ARN, "valid_to": "2099-03-31"},
    )


async def _snapshot(ws: Workspace, invoice_id: str, pack: CountryPack, code: str) -> None:
    """What finalise stores (#60): the treatment as it stood then."""
    t = pack.tax_treatment(code)
    assert t is not None
    snap = {
        "code": t.code,
        "name": t.name,
        "effect": t.effect.value if t.effect else None,
        "legal_basis": t.legal_basis,
        "legend": t.legend,
        "legend_verbatim": t.legend_verbatim,
        "status": t.status.value,
        "sources": [],
    }
    await _sql(
        ws,
        "UPDATE invoices SET tax_treatment_code = :code, tax_treatment = CAST(:snap AS jsonb)"
        " WHERE id = :id",
        code=code,
        snap=json.dumps(snap),
        id=invoice_id,
    )


async def _ci_html(client: httpx.AsyncClient, ws: Workspace, w: World) -> str:
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.text


async def _preview(client: httpx.AsyncClient, ws: Workspace, body: dict[str, Any]) -> str:
    r = await client.post(PREVIEW, json=body, headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.text


def _with_legend(pack: CountryPack, code: str, legend: str) -> CountryPack:
    return dataclasses.replace(
        pack,
        tax_treatments=tuple(
            dataclasses.replace(t, legend=legend) if t.code == code else t
            for t in pack.tax_treatments
        ),
    )


def _reword_in_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    """A later pack release rewords the IN LUT legend (`get_pack` reads `registry.PACKS`)."""
    patched = _with_legend(PACKS["IN"], "EXPORT_LUT", REWORDED)
    monkeypatch.setattr(registry, "PACKS", MappingProxyType({**PACKS, "IN": patched}))
    assert get_pack("IN").tax_treatment("EXPORT_LUT").legend == REWORDED  # type: ignore[union-attr]


# ---------------------------------------------------------------- AC1: IN under LUT


async def test_ac1_finalised_in_invoice_prints_the_verified_legend_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _lut(client, ws)
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    inv = await _invoice(client, ws, w)
    assert inv["tax_treatment_code"] == "EXPORT_LUT"
    await _snapshot(ws, inv["id"], get_pack("IN"), "EXPORT_LUT")
    html = await _ci_html(client, ws, w)
    assert html.count(LUT_LEGEND) == 1
    assert html.count("SUPPLY MEANT FOR EXPORT") == 1
    assert OLD_LUT not in html
    assert f"LUT ARN {LUT_ARN}" not in html
    # The `_global` declaration isn't superseded: it still prints.
    assert "We declare that this invoice shows the actual price" in html
    assert extract_fields(html)["doc.number"] == [inv["ref"]]


async def test_ac1_igst_treatment_replaces_the_igst_declaration(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    inv = await _invoice(client, ws, w)
    await _snapshot(ws, inv["id"], get_pack("IN"), "EXPORT_IGST_PAID")
    html = await _ci_html(client, ws, w)
    legend = get_pack("IN").tax_treatment("EXPORT_IGST_PAID").legend  # type: ignore[union-attr]
    assert legend is not None
    assert html.count(legend) == 1
    assert OLD_IGST not in html
    assert html.count("SUPPLY MEANT FOR EXPORT") == 1


# ---------------------------------------------------------------- AC2: DE -> FR


async def test_ac2_intra_community_supply_prints_the_eu_wording_and_legal_basis(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    w = await world(client, other_ws)
    await _confirmed(client, other_ws, w)
    inv = await _invoice(client, other_ws, w, draft=True)
    # A French VAT-registered buyer (the treatment's own preconditions are #53/#60's).
    await _sql(other_ws, "UPDATE parties SET country = 'FR' WHERE id = :id", id=w.customer)
    await _sql(
        other_ws,
        "UPDATE invoices SET tax_treatment_code = 'INTRA_EU_SUPPLY' WHERE id = :id",
        id=inv["id"],
    )
    t = get_pack("DE").tax_treatment("INTRA_EU_SUPPLY")
    assert t is not None
    assert t.legend
    assert not t.legend_verbatim
    html = await _preview(client, other_ws, {"type": "CI", "shipment_id": w.shipment["id"]})
    assert html.count(t.legend) == 1
    assert f'<p class="legal-basis">{t.legal_basis}</p>' in html
    assert "INTEGRATED TAX" not in html


# ---------------------------------------------------------------- AC3: e-invoice reference


async def test_ac3_the_irn_and_its_qr_print_under_the_schemes_label(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _lut(client, ws)
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    inv = await _invoice(client, ws, w)
    r = await client.put(
        f"{API}/invoices/{inv['id']}/e-invoice",
        json={"scheme": "IRN", "reference": IRN, "qr": QR},
        headers={**ws.headers(), "If-Match": f'W/"{inv["version"]}"'},
    )
    assert r.status_code == 200, r.text
    html = await _ci_html(client, ws, w)
    assert f"<p>IRN: {IRN}</p>" in html
    assert QR in html
    assert html.count(LUT_LEGEND) == 1


async def test_ac3_without_a_qr_only_the_reference_prints(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    inv = await _invoice(client, ws, w)
    await _sql(
        ws,
        "UPDATE invoices SET e_invoice_scheme = 'IRN', e_invoice_reference = :ref WHERE id = :id",
        ref=IRN,
        id=inv["id"],
    )
    html = await _ci_html(client, ws, w)
    assert f"<p>IRN: {IRN}</p>" in html
    assert "e-invoice-qr" not in html


# ---------------------------------------------------------------- AC4: draft vs finalised


async def test_ac4_draft_preview_uses_the_current_treatment(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    draft = await _invoice(client, ws, w, draft=True)
    assert draft["tax_treatment_code"] == "EXPORT_LUT"
    assert draft["tax_treatment"] is None
    body = {"type": "CI", "shipment_id": w.shipment["id"]}
    assert (await _preview(client, ws, body)).count(LUT_LEGEND) == 1
    _reword_in_pack(monkeypatch)
    html = await _preview(client, ws, body)
    assert html.count(REWORDED) == 1
    assert LUT_LEGEND not in html
    assert OLD_IGST not in html


async def test_ac4_finalised_render_keeps_the_snapshot_after_the_pack_changes(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _lut(client, ws)
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    draft = await _invoice(client, ws, w, draft=True)
    r = await client.post(
        f"{API}/invoices/{draft['id']}/finalize",
        json={},
        headers={**ws.headers(), "If-Match": f'W/"{draft["version"]}"'},
    )
    assert r.status_code == 200, r.text
    await _snapshot(ws, draft["id"], get_pack("IN"), "EXPORT_LUT")
    _reword_in_pack(monkeypatch)
    html = await _ci_html(client, ws, w)
    assert html.count(LUT_LEGEND) == 1
    assert REWORDED not in html


# ---------------------------------------------------------------- AC5: legacy


async def test_ac5_an_invoice_without_a_treatment_keeps_the_old_declaration(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _lut(client, ws)
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    inv = await _invoice(client, ws, w)
    # Since #60 an issued invoice also carries its snapshot: a legacy invoice has neither.
    await _sql(
        ws,
        "UPDATE invoices SET tax_treatment_code = NULL, tax_treatment = NULL WHERE id = :id",
        id=inv["id"],
    )
    html = await _ci_html(client, ws, w)
    assert f"{OLD_LUT} INTEGRATED TAX (LUT ARN {LUT_ARN})" in html
    assert LUT_LEGEND not in html
    assert "tax-legend" not in html


async def test_a_treatment_without_a_legend_keeps_the_old_declaration(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A treatment that prints no legend replaces nothing: one endorsement, never zero."""
    await _lut(client, ws)
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    inv = await _invoice(client, ws, w)
    await _sql(
        ws,
        "UPDATE invoices SET tax_treatment_code = 'EXPORT_LUT',"
        " tax_treatment = CAST(:snap AS jsonb) WHERE id = :id",
        snap=json.dumps({"code": "EXPORT_LUT", "legend": None, "legend_verbatim": False}),
        id=inv["id"],
    )
    html = await _ci_html(client, ws, w)
    assert f"{OLD_LUT} INTEGRATED TAX (LUT ARN {LUT_ARN})" in html
    assert html.count("SUPPLY MEANT FOR EXPORT") == 1
    assert LUT_LEGEND not in html
    assert "tax-legend" not in html


async def test_ac5_a_shipment_without_an_invoice_prints_as_before(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    html = await _ci_html(client, ws, w)
    assert OLD_IGST in html
    assert LUT_LEGEND not in html


async def test_two_invoices_on_the_shipment_print_the_old_declaration(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    await _invoice(client, ws, w, amount="5000.00")
    await _invoice(client, ws, w, amount="1000.00")
    # A CI can't tell which of the two it prints: nothing is guessed. Since #60 issuing needs a
    # live LUT (IN), so the old declaration is the LUT one.
    html = await _ci_html(client, ws, w)
    assert OLD_LUT in html
    assert LUT_LEGEND not in html


async def test_ac5_a_saved_document_renders_as_it_was_saved(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    before = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    await _confirmed(client, ws, w)
    await _invoice(client, ws, w)
    r = await client.get(f"{GENERATED}/{before['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert OLD_IGST in r.text
    assert LUT_LEGEND not in r.text


# ---------------------------------------------------------------- AC6/AC7: PI


async def test_ac7_the_pi_prints_the_proformas_legend_and_reference(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    so = w.sales_order
    if so["status"] == "draft":
        await post(client, ws, f"{API}/orders/sales-orders/{so['id']}/issue-proforma", {}, 200)
    proforma = await post(
        client, ws, f"{API}/invoices", {"sales_order_id": so["id"], "kind": "proforma"}
    )
    assert proforma["tax_treatment_code"] == "EXPORT_LUT"
    await _sql(
        ws,
        "UPDATE invoices SET e_invoice_scheme = 'IRN', e_invoice_reference = :ref WHERE id = :id",
        ref=IRN,
        id=proforma["id"],
    )
    # Generating runs the printed-field agreement check (AC6): a disagreement would be a 409.
    gen = await generate(client, ws, "PI", sales_order_id=so["id"])
    r = await client.get(f"{GENERATED}/{gen['id']}/html", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.text.count(LUT_LEGEND) == 1
    assert f"<p>IRN: {IRN}</p>" in r.text
    assert extract_fields(r.text)["doc.number"] == [proforma["ref"]]


async def test_ac6_the_ci_passes_the_agreement_check_with_every_block(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _lut(client, ws)
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    inv = await _invoice(client, ws, w)
    await _sql(
        ws,
        "UPDATE invoices SET e_invoice_scheme = 'IRN', e_invoice_reference = :ref,"
        " e_invoice_qr = :qr WHERE id = :id",
        ref=IRN,
        qr=QR,
        id=inv["id"],
    )
    # Generating runs the printed-field agreement check: a disagreement would be a 409.
    gen = await generate(client, ws, "CI", shipment_id=w.shipment["id"])
    assert gen["doc_number"] == inv["ref"]
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        context = (
            await s.execute(
                text("SELECT context FROM generated_documents WHERE id = :id"), {"id": gen["id"]}
            )
        ).scalar_one()
    # The stored context carries what was printed, so a later re-render prints the same.
    assert context["master"]["invoice_tax"] == {
        "source": "snapshot",  # since #60 an issued invoice carries its snapshot
        "treatment_code": "EXPORT_LUT",
        "legend": LUT_LEGEND,
        "legal_basis": get_pack("IN").tax_treatment("EXPORT_LUT").legal_basis,  # type: ignore[union-attr]
        "legend_verbatim": True,
        "e_invoice": {"scheme": "IRN", "label": "IRN", "reference": IRN, "qr": QR},
    }


async def test_other_documents_dont_print_the_legend(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    await _confirmed(client, ws, w)
    await _invoice(client, ws, w)
    for doc_type in (ComposeDocType.PL, ComposeDocType.SI):
        html = await _preview(client, ws, {"type": doc_type.value, "shipment_id": w.shipment["id"]})
        assert LUT_LEGEND not in html, doc_type


async def test_another_workspaces_invoice_never_reaches_this_ci(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await world(client, ws)
    theirs = await world(client, other_ws)
    await _confirmed(client, other_ws, theirs)
    inv = await _invoice(client, other_ws, theirs)
    await _sql(
        other_ws,
        "UPDATE invoices SET tax_treatment_code = 'INTRA_EU_SUPPLY' WHERE id = :id",
        id=inv["id"],
    )
    # Even pointed at this workspace's shipment, RLS keeps the other tenant's invoice out.
    await _sql(
        other_ws,
        "UPDATE invoices SET shipment_id = :sid WHERE id = :id",
        sid=mine.shipment["id"],
        id=inv["id"],
    )
    html = await _ci_html(client, ws, mine)
    assert OLD_IGST in html
    assert "tax-legend" not in html
