"""Editable shipping instructions, hermetic (ADR 0353): value rules, the merge of edits over the
snapshot, derived status, and what the SI template prints."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.compose_constants import ComposeDocType
from app.core.exceptions import UnprocessableError
from app.schemas.si_draft import EDITABLE_FIELDS, SiStatus
from app.services import si_draft_service as svc
from app.services.compose import rendering
from app.services.compose.context import build_view
from app.services.compose.sample import sample_context, sample_master

# The SI template as it was before the B/L particulars block (ticket #233): an SI nobody edited
# must still render byte for byte as this.
ORIGINAL_SI_TEMPLATE = r"""{% extends "_base.html" %}
{% import "_macros.html" as m %}
{% block heading %}{{ t.si.heading }}{% endblock %}
{% block body %}
<table class="meta">
  <tr><th>{{ t.common.reference }}</th><td>{{ m.f("doc.number", doc.number) }}</td><th>{{ t.common.date }}</th><td>{{ m.f("doc.date", doc.date) }}</td></tr>
  <tr><th>{{ t.transport.booking_no }}</th><td>{{ transport.booking_number }}</td><th>{{ t.transport.si_cutoff }}</th><td>{{ transport.si_cutoff }}</td></tr>
  <tr><th>{{ t.transport.vessel_voyage }}</th><td>{{ transport.vessel }} {{ transport.voyage }}</td><th>{{ t.transport.etd }}</th><td>{{ transport.etd }}</td></tr>
  {% if transport.forwarder %}<tr><th>{{ t.parties.to }}</th><td colspan="3">{{ transport.forwarder.name }}</td></tr>{% elif transport.carrier %}<tr><th>{{ t.parties.to }}</th><td colspan="3">{{ transport.carrier.name }}</td></tr>{% endif %}
</table>
<div class="parties">
  <div class="party"><h3>{{ t.parties.shipper }}</h3>{{ m.block("shipper.text", seller.block) }}</div>
  <div class="party"><h3>{{ t.parties.consignee }}</h3>{{ m.block("consignee.text", consignee.lines) }}</div>
  {% if notify.text %}<div class="party"><h3>{{ t.parties.notify }}</h3>{{ m.block("notify.text", notify.lines) }}</div>{% endif %}
</div>
<table class="meta">
  {% if transport.place_of_receipt %}<tr><th>{{ t.transport.place_of_receipt }}</th><td>{{ transport.place_of_receipt }}</td></tr>{% endif %}
  {% if transport.pol %}<tr><th>{{ t.transport.pol }}</th><td>{{ m.f("transport.pol", transport.pol) }} {{ transport.pol_name }}</td></tr>{% endif %}
  {% if transport.pod %}<tr><th>{{ t.transport.pod }}</th><td>{{ m.f("transport.pod", transport.pod) }} {{ transport.pod_name }}</td></tr>{% endif %}
  {% if transport.place_of_delivery %}<tr><th>{{ t.transport.place_of_delivery }}</th><td>{{ transport.place_of_delivery }}</td></tr>{% endif %}
  <tr><th>{{ t.terms.freight }}</th><td>{% if terms.incoterm in ["CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"] %}{{ t.terms.freight_prepaid }}{% else %}{{ t.terms.freight_collect }}{% endif %}</td></tr>
  {% if lc %}<tr><th>{{ t.refs.lc_on_bl }}</th><td>{{ m.f("lc.number", lc.number) }}</td></tr>{% endif %}
</table>
<p><strong>{{ t.goods.description_label }}</strong> {{ m.f("goods.description", goods.description) }}</p>
<table class="grid">
  <tr><th>{{ t.goods.container }}</th><th>{{ t.goods.size_type }}</th><th>{{ t.goods.seals }}</th><th class="num">{{ t.goods.packages }}</th><th class="num">{{ t.goods.gross }}</th><th>{{ t.goods.unit }}</th></tr>
  {% for c in containers %}{% set i = loop.index0 %}
  <tr><td>{% if c.number %}{{ m.f("containers." ~ i ~ ".number", c.number) }}{% endif %}</td><td>{% if c.size_type %}{{ m.f("containers." ~ i ~ ".size_type", c.size_type) }}{% endif %}</td><td>{% if c.seals %}{{ m.f("containers." ~ i ~ ".seals", c.seals) }}{% endif %}</td><td class="num">{{ c.packages }}</td><td class="num">{{ c.gross_weight }}</td><td>{{ c.content_weight_unit }}</td></tr>
  {% endfor %}
