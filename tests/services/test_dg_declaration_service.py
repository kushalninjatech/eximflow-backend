"""Dangerous goods declaration, hermetic (ADR 0352): completeness, the snapshot the DGD prints,
what the DGD template prints, and the write schema."""

from __future__ import annotations

import html as html_lib
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.compose_constants import ComposeDocType
from app.core.exceptions import UnprocessableError
from app.schemas.dg_declaration import (
    HEADER_FIELDS,
    DgDeclarationLineWrite,
    DgDeclarationStatus,
    DgDeclarationWrite,
    plain_decimal,
)
from app.services import dg_declaration_service as svc
from app.services.compose import rendering
from app.services.compose.context import ComposeContext, DgDeclarationSnap, build_view
from app.services.compose.sample import sample_context

MIGRATION = Path(__file__).parents[2] / "alembic" / "versions" / "0432_dg_declarations.py"
L1 = uuid.UUID("01936f1e-0000-7000-8000-000000000001")
L2 = uuid.UUID("01936f1e-0000-7000-8000-000000000002")
C1 = uuid.UUID("01936f1e-0000-7000-8000-0000000000c1")
C2 = uuid.UUID("01936f1e-0000-7000-8000-0000000000c2")
# The DGD template as it was before the declaration blocks (ticket #220): a DGD without a
# declaration must still render byte for byte as this.
ORIGINAL_DGD_TEMPLATE = r"""{% extends "_base.html" %}
{% import "_macros.html" as m %}
{% block heading %}{{ t.dgd.heading }}{% endblock %}
{% block body %}
<p>{{ t.dgd.intro }}</p>
<table class="meta">
  <tr><th>{{ t.common.reference }}</th><td>{{ m.f("doc.number", doc.number) }}</td><th>{{ t.common.date }}</th><td>{{ m.f("doc.date", doc.date) }}</td></tr>
  <tr><th>{{ t.transport.booking_no }}</th><td>{{ transport.booking_number }}</td><th>{{ t.transport.vessel_voyage }}</th><td>{{ transport.vessel }} {{ transport.voyage }}</td></tr>
  <tr><th>{{ t.parties.shipper }}</th><td>{{ seller.name }}</td><th>{{ t.parties.consignee }}</th><td>{{ m.block("consignee.text", consignee.lines) }}</td></tr>
  {% if transport.pol %}<tr><th>{{ t.transport.pol }}</th><td>{{ m.f("transport.pol", transport.pol) }}</td><th>{{ t.transport.pod }}</th><td>{% if transport.pod %}{{ m.f("transport.pod", transport.pod) }}{% endif %}</td></tr>{% endif %}
</table>
<table class="grid">
  <tr><th>{{ t.dgd.un_no }}</th><th>{{ t.dgd.proper_shipping_name }}</th><th>{{ t.dgd.hazard_class }}</th><th>{{ t.dgd.subsidiary_risk }}</th><th>{{ t.dgd.packing_group }}</th><th>{{ t.dgd.marine_pollutant }}</th><th>{{ t.dgd.flash_point }}</th><th>{{ t.dgd.ems }}</th><th class="num">{{ t.goods.packages }}</th><th class="num">{{ t.goods.net }}</th><th class="num">{{ t.goods.gross }}</th></tr>
  {% for l in lines %}{% if l.dg %}{% set i = loop.index0 %}
  <tr><td>UN{{ m.f("lines." ~ i ~ ".un_number", l.dg.un_number) }}</td><td>{{ l.dg.proper_shipping_name }}</td><td>{{ m.f("lines." ~ i ~ ".imdg_class", l.dg.imdg_class) }}</td><td>{{ l.dg.subsidiary_risks | join(", ") }}</td><td>{{ l.dg.packing_group or "" }}</td><td>{{ t.common.answer_yes if l.dg.marine_pollutant else t.common.answer_no }}</td><td>{{ l.dg.flash_point_c or "" }}</td><td>{{ l.dg.ems or "" }}</td><td class="num">{{ l.packages }} {{ l.package_type }}</td><td class="num">{{ l.net_weight }} {{ l.weight_unit }}</td><td class="num">{{ l.gross_weight }} {{ l.weight_unit }}</td></tr>
  {% endif %}{% endfor %}
</table>
<table class="grid" style="margin-top:3mm">
  <tr><th>{{ t.goods.container }}</th><th>{{ t.goods.size_type }}</th><th>{{ t.goods.seals }}</th></tr>
  {% for c in containers %}<tr><td>{{ c.number }}</td><td>{{ c.size_type }}</td><td>{{ c.seals }}</td></tr>{% endfor %}
</table>
<p class="declaration">{{ t.dgd.declaration }}</p>
{% endblock %}
"""
HEADER: dict[str, Any] = {
    "emergency_contact_name": "Synthetic Safety Desk",
    "emergency_contact_phone": "+10000000000",
    "signatory_name": "A. Person",
    "signatory_position": "DG officer",
    "place_of_signing": "Synthetic City",
    "packing_certificate_name": "B. Packer",
    "additional_information": "Keep away from heat\n\nStow under deck",
}


