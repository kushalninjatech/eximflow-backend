"""The preferential certificate of origin printed in its form's own layout (#686, ADR 0713):
the boxes, the item table, the draft notice, and the CoO unchanged when there are no boxes.
Hermetic: a test provider stands in for the exporting country's pack."""

from __future__ import annotations

import html as html_lib
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.compose_constants import ComposeDocType
from app.packs import origin
from app.packs.origin import FormBox, OriginFormSpec, OriginKind
from app.services.compose.context import (
    BookingSnap,
    OriginCertificateLineSnap,
    OriginCertificateSnap,
    build_view,
)
from app.services.compose.loader import SnapshotLoader
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

# Today's template (before #686), kept verbatim to prove the output without boxes is the same.
OLD_COO = r"""{% extends "_base.html" %}
{% import "_macros.html" as m %}
{% block heading %}{{ t.coo.heading }}{% endblock %}
{% block body %}
<p>{{ t.coo.intro }}</p>
<table class="meta">
  <tr><th>{{ t.common.reference }}</th><td>{{ m.f("doc.number", doc.number) }}</td><th>{{ t.common.date }}</th><td>{{ m.f("doc.date", doc.date) }}</td></tr>
  {% if refs.pi_number %}<tr><th>{{ t.refs.invoice_reference }}</th><td>{{ refs.pi_number }}</td><th></th><td></td></tr>{% endif %}
</table>
<div class="parties">
  <div class="party"><h3>{{ t.coo.exporter }}</h3>{{ m.block("shipper.text", seller.block) }}</div>
  <div class="party"><h3>{{ t.coo.consignee }}</h3>{{ m.block("consignee.text", consignee.lines) }}</div>
</div>
<table class="meta">
  <tr><th>{{ t.coo.origin }}</th><td>{{ transport.origin_country }}</td></tr>
  <tr><th>{{ t.coo.destination }}</th><td>{{ transport.destination_country }}</td></tr>
  <tr><th>{{ t.coo.transport }}</th><td>{{ transport.mode }} {{ transport.vessel }} {{ transport.voyage }}{% if transport.pol %} {{ t.coo.from_port }} {{ m.f("transport.pol", transport.pol) }}{% endif %}{% if transport.pod %} {{ t.coo.to_port }} {{ m.f("transport.pod", transport.pod) }}{% endif %}</td></tr>
</table>
<table class="grid">
  <tr><th>{{ t.goods.marks }}</th><th>{{ t.goods.description_of_goods }}</th><th>{{ t.goods.hs_code }}</th><th>{{ t.goods.origin }}</th><th class="num">{{ t.goods.quantity }}</th><th>{{ t.goods.unit }}</th><th class="num">{{ t.goods.gross }}</th><th>{{ t.goods.unit }}</th></tr>
  {% for l in lines %}{% set i = loop.index0 %}
  <tr><td>{{ l.marks }}</td><td>{{ l.description }}</td><td>{% if l.hs_code %}{{ m.f("lines." ~ i ~ ".hs_code", l.hs_code) }}{% endif %}</td><td>{{ l.origin }}</td><td class="num">{{ l.quantity }}</td><td>{{ l.unit }}</td><td class="num">{{ l.gross_weight }}</td><td>{{ l.weight_unit }}</td></tr>
  {% endfor %}
</table>
<table class="totals grid">
  {% if totals.gross_weight_kg %}<tr><th>{{ t.totals.gross_weight_kg }}</th><td class="num">{{ m.f("totals.gross_weight_kg", totals.gross_weight_kg) }}</td></tr>{% endif %}
</table>
{% if origin_certificate %}
{% set c = origin_certificate %}
<h3>{{ t.coo_certificate.heading }}</h3>
<table class="meta">
  <tr><th>{{ t.coo_certificate.kind }}</th><td>{{ c.kind }}</td><th>{{ t.coo_certificate.status }}</th><td>{{ c.status }}</td></tr>
  <tr><th>{{ t.coo_certificate.form }}</th><td>{{ c.form }}</td><th>{{ t.coo_certificate.agreement }}</th><td>{{ c.agreement }}</td></tr>
  <tr><th>{{ t.coo_certificate.issuing_body }}</th><td>{{ c.issuing_body }}</td><th>{{ t.coo_certificate.countries }}</th><td>{{ c.countries }}</td></tr>
  <tr><th>{{ t.coo_certificate.application_ref }}</th><td>{{ c.application_ref }}</td><th>{{ t.coo_certificate.applied_on }}</th><td>{{ c.applied_on }}</td></tr>
  <tr><th>{{ t.coo_certificate.certificate_no }}</th><td>{{ c.certificate_no }}</td><th>{{ t.coo_certificate.issued_on }}</th><td>{{ c.issued_on }}</td></tr>
</table>
<table class="grid">
  <tr><th>{{ t.coo_certificate.line_no }}</th><th>{{ t.goods.description_of_goods }}</th><th>{{ t.goods.hs_code }}</th><th>{{ t.coo_certificate.origin }}</th>{% if c.preferential %}<th>{{ t.coo_certificate.criterion }}</th>{% endif %}</tr>
  {% for x in c.lines %}
  <tr><td>{{ x.line_no }}</td><td>{{ x.description }}</td><td>{{ x.hs_code }}</td><td>{{ x.origin }}</td>{% if c.preferential %}<td>{{ x.criterion }}</td>{% endif %}</tr>
  {% endfor %}
</table>
{% endif %}
{% endblock %}
"""

