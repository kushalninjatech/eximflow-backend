"""The field matrix the document check runs on, and derived context values (ADR 0052, 0033)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.core.compose_constants import ComposeDocType
from app.rules.checks.model import SourceValue
from app.services.compose.agreement import extract_fields, first_values
from app.services.compose.context import (
    LineSnap,
    build_view,
    equipment,
    goods_total,
    packages_total,
    single_hs,
    weight_totals_kg,
)
from app.services.compose.matrix import (
    Source,
    booking_values,
    build_matrix,
    document_values,
    master_values,
    stored_field_value,
)
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context, sample_master


def _line(**kw: object) -> LineSnap:
    base: dict[str, object] = {
        "line_no": 1,
        "description": "x",
        "quantity": Decimal(1),
        "unit": "KGM",
    }
    base.update(kw)
    return LineSnap.model_validate(base)


def test_weights_are_totalled_in_kilograms_across_units() -> None:
    lines = [
        _line(net_weight=Decimal("16000"), gross_weight=Decimal("17250.5"), weight_unit="KGM"),
        _line(net_weight=Decimal("2.5"), gross_weight=Decimal("2.62"), weight_unit="TNE"),
    ]
    assert weight_totals_kg(lines) == (Decimal("18500.0"), Decimal("19870.50"))


def test_a_line_without_weight_means_no_total() -> None:
    lines = [_line(net_weight=Decimal(1), gross_weight=Decimal(2), weight_unit="KGM"), _line()]
    assert weight_totals_kg(lines) == (None, None)
    assert weight_totals_kg([]) == (None, None)
    assert packages_total([_line(packages_count=2), _line()]) is None
    assert packages_total([_line(packages_count=2), _line(packages_count=3)]) == 5


def test_single_hs_only_when_every_line_shares_it() -> None:
    assert single_hs([_line(hs_code="291411"), _line(hs_code="291411")]) == "291411"
    assert single_hs([_line(hs_code="291411"), _line(hs_code="290230")]) is None
    assert single_hs([_line(hs_code="291411"), _line()]) is None


def test_goods_total_sums_printed_amounts_or_uses_the_order_total() -> None:
    master = sample_master()
    assert goods_total(master) == Decimal("22450.00")
    with_totals = sample_master(with_totals=True)
    assert goods_total(with_totals) == Decimal("23936.54")
    no_amount = master.model_copy(update={"lines": [_line()]})
    assert goods_total(no_amount) is None
    assert goods_total(master.model_copy(update={"currency": None})) is None


def test_equipment_counts_by_size_type() -> None:
    master = sample_master()
    assert equipment(master.containers) == {"22G1": 1}


def test_master_values_carry_the_shipment_facts() -> None:
    ctx = sample_context(ComposeDocType.CI)
    values = master_values(ctx)
    assert values["consignee.text"] == "TO THE ORDER OF SYNTHETIC BANK AG\nHAMBURG"
    assert values["goods.gross_weight_kg"] == Decimal("19870.50")
    assert values["goods.packages_count"] == 101
    assert values["container.numbers"] == ["MSKU1234565"]
    assert values["container.seals"] == ["SL-001", "SL-002"]
    assert values["container.equipment"] == {"22G1": 1}
    assert values["invoice.amount"] == Decimal("22450.00")
    assert values["transport.pol"] == "INNSA"
    assert "goods.hs_code" not in values  # two HS codes on the shipment
    assert booking_values(ctx) == {
        "transport.vessel": "SYNTHETIC STAR",
        "transport.etd": "2026-12-10",
    }


def test_document_values_read_back_what_the_document_printed() -> None:
    ctx = sample_context(ComposeDocType.PL)
    html = render(builtin(ComposeDocType.PL).source, build_view(ctx))
    values = document_values(first_values(extract_fields(html)), "USD")
    assert values["goods.gross_weight_kg"] == Decimal("19870.5")
    assert values["goods.net_weight_kg"] == Decimal("18500")
    assert values["goods.packages_count"] == 101
    assert values["container.numbers"] == ["MSKU1234565"]
    assert values["container.seals"] == ["SL-001", "SL-002"]
    ci = render(builtin(ComposeDocType.CI).source, build_view(sample_context(ComposeDocType.CI)))
    ci_values = document_values(first_values(extract_fields(ci)), "USD")
    assert ci_values["invoice.amount"] == Decimal("22450.00")
    assert ci_values["lc.number"] == "SYNLC0001"
    assert ci_values["goods.description"].startswith("ACETONE AND TOLUENE")


def test_unreadable_printed_values_are_left_out() -> None:
    values = document_values(
        {
            "invoice.amount": "12.5",
            "invoice.currency": "USD",
            "totals.gross_weight_kg": "heavy",
            "totals.packages": "ten",
            "lines.0.hs_code": "291411",
            "lines.1.hs_code": "291411",
        },
        None,
    )
    assert "invoice.amount" not in values
    assert "goods.gross_weight_kg" not in values
    assert "goods.packages_count" not in values
    assert values["goods.hs_code"] == "291411"


@pytest.mark.parametrize(
    ("normalized", "text", "expected"),
    [
        ("5205.23", None, "5205.23"),
        (12.5, None, Decimal("12.5")),
        ({"value": "USD"}, None, "USD"),
        (None, "TEXT", "TEXT"),
        (["A", "B"], None, ["A", "B"]),
        ({"nested": {"x": 1}}, None, None),
    ],
)
def test_stored_field_values(normalized: object, text: str | None, expected: object) -> None:
    assert stored_field_value(normalized, text) == expected


def test_build_matrix_tags_sources_and_documents() -> None:
    doc = uuid.uuid4()
    matrix = build_matrix(
        [
            Source(key="MASTER", values={"goods.hs_code": "291411"}),
            Source(key="CI", values={"goods.hs_code": "291411"}, document_id=doc),
        ]
    )
    assert matrix["goods.hs_code"]["CI"] == SourceValue(
        value="291411", document_id=doc, evidence_ref="ci:goods.hs_code"
    )
    assert matrix["goods.hs_code"]["MASTER"].document_id is None