def row(header: dict[str, Any] | None = None, details: dict[str, Any] | None = None) -> Any:
    values = {f: None for f in HEADER_FIELDS} | (header or {})
    return SimpleNamespace(**values, line_details=details or {})


# ---------------------------------------------------------------- completeness


@pytest.mark.parametrize(
    ("name", "nos"),
    [
        ("FLAMMABLE LIQUID, N.O.S.", True),
        ("Corrosive solid, n.o.s.", True),
        ("ACETONE", False),
        ("NOS SOLVENT", False),
    ],
)
def test_nos_is_the_marked_abbreviation_in_any_case(name: str, nos: bool) -> None:
    assert svc.is_nos(name) is nos


def test_missing_lists_required_header_then_nos_lines_without_technical_name() -> None:
    assert svc.missing_fields({}, [(1, None), (2, "ethyl acetate"), (3, "")]) == [
        "emergency_contact_name",
        "emergency_contact_phone",
        "signatory_name",
        "place_of_signing",
        "lines.1.technical_name",
        "lines.3.technical_name",
    ]
    # Position, packer and additional information are optional.
    required = {f: HEADER[f] for f in svc.REQUIRED_HEADER}
    assert svc.missing_fields(required, [(1, "ethyl acetate")]) == []


def test_snapshot_of_no_declaration_is_incomplete() -> None:
    lines = [svc.PrintedLine(L1, 1, "FLAMMABLE LIQUID, N.O.S.")]
    snap, missing = svc.declaration_snapshot(None, lines, {})
    assert snap.emergency_contact_name is None
    assert missing[-1] == "lines.1.technical_name"
    assert "emergency_contact_name" in missing


def test_snapshot_carries_header_line_details_and_containers() -> None:
    details = {
        str(L1): {
            "technical_name": "ethyl acetate",
            "limited_quantity": True,
            "net_quantity": "1500.5",
            "net_quantity_unit": "LTR",
        },
        # A line that is no longer a DG line is ignored.
        str(uuid.uuid4()): {"technical_name": "stale"},
    }
    lines = [
        svc.PrintedLine(L1, 1, "FLAMMABLE LIQUID, N.O.S."),
        svc.PrintedLine(L2, 2, "ACETONE"),
    ]
    snap, missing = svc.declaration_snapshot(
        row(HEADER, details), lines, {L1: ["MSKU1234565", "TGHU0000000"]}
    )
    assert missing == []
    assert snap.emergency_contact_phone == "+10000000000"
    first, second = snap.lines
    assert (first.line_no, first.technical_name, first.limited_quantity) == (
        1,
        "ethyl acetate",
        True,
    )
    assert (first.net_quantity, first.net_quantity_unit) == (Decimal("1500.5"), "LTR")
    assert first.containers == ["MSKU1234565", "TGHU0000000"]
    assert (second.technical_name, second.limited_quantity, second.containers) == (None, False, [])


def test_incomplete_error_names_the_fields() -> None:
    error = svc.incomplete(["signatory_name", "lines.2.technical_name"])
    assert error.details == {
        "code": "dg_declaration_incomplete",
        "missing": ["signatory_name", "lines.2.technical_name"],
    }
    assert "name of the person signing" in error.message
    assert "technical name of line 2" in error.message


def test_containers_by_line_keeps_order_and_drops_repeats() -> None:
    contents = [
        SimpleNamespace(shipment_line_id=L1, container_id=C2),
        SimpleNamespace(shipment_line_id=L1, container_id=C1),
        SimpleNamespace(shipment_line_id=L1, container_id=C2),
        SimpleNamespace(shipment_line_id=L2, container_id=C1),
    ]
    assert svc.containers_by_line(contents) == {L1: [C2, C1], L2: [C1]}  # type: ignore[arg-type]


# ---------------------------------------------------------------- what the DGD prints


def _dgd(snap: DgDeclarationSnap | None) -> str:
    ctx = sample_context(ComposeDocType.DGD)
    ctx = ComposeContext.model_validate(
        {**ctx.model_dump(), "master": ctx.master.model_copy(update={"dg_declaration": snap})}
    )
    source = rendering.builtin(ComposeDocType.DGD).source
    return html_lib.unescape(rendering.render(source, build_view(ctx)))