BOXES = (
    FormBox(no="1", label="Goods consigned from (exporter)", key="exporter"),
    FormBox(no="2", label="Goods consigned to (consignee)", key="consignee"),
    FormBox(no="3", label="Means of transport and route", key="transport"),
    FormBox(no="4", label="For official use", key="official_use"),
    FormBox(no="5", label="Item", key="item_no"),
    FormBox(no="6", label="Marks", key="marks"),
    FormBox(no="7", label="Packages and description", key="packages_description"),
    FormBox(no="8", label="HS code", key="hs_code"),
    FormBox(no="9", label="Origin criterion", key="origin_criterion"),
    FormBox(no="10", label="Gross weight or quantity", key="quantity_gross_weight"),
    FormBox(no="11", label="Invoice", key="invoice_number_date"),
    FormBox(no="12", label="Declaration by the exporter", key="exporter_declaration"),
    FormBox(no="13", label="Certification", key="certification"),
    FormBox(no="14", label="Producer", key="producer"),
    FormBox(no="15", label="Importer", key="importer"),
)
DECLARATION = "The undersigned declares that the goods qualify.\nSecond line."


def spec(**kw: Any) -> OriginFormSpec:
    base: dict[str, Any] = {
        "code": "SYN-FORM",
        "name": "Synthetic preferential form",
        "kind": OriginKind.PREFERENTIAL,
        "agreement_code": "SYNTH-FTA",
        "issuing_body_kind": "a synthetic chamber",
        "verified": False,
        "boxes": BOXES,
        "criteria": ("WO", "CTH"),
        "declaration": DECLARATION,
        "sources": ("synthetic",),
    }
    base.update(kw)
    return OriginFormSpec(**base)


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> list[OriginFormSpec]:
    forms: list[OriginFormSpec] = [spec()]
    monkeypatch.setitem(origin._PROVIDERS, "IN", lambda importing: tuple(forms))
    return forms


def snap(kind: str = "preferential", **kw: Any) -> OriginCertificateSnap:
    base: dict[str, Any] = {
        "kind": kind,
        "form_code": "SYN-FORM",
        "form_name": "Synthetic preferential form",
        "agreement_code": "SYNTH-FTA" if kind == "preferential" else None,
        "exporting_country": "IN",
        "importing_country": "DE",
        "status": "draft",
        "lines": [
            OriginCertificateLineSnap(
                line_no=2,
                description="Toluene, ISO tank",
                hs_code="290230",
                origin_country="IN",
                origin_criterion="WO",
            )
        ],
    }
    base.update(kw)
    return OriginCertificateSnap(**base)


