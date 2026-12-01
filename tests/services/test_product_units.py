"""Product unit conversions (ADR 0082): typed factors, SI factors, chains, and validation."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.product_units import UnitConverter, UnitFacts, check_conversions, fixed_ratio

D = Decimal
REF = {
    "KGM": UnitFacts("KGM", "weight", D(1)),
    "GRM": UnitFacts("GRM", "weight", D("0.001")),
    "TNE": UnitFacts("TNE", "weight", D(1000)),
    "LBR": UnitFacts("LBR", "weight", D("0.45359237")),
    "C62": UnitFacts("C62", "count", D(1)),
    "PR": UnitFacts("PR", "count", D(2)),
    "MTR": UnitFacts("MTR", "length", D(1)),
    "XBG": UnitFacts("XBG", "packaging", None),
    "XDR": UnitFacts("XDR", "packaging", None),
}


def test_fixed_ratio_needs_same_kind_and_both_factors() -> None:
    assert fixed_ratio(REF["TNE"], REF["KGM"]) == D(1000)
    assert fixed_ratio(REF["KGM"], REF["C62"]) is None
    assert fixed_ratio(REF["XBG"], REF["XDR"]) is None
    assert fixed_ratio(None, REF["KGM"]) is None


def test_converter_uses_typed_then_fixed_then_chained_factors() -> None:
    conv = UnitConverter("KGM", {"XBG": D(25)}, REF)
    assert conv.factor("KGM") == 1
    assert conv.factor("XBG") == 25
    assert conv.factor("TNE") == 1000
    assert conv.convert(D(2), "TNE", "XBG") == D(80)
    assert conv.convert(D(80), "XBG", "TNE") == D(2)
    assert conv.convert(D(3), "XBG", "XBG") == D(3)
    assert conv.factor("C62") is None
    assert conv.convert(D(1), "C62", "KGM") is None


def test_chain_through_a_typed_unit_of_another_kind() -> None:
    # Sold per piece; a piece weighs 0.5 kg; a tonne is therefore 2000 pieces.
    conv = UnitConverter("C62", {"KGM": D(2)}, REF)
    assert conv.factor("TNE") == D(2000)
    assert conv.convert(D(1), "TNE", "C62") == D(2000)
    assert conv.convert(D(10), "PR", "C62") == D(20)
    assert conv.convert(D(1), "LBR", "C62") == D("0.90718474")


def test_check_fills_fixed_factors_and_keeps_typed_ones() -> None:
    out, issues = check_conversions("KGM", [("TNE", None), ("XBG", D(25))], REF)
    assert issues == []
    assert out == {"TNE": D("1000.000000000000"), "XBG": D(25)}


@pytest.mark.parametrize(
    ("rows", "code"),
    [
        ([("XXX", D(1))], "unit_unknown"),
        ([("KGM", D(1))], "unit_is_base"),
        ([("XBG", D(25)), ("XBG", D(50))], "unit_duplicate"),
        ([("XBG", None)], "factor_required"),
        ([("XBG", D(0))], "factor_positive"),
        ([("TNE", D(999))], "factor_fixed"),
    ],
)
def test_check_reports_each_problem(rows: list[tuple[str, Decimal | None]], code: str) -> None:
    _, issues = check_conversions("KGM", rows, REF)
    assert [i.code for i in issues] == [code]


def test_fixed_factor_error_names_the_expected_value() -> None:
    _, (issue,) = check_conversions("KGM", [("GRM", D("0.01"))], REF)
    assert issue.expected == D("0.001000000000")


def test_typed_units_of_one_kind_must_agree() -> None:
    _, issues = check_conversions("C62", [("KGM", D(2)), ("TNE", D(1500))], REF)
    assert [(i.code, i.unit, i.other) for i in issues] == [("factor_disagrees", "KGM", "TNE")]
    _, ok = check_conversions("C62", [("KGM", D(2)), ("TNE", D(2000))], REF)
    assert ok == []