</table>
<table class="grid" style="margin-top:3mm">
  <tr><th>#</th><th>{{ t.goods.marks }}</th><th>{{ t.goods.description }}</th><th>{{ t.goods.hs_code }}</th><th class="num">{{ t.goods.packages }}</th><th class="num">{{ t.goods.gross }}</th><th>{{ t.goods.unit }}</th></tr>
  {% for l in lines %}{% set i = loop.index0 %}
  <tr><td>{{ l.no }}</td><td>{{ l.marks }}</td><td>{{ l.description }}</td><td>{% if l.hs_code %}{{ m.f("lines." ~ i ~ ".hs_code", l.hs_code) }}{% endif %}</td><td class="num">{{ l.packages }} {{ l.package_type }}</td><td class="num">{{ l.gross_weight }}</td><td>{{ l.weight_unit }}</td></tr>
  {% endfor %}
</table>
<table class="totals grid">
  {% if totals.packages %}<tr><th>{{ t.totals.total_packages }}</th><td class="num">{{ m.f("totals.packages", totals.packages) }}</td></tr>{% endif %}
  {% if totals.gross_weight_kg %}<tr><th>{{ t.totals.total_gross_weight_kg }}</th><td class="num">{{ m.f("totals.gross_weight_kg", totals.gross_weight_kg) }}</td></tr>{% endif %}