def laid_out(cert: OriginCertificateSnap, **master: Any) -> OriginCertificateSnap:
    """What the loader makes of a certificate on the sample shipment."""
    m = sample_context(ComposeDocType.COO).master.model_copy(update=master)
    cert_row = SimpleNamespace(
        exporting_country=cert.exporting_country,
        importing_country=cert.importing_country,
        form_code=cert.form_code,
        agreement_code=cert.agreement_code,
    )
    return SnapshotLoader._origin_form_layout(cert, cert_row, m)  # type: ignore[arg-type]


def printed(cert: OriginCertificateSnap | None, **master: Any) -> str:
    ctx = sample_context(ComposeDocType.COO)
    ctx = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"origin_certificate": cert, **master})}
    )
    return html_lib.unescape(render(builtin(ComposeDocType.COO).source, build_view(ctx)))


def old_output(cert: OriginCertificateSnap | None) -> str:
    ctx = sample_context(ComposeDocType.COO)
    ctx = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"origin_certificate": cert})}
    )
    return render(OLD_COO, build_view(ctx))


# ------------------------------------------------------------------ unchanged without boxes


@pytest.mark.parametrize(
    "cert",
    [
        None,
        snap(kind="non_preferential"),
        snap(),  # preferential, but the form has no boxes (none loaded)
    ],
)
def test_without_boxes_the_output_is_unchanged(cert: OriginCertificateSnap | None) -> None:
    ctx = sample_context(ComposeDocType.COO)
    ctx = ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"origin_certificate": cert})}
    )
    new = render(builtin(ComposeDocType.COO).source, build_view(ctx))
    assert new == old_output(cert)
    assert "not valid until certified" not in new


def test_the_sample_output_has_no_form_layout() -> None:
    assert "not valid until certified" not in printed(None)


# ------------------------------------------------------------------ the layout


def test_the_loader_resolves_boxes_by_key(provider: list[OriginFormSpec]) -> None:
    del provider
    sheet = laid_out(
        snap(),
        incoterm="FOB",
        invoice_number="INV/26-27/0042",
        invoice_date=date(2026, 12, 12),
        pol="INNSA",
        pod="DEHAM",
        mode="sea",
        booking=BookingSnap(vessel_name="MV SYNTH", voyage_no="V12"),
    )
    by_key = {b.key: b for b in sheet.boxes}
    assert [b.no for b in sheet.boxes] == [b.no for b in BOXES]
    assert by_key["exporter"].value[0] == "Synthetic Exports & Co. Pvt Ltd"
    assert by_key["consignee"].value == list(
        sample_context(ComposeDocType.COO).master.consignee_lines
    )
    assert by_key["transport"].value == ["sea MV SYNTH V12", "INNSA \u2192 DEHAM"]
    assert by_key["invoice_number_date"].value == ["INV/26-27/0042 2026-12-12"]
    assert by_key["exporter_declaration"].value == DECLARATION.splitlines()
    assert by_key["certification"].value == []
    assert by_key["official_use"].value == []
    assert by_key["producer"].value == []
    assert sheet.declaration == DECLARATION
    # The certificate's line 2 pairs with the shipment's line 2 by number, not by position.
    (item,) = sheet.items
    assert item.item_no == 1
    assert item.line_no == 2
    assert item.packages_description == "1 TK Toluene, ISO tank"
    assert item.quantity_gross_weight == "2.62 TNE"
    assert item.fob_value == "USD 2,450.00"
    assert item.origin_criterion == "WO"


def test_fob_value_is_the_line_amount_only_for_fob(provider: list[OriginFormSpec]) -> None:
    del provider
    other = laid_out(snap(), incoterm="CIF")
    assert [i.fob_value for i in other.items] == [None]
    fob = laid_out(snap(), incoterm="fob")
    assert [i.fob_value is not None for i in fob.items] == [True]


