"""The origin engine (ADR 0287), hermetic: every rule at its pass/fail edge, de minimis, cumulation,
the longest-prefix rule choice and the numbers it shows. Synthetic agreements only."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.rules.origin.engine import NoRuleError, dotted, evaluate, pct_down, pct_up, plain
from app.rules.origin.model import (
    Agreement,
    MaterialInput,
    OriginResult,
    OriginRule,
    OriginStatus,
    RvcMethod,
)

PRICE = Decimal("100000")


def agreement(**kw: Any) -> Agreement:
    data: dict[str, Any] = {
        "code": "SYNTH-UNIT",
        "name": "Synthetic unit agreement",
        "parties": ["IN", "EU"],
        "effective_from": "2020-01-01",
        "de_minimis_pct": "10",
        "rvc_method": "build_down",
        "cumulation": ["LK"],
        "psr": [
            {"hs_prefix": "29", "rule": "CC"},
            {"hs_prefix": "2905", "rule": "CTH_OR_RVC", "rvc_pct": "40"},
            {"hs_prefix": "290512", "rule": "RVC", "rvc_pct": "50"},
            {"hs_prefix": "2915", "rule": "CTSH"},
            {"hs_prefix": "3204", "rule": "CTH"},
            {"hs_prefix": "01", "rule": "WO"},
        ],
    }
    data.update(kw)
    return Agreement.model_validate(data)


def only(rule: str, rvc_pct: str | None = None, **kw: Any) -> Agreement:
    """An agreement whose one rule covers every product in chapter 29."""
    psr: dict[str, Any] = {"hs_prefix": "29", "rule": rule}
    if rvc_pct is not None:
        psr["rvc_pct"] = rvc_pct
    return agreement(psr=[psr], **kw)


def inp(hs: str, value: str, origin: str | None = "CN") -> MaterialInput:
    return MaterialInput(hs_code=hs, origin=origin, value=Decimal(value))


def run(a: Agreement, hs: str, *inputs: MaterialInput, price: Decimal = PRICE) -> OriginResult:
    return evaluate(a, hs_code=hs, price=price, inputs=list(inputs))


# ---------------------------------------------------------------- the ticket's example


def test_methanol_example_passes_on_heading_change_and_value_content() -> None:
    # HS 2905.11 FOB USD 100,000; non-originating HS 2711.21 worth USD 40,000.
    r = run(agreement(), "290511", inp("271121", "40000"))
    assert r.status is OriginStatus.PASS
    assert r.rule is OriginRule.CTH_OR_RVC
    assert r.hs_prefix == "2905"
    assert r.tariff_shift_ok is True
    assert r.rvc_pct == "60.00"
    assert r.threshold_pct == "40"
    assert r.rvc_method is RvcMethod.BUILD_DOWN
    assert r.de_minimis_used is False
    (finding,) = r.inputs
    assert finding.index == 0
    assert finding.originating is False
    assert finding.shift_ok is True
    assert "heading 2711 → 2905" in finding.note
    assert r.explanation.startswith("Passes change of tariff heading or regional value content")
    assert "60.00 %" in r.explanation


# ---------------------------------------------------------------- tariff shift rules


def test_cth_passes_when_every_non_originating_input_changes_heading() -> None:
    r = run(only("CTH"), "290511", inp("271121", "30000"), inp("280410", "20000"))
    assert (r.status, r.tariff_shift_ok, r.rvc_pct) == (OriginStatus.PASS, True, None)
    assert [f.shift_ok for f in r.inputs] == [True, True]


def test_cth_fails_when_an_input_keeps_the_heading_beyond_de_minimis() -> None:
    r = run(only("CTH"), "290511", inp("271121", "30000"), inp("290519", "20000"))
    assert r.status is OriginStatus.FAIL
    assert r.tariff_shift_ok is False
    assert [f.shift_ok for f in r.inputs] == [True, False]
    assert "heading 2905 → 2905: no change" in r.inputs[1].note
    assert "worth 20.00 % of the price, above the 10 % de minimis" in r.explanation


def test_cth_ignores_originating_inputs_in_the_same_heading() -> None:
    r = run(only("CTH"), "290511", inp("290519", "50000", origin="IN"))
    assert r.status is OriginStatus.PASS
    (finding,) = r.inputs
    assert (finding.originating, finding.shift_ok) == (True, None)


def test_ctsh_compares_six_digits() -> None:
    a = only("CTSH")
    passing = run(a, "291521", inp("291539", "60000"))
    failing = run(a, "291521", inp("291521", "60000"))
    assert passing.status is OriginStatus.PASS
    assert "subheading 2915.39 → 2915.21" in passing.inputs[0].note
    assert failing.status is OriginStatus.FAIL
    assert failing.inputs[0].shift_ok is False


def test_ctsh_treats_a_four_digit_input_as_not_shown_to_change() -> None:
    r = run(only("CTSH"), "291521", inp("2915", "60000"))
    assert r.status is OriginStatus.FAIL
    assert "too short to compare the subheading" in r.inputs[0].note


def test_cc_compares_chapters() -> None:
    a = only("CC")
    assert run(a, "290511", inp("271121", "90000")).status is OriginStatus.PASS
    other_heading_same_chapter = run(a, "290511", inp("291521", "90000"))
    assert other_heading_same_chapter.status is OriginStatus.FAIL
    assert "chapter 29 → 29: no change" in other_heading_same_chapter.inputs[0].note


def test_no_inputs_passes_a_tariff_shift_rule() -> None:
    assert run(only("CTH"), "290511").status is OriginStatus.PASS


# ---------------------------------------------------------------- de minimis


def test_de_minimis_rescues_failing_inputs_within_the_percentage() -> None:
    r = run(only("CTH"), "290511", inp("271121", "50000"), inp("290519", "8000"))
    assert r.status is OriginStatus.PASS
    assert r.tariff_shift_ok is True
    assert r.de_minimis_used is True
    assert r.inputs[1].shift_ok is False
    assert r.inputs[1].de_minimis is True
    assert "within de minimis" in r.inputs[1].note
    assert r.inputs[0].de_minimis is False
    assert "8.00 % of the price, within the 10 % de minimis" in r.explanation


def test_de_minimis_at_exactly_the_limit_passes() -> None:
    r = run(only("CTH"), "290511", inp("290519", "6000"), inp("290590", "4000"))
    assert r.status is OriginStatus.PASS
    assert r.de_minimis_used is True


def test_de_minimis_counts_all_failing_inputs_together() -> None:
    # 6 % + 4.01 % = 10.01 % > 10 %.
    r = run(only("CTH"), "290511", inp("290519", "6000"), inp("290590", "4010"))
    assert r.status is OriginStatus.FAIL
    assert r.de_minimis_used is False
    assert "10.01 %" in r.explanation


def test_zero_de_minimis_rescues_nothing() -> None:
    r = run(only("CTH", de_minimis_pct="0"), "290511", inp("290519", "1"))
    assert r.status is OriginStatus.FAIL


# ---------------------------------------------------------------- value content


@pytest.mark.parametrize(
    ("non_originating", "status", "shown"),
    [
        ("60000", OriginStatus.PASS, "40.00"),  # exactly at the threshold
        ("60001", OriginStatus.FAIL, "39.99"),  # 39.999 %: never shown as 40.00
        ("59999", OriginStatus.PASS, "40.00"),
    ],
)
def test_rvc_build_down_at_the_threshold(
    non_originating: str, status: OriginStatus, shown: str
) -> None:
    r = run(only("RVC", "40"), "290511", inp("290519", non_originating))
    assert (r.status, r.rvc_pct, r.rvc_method) == (status, shown, RvcMethod.BUILD_DOWN)
    assert r.tariff_shift_ok is None


@pytest.mark.parametrize(
    ("originating", "status", "shown"),
    [("40000", OriginStatus.PASS, "40.00"), ("39999", OriginStatus.FAIL, "39.99")],
)
def test_rvc_build_up_at_the_threshold(originating: str, status: OriginStatus, shown: str) -> None:
    a = only("RVC", "40", rvc_method="build_up")
    r = run(a, "290511", inp("290519", originating, origin="IN"), inp("271121", "10000"))
    assert (r.status, r.rvc_pct, r.rvc_method) == (status, shown, RvcMethod.BUILD_UP)


def test_rvc_both_takes_the_better_method() -> None:
    # Build-down 70 %, build-up 20 %: passes a 50 % threshold by build-down.
    a = only("RVC", "50", rvc_method="both")
    r = run(a, "290511", inp("290519", "20000", origin="IN"), inp("271121", "30000"))
    assert (r.status, r.rvc_pct, r.rvc_method) == (OriginStatus.PASS, "70.00", RvcMethod.BUILD_DOWN)


def test_rvc_below_zero_fails() -> None:
    r = run(only("RVC", "40"), "290511", inp("271121", "120000"))
    assert r.status is OriginStatus.FAIL
    assert r.rvc_pct == "-20.00"


# ---------------------------------------------------------------- CTH or RVC


def test_cth_or_rvc_passes_on_value_content_when_the_heading_fails() -> None:
    r = run(agreement(), "290511", inp("290519", "30000"))
    assert r.status is OriginStatus.PASS
    assert r.tariff_shift_ok is False
    assert r.rvc_pct == "70.00"


def test_cth_or_rvc_passes_on_the_heading_when_value_content_fails() -> None:
    r = run(agreement(), "290511", inp("271121", "90000"))
    assert r.status is OriginStatus.PASS
    assert r.tariff_shift_ok is True
    assert r.rvc_pct == "10.00"


def test_cth_or_rvc_fails_when_both_fail() -> None:
    r = run(agreement(), "290511", inp("290519", "70000"))
    assert r.status is OriginStatus.FAIL
    assert r.tariff_shift_ok is False
    assert r.rvc_pct == "30.00"
    assert r.explanation.startswith("Fails")


# ---------------------------------------------------------------- wholly obtained


def test_wholly_obtained_passes_with_only_originating_inputs() -> None:
    r = run(agreement(), "010229", inp("230990", "5000", origin="IN"))
    assert (r.status, r.rule) == (OriginStatus.PASS, OriginRule.WO)


def test_wholly_obtained_fails_on_any_non_originating_input_even_within_de_minimis() -> None:
    r = run(agreement(), "010229", inp("230990", "1", origin="BR"))
    assert r.status is OriginStatus.FAIL
    assert r.de_minimis_used is False
    assert "wholly obtained product can't use it" in r.inputs[0].note


# ---------------------------------------------------------------- origin of inputs (AC2)


def test_inputs_from_a_cumulation_country_count_as_originating() -> None:
    # LK is a cumulation country: its input in the same heading doesn't need to shift.
    r = run(only("CTH"), "290511", inp("290519", "50000", origin="LK"))
    assert r.status is OriginStatus.PASS
    (finding,) = r.inputs
    assert finding.originating is True
    assert "by cumulation (LK)" in finding.note


def test_cumulation_counts_towards_value_content() -> None:
    a = only("RVC", "40", rvc_method="build_up")
    r = run(a, "290511", inp("290519", "45000", origin="LK"))
    assert (r.status, r.rvc_pct, r.originating_value) == (OriginStatus.PASS, "45.00", "45000")


def test_a_region_party_expands_to_its_members() -> None:
    r = run(only("CTH"), "290511", inp("290519", "50000", origin="DE"))
    assert r.inputs[0].originating is True
    assert "DE, a party" in r.inputs[0].note


def test_cumulation_region_expands_too() -> None:
    a = only("CTH", parties=["IN"], cumulation=["ASEAN"])
    r = run(a, "290511", inp("290519", "50000", origin="VN"))
    assert r.status is OriginStatus.PASS


def test_unknown_origin_counts_as_non_originating() -> None:
    r = run(only("CTH"), "290511", inp("290519", "50000", origin=None))
    assert r.status is OriginStatus.FAIL
    assert r.inputs[0].originating is False
    assert "origin unknown" in r.inputs[0].note


def test_a_third_country_input_is_non_originating() -> None:
    r = run(only("RVC", "40"), "290511", inp("290519", "50000", origin="CN"))
    assert r.non_originating_value == "50000"
    assert r.originating_value == "0"


# ---------------------------------------------------------------- rule choice (AC3)


@pytest.mark.parametrize(
    ("hs", "rule", "prefix"),
    [
        ("290511", OriginRule.CTH_OR_RVC, "2905"),
        ("29051200", OriginRule.RVC, "290512"),
        ("291521", OriginRule.CTSH, "2915"),
        ("293100", OriginRule.CC, "29"),
        ("320411", OriginRule.CTH, "3204"),
    ],
)
def test_the_longest_matching_prefix_wins(hs: str, rule: OriginRule, prefix: str) -> None:
    r = run(agreement(), hs)
    assert (r.rule, r.hs_prefix) == (rule, prefix)


def test_the_longest_prefix_wins_whatever_the_file_order() -> None:
    a = agreement(
        psr=[
            {"hs_prefix": "290512", "rule": "RVC", "rvc_pct": "50"},
            {"hs_prefix": "29", "rule": "CC"},
            {"hs_prefix": "2905", "rule": "CTH"},
        ]
    )
    assert run(a, "290512").rule is OriginRule.RVC
    assert run(a, "290519").rule is OriginRule.CTH


def test_no_matching_rule_raises() -> None:
    with pytest.raises(NoRuleError) as err:
        run(agreement(), "840710")
    assert err.value.hs_code == "840710"


def test_price_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        run(agreement(), "290511", price=Decimal(0))


def test_same_inputs_give_the_same_result() -> None:
    a = agreement()
    items = (inp("271121", "40000"), inp("290519", "5000", origin="LK"))
    assert run(a, "290511", *items) == run(a, "290511", *items)


# ---------------------------------------------------------------- formatting helpers


def test_number_formats() -> None:
    assert plain(Decimal("40.0000")) == "40"
    assert plain(Decimal("40.5000")) == "40.5"
    assert plain(Decimal("100000.0000")) == "100000"
    assert plain(Decimal("0.0000")) == "0"
    assert pct_down(Decimal("39.999")) == "39.99"
    assert pct_up(Decimal("10.001")) == "10.01"
    assert dotted("2905") == "2905"
    assert dotted("290511") == "2905.11"