</table>
<div class="signature">{{ t.signature.for_company }} {{ seller.name }}</div>
{% endblock %}
"""

ALL_EDITS: dict[str, Any] = {
    "shipper": "SYNTHETIC SHIPPER LTD\n1 Example Road\nSYNTHETIC CITY",
    "consignee": "TO THE ORDER OF SYNTHETIC BANK AG\nHAMBURG",
    "notify": "SYNTHETIC NOTIFY GMBH\nKAI 1",
    "also_notify": "SYNTHETIC ALSO NOTIFY LLC\nPIER 9",
    "transport_document_type": "AWB",
    "bl_form": "sea_waybill",
    "originals_count": 3,
    "copies_count": 2,
    "freight_terms": "collect",
    "freight_payable_at": "DESTINATION HAMBURG",
    "place_of_receipt": "SYNTHETIC INLAND DEPOT",
    "place_of_delivery": "SYNTHETIC DOOR",
    "shipping_marks": "SYN/HAM/1-100\nMADE IN INDIA",
    "lc_clauses": "FREIGHT PREPAID AS PER LC\nNO CLEAN ON BOARD STAMP",
    "special_instructions": "RELEASE AGAINST TELEX ONLY",
}


def render_si(master: Any) -> str:
    ctx = sample_context(ComposeDocType.SI).model_copy(update={"master": master})
    source = rendering.builtin(ComposeDocType.SI).source
    return rendering.render(source, build_view(ctx))


def test_an_si_nobody_edited_renders_byte_for_byte_as_before() -> None:
    ctx = sample_context(ComposeDocType.SI)
    view = build_view(ctx)
    new = rendering.render(rendering.builtin(ComposeDocType.SI).source, view)
    assert new == rendering.render(ORIGINAL_SI_TEMPLATE, view)
    assert "B/L particulars" not in new
    assert "Also notify" not in new


def test_an_empty_draft_changes_nothing() -> None:
    master = sample_master()
    assert svc.apply_edits(master, {}) is master


def test_edits_that_only_touch_existing_slots_leave_the_particulars_block_out() -> None:
    master = svc.apply_edits(sample_master(), {"consignee": "TO ORDER\nBANK"})
    html = render_si(master)
    assert "TO ORDER<br>BANK" in html
    assert "B/L particulars" not in html


def test_every_edited_field_is_printed() -> None:
    html = render_si(svc.apply_edits(sample_master(), dict(ALL_EDITS)))
    for needle in (
        "SYNTHETIC SHIPPER LTD<br>1 Example Road<br>SYNTHETIC CITY",
        "TO THE ORDER OF SYNTHETIC BANK AG<br>HAMBURG",
        "SYNTHETIC NOTIFY GMBH<br>KAI 1",
        "Also notify",
        "SYNTHETIC ALSO NOTIFY LLC<br>PIER 9",
        "B/L particulars",
        "Air waybill",
        "Sea waybill (not negotiable)",
        "<th>Originals</th><td>3</td>",
        "<th>Copies</th><td>2</td>",
        "DESTINATION HAMBURG",
        "SYNTHETIC INLAND DEPOT",
        "SYNTHETIC DOOR",
        "SYN/HAM/1-100<br>MADE IN INDIA",
        "FREIGHT PREPAID AS PER LC<br>NO CLEAN ON BOARD STAMP",
        "RELEASE AGAINST TELEX ONLY",
    ):
        assert needle in html, needle
    # The edited freight terms replace the incoterm-derived row.
    assert "<th>Freight</th><td>Collect</td>" in html
    assert "Synthetic Exports" not in html.split("Shipper")[1].split("</div>")[0]


def test_zero_originals_still_prints() -> None:
    html = render_si(svc.apply_edits(sample_master(), {"originals_count": 0}))
    assert "<th>Originals</th><td>0</td>" in html


def test_cleared_notify_and_places_print_nothing() -> None:
    master = sample_master().model_copy(
        update={"notify_lines": ["NOTIFY ME"], "place_of_receipt": "SOMEWHERE"}
    )
    assert "NOTIFY ME" in render_si(master)
    cleared = svc.apply_edits(master, {"notify": None, "place_of_receipt": None})
    html = render_si(cleared)
    assert "NOTIFY ME" not in html
    assert "SOMEWHERE" not in html


def test_edited_text_is_escaped() -> None:
    html = render_si(svc.apply_edits(sample_master(), {"special_instructions": "A <b>&</b> B"}))
    assert "A &lt;b&gt;&amp;&lt;/b&gt; B" in html


# ---------------------------------------------------------------- value rules


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("consignee", "  A  \r\n\r\n B \r\n", "A\nB"),
        ("notify", "   ", None),
        ("notify", None, None),
        ("special_instructions", "line 1\n\nline 3  ", "line 1\n\nline 3"),
        ("originals_count", 0, 0),
        ("originals_count", 9, 9),
        ("copies_count", None, None),
        ("freight_payable_at", " Hamburg ", "Hamburg"),
        ("transport_document_type", "BL", "BL"),
    ],
)
def test_normalise_accepts(field: str, value: Any, expected: Any) -> None:
    assert svc.normalise(field, value) == expected


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("shipper", None),
        ("consignee", "   "),
        ("transport_document_type", None),
        ("originals_count", -1),
        ("originals_count", 10),
        ("copies_count", True),
        ("freight_payable_at", "two\nlines"),
        ("place_of_receipt", "x" * 201),
        ("lc_clauses", "x" * 4001),
        ("special_instructions", "bad\x00char"),
        ("shipping_marks", "bell\x07"),
    ],
)
def test_normalise_refuses_with_the_field(field: str, value: Any) -> None:
    with pytest.raises(UnprocessableError) as caught:
        svc.normalise(field, value)
    assert caught.value.details == {"code": "si_field_invalid", "field": field}


def test_every_editable_field_has_a_master_value_and_a_label() -> None:
    from app.core import copy

    values = svc.master_values(sample_master(), None)
    assert set(values) == set(EDITABLE_FIELDS)
    assert set(copy.SI_FIELD_LABELS) == set(EDITABLE_FIELDS)


def test_master_values_derive_freight_and_document_type() -> None:
    base = sample_master()
    fob = svc.master_values(base.model_copy(update={"incoterm": "FOB", "mode": "sea"}), "M")
    assert (fob["freight_terms"], fob["transport_document_type"]) == ("collect", "BL")
    assert fob["shipping_marks"] == "M"
    cif = svc.master_values(base.model_copy(update={"incoterm": "CIF", "mode": "air"}), None)
    assert (cif["freight_terms"], cif["transport_document_type"]) == ("prepaid", "AWB")
    none = svc.master_values(base.model_copy(update={"incoterm": None}), None)
    assert none["freight_terms"] is None
    assert none["shipper"].startswith("Synthetic Exports")


@pytest.mark.parametrize(
    ("version", "drafted", "sent", "expected"),
    [
        (1, None, None, SiStatus.DRAFT),
        (2, 1, None, SiStatus.DRAFT),
        (2, 2, None, SiStatus.DRAFTED),
        (2, 2, uuid.uuid4(), SiStatus.SENT),
        (3, 2, uuid.uuid4(), SiStatus.DRAFT),
    ],
)
def test_status_is_derived_from_the_versions(
    version: int, drafted: int | None, sent: uuid.UUID | None, expected: SiStatus
) -> None:
    draft = SimpleNamespace(version=version, drafted_version=drafted, sent_message_id=sent)
    assert svc.status_of(draft) is expected  # type: ignore[arg-type]