@pytest.mark.parametrize(
    "variant",
    ["non_preferential", "self_certified", "no_boxes", "unlisted"],
)
def test_the_loader_leaves_the_certificate_alone(
    provider: list[OriginFormSpec], variant: str
) -> None:
    cert = snap()
    if variant == "non_preferential":
        cert = snap(kind="non_preferential")
    elif variant == "self_certified":
        provider[:] = [spec(self_certified=True)]
    elif variant == "no_boxes":
        provider[:] = [spec(boxes=(), criteria=(), declaration=None, sources=())]
    else:
        provider[:] = []
    assert laid_out(cert) == cert


def test_the_form_prints_its_boxes_in_order_and_the_draft_notice(
    provider: list[OriginFormSpec],
) -> None:
    del provider
    html = printed(laid_out(snap(), invoice_number="INV-1", invoice_date=date(2026, 12, 12)))
    assert "Draft \u2013 not valid until certified by the issuing authority" in html
    positions = [html.index(f"{b.no} {b.label}") for b in BOXES]
    assert positions == sorted(positions)
    for needle in (
        "<th>5 Item</th>",
        "<th>7 Packages and description</th>",
        "<th>9 Origin criterion</th>",
        "<th>10 Gross weight or quantity</th>",
        "<th>11 Invoice</th>",
        "<td>1</td>",
        "<td>1 TK Toluene, ISO tank</td>",
        "<td>WO</td>",
        "<td>2.62 TNE</td>",
        "<td>INV-1 2026-12-12</td>",
        "The undersigned declares that the goods qualify.<br>Second line.",
    ):
        assert needle in html, needle
    # The certification box is printed and empty; the data sheet's own sections are not.
    assert "<th>13 Certification</th><td></td>" in html
    assert "6. Certificate applied for" not in html


def test_shared_fields_keep_their_markers(provider: list[OriginFormSpec]) -> None:
    del provider
    html = printed(laid_out(snap()))
    assert 'data-field="doc.number"' in html
    assert 'data-field="shipper.text"' in html
    assert 'data-field="consignee.text"' in html
    # Shipment line 2 is the second line of the master data.
    assert 'data-field="lines.1.hs_code">290230<' in html


def test_a_certificate_covering_two_of_three_lines_has_two_item_rows(
    provider: list[OriginFormSpec],
) -> None:
    del provider
    ctx = sample_context(ComposeDocType.COO)
    extra = ctx.master.lines[0].model_copy(update={"line_no": 3, "description": "Third line"})
    master = ctx.master.model_copy(update={"lines": [*ctx.master.lines, extra]})
    lines = [
        OriginCertificateLineSnap(
            line_no=n,
            description=d,
            hs_code="290230",
            origin_country="IN",
            origin_criterion="WO",
        )
        for n, d in ((3, "Third line"), (1, "First"))
    ]
    cert_row = SimpleNamespace(
        exporting_country="IN",
        importing_country="DE",
        form_code="SYN-FORM",
        agreement_code="SYNTH-FTA",
    )
    sheet = SnapshotLoader._origin_form_layout(snap(lines=lines), cert_row, master)  # type: ignore[arg-type]
    assert [(i.item_no, i.line_no) for i in sheet.items] == [(1, 3), (2, 1)]
    assert sheet.items[0].packages_description.endswith("Third line")


def test_the_importer_box_is_the_consignee_else_the_buyer(provider: list[OriginFormSpec]) -> None:
    del provider
    master = sample_context(ComposeDocType.COO).master
    by_key = {b.key: b for b in laid_out(snap()).boxes}
    assert by_key["importer"].value == list(master.consignee_lines)
    assert by_key["producer"].value == []
    # Without a separate consignee the buyer is the importer.
    alone = {b.key: b for b in laid_out(snap(), consignee_lines=[]).boxes}
    assert alone["importer"].value == master.buyer.block()
    assert "Rhein &lt;Synthetic&gt; Chemie" in html_lib.escape(
        printed(laid_out(snap(), consignee_lines=[]))
    )