def test_dgd_without_declaration_renders_as_before_220() -> None:
    """The sample DGD (no declaration) is byte for byte what the template printed before."""
    ctx = sample_context(ComposeDocType.DGD)
    before = rendering.render(ORIGINAL_DGD_TEMPLATE, build_view(ctx))
    now = rendering.render(rendering.builtin(ComposeDocType.DGD).source, build_view(ctx))
    assert now == before
    for absent in ("24-hour emergency contact", "PACKING CERTIFICATE", "Limited qty"):
        assert absent not in now


def test_dgd_prints_every_declaration_field() -> None:
    lines = [svc.PrintedLine(L1, 1, "ACETONE")]
    details = {
        str(L1): {
            "technical_name": "propan-2-one",
            "limited_quantity": True,
            "net_quantity": "15800",
            "net_quantity_unit": "KGM",
        }
    }
    snap, _ = svc.declaration_snapshot(row(HEADER, details), lines, {L1: ["MSKU1234565"]})
    html = _dgd(snap)
    for needle in (
        "ACETONE (propan-2-one)",
        "<th>Limited qty</th>",
        "<td>Yes</td>",
        "15800 KGM",
        "MSKU1234565",
        "24-hour emergency contact",
        "Synthetic Safety Desk",
        "+10000000000",
        "Keep away from heat<br>Stow under deck",
        "CONTAINER/VEHICLE PACKING CERTIFICATE",
        "have been packed/loaded into the container/vehicle",
        "B. Packer",
        "SHIPPER'S DECLARATION",
        "A. Person",
        "DG officer",
        "Synthetic City, ",
    ):
        assert needle in html, needle


def test_dgd_line_without_details_prints_empty_declaration_cells() -> None:
    snap, _ = svc.declaration_snapshot(row(HEADER), [], {})
    html = _dgd(snap)
    assert "<th>Limited qty</th>" in html
    assert "ACETONE</td>" in html  # no technical name added
    assert "Additional information" not in _dgd(
        snap.model_copy(update={"additional_information": None})
    )


# ---------------------------------------------------------------- schema


def test_status_enum_mirrors_the_check_constraint() -> None:
    source = MIGRATION.read_text("utf-8")
    assert "status IN ('draft', 'final')" in source
    assert {s.value for s in DgDeclarationStatus} == {"draft", "final"}
    assert 'revision: str = "0432"' in source


def test_write_refuses_floats_duplicates_and_bad_phones() -> None:
    with pytest.raises(ValidationError):
        DgDeclarationLineWrite.model_validate({"line_id": str(L1), "net_quantity": 1.5})
    with pytest.raises(ValidationError):
        DgDeclarationLineWrite.model_validate({"line_id": str(L1), "net_quantity": "0"})
    with pytest.raises(ValidationError):
        DgDeclarationWrite.model_validate({"lines": [{"line_id": str(L1)}, {"line_id": str(L1)}]})
    with pytest.raises(ValidationError):
        DgDeclarationWrite.model_validate({"emergency_contact_phone": "call me"})
    with pytest.raises(ValidationError):
        DgDeclarationWrite.model_validate({"signatory_name": "A\nB"})
    with pytest.raises(ValidationError):
        DgDeclarationWrite.model_validate({"vessel_name": "X"})
    ok = DgDeclarationWrite.model_validate(
        {"emergency_contact_phone": " +44 (0)20 0000-0000 ", "signatory_name": "  A. Person "}
    )
    assert ok.emergency_contact_phone == "+44 (0)20 0000-0000"
    assert ok.signatory_name == "A. Person"


@pytest.mark.parametrize(
    ("value", "stored"), [("1500.50", "1500.5"), ("100", "100"), ("0.0004", "0.0004")]
)
def test_net_quantity_is_stored_exactly(value: str, stored: str) -> None:
    assert plain_decimal(Decimal(value)) == stored


@pytest.mark.parametrize(("raw", "code"), [("kg", "KGM"), ("LTR", "LTR"), ("litres", "LTR")])
def test_net_quantity_units_are_mass_or_volume(raw: str, code: str) -> None:
    assert svc._unit(raw, 1, L1) == code


@pytest.mark.parametrize("raw", ["MTR", "PCS", "ton", "parsecs"])
def test_other_units_are_refused(raw: str) -> None:
    with pytest.raises(UnprocessableError) as caught:
        svc._unit(raw, 3, L1)
    assert caught.value.details == {
        "code": "dg_line_invalid",
        "line_id": str(L1),
        "field": "net_quantity_unit",
    }
