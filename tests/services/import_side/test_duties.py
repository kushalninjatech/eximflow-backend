"""The import levy formula (#93, BM-114), table driven and hermetic: customs value additions and
their apportionment, the levies in the pack's order, rounding to minor units, entered overrides."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.core.constants import DutySource
from app.packs.facts import (
    CUSTOMS_VALUE,
    CustomsValueRule,
    ImportLevy,
    ValueBasis,
    verified,
)
from app.packs.in_.facts import CUSTOMS_VALUE_RULES
from app.services.import_side.duties import (
    ComputedLine,
    DutyError,
    LineInput,
    additions_needed,
    apportion,
    compute_levies,
    customs_values,
)

IN_RULE = CUSTOMS_VALUE_RULES[0]
D = Decimal


def line(value: str, n: int = 1, **rates: str) -> LineInput:
    return LineInput(
        line_id=uuid.uuid4(), line_no=n, customs_value=D(value), levy_rates=dict(rates)
    )


def amounts(computed: ComputedLine) -> dict[str, Decimal]:
    return {levy.levy_code: levy.amount for levy in computed.levies}


def simple_rule(*levies: ImportLevy) -> CustomsValueRule:
    return CustomsValueRule(
        basis=ValueBasis.CIF,
        description="Synthetic",
        legal_basis="Synthetic act",
        levies=levies,
        provenance=verified("https://example.test/rule"),
    )


def levy(code: str, *, base: tuple[str, ...] = (CUSTOMS_VALUE,), **kw: object) -> ImportLevy:
    return ImportLevy(
        code=code,
        name=f"Levy {code}",
        base=base,
        provenance=verified("https://example.test/levy"),
        **kw,  # type: ignore[arg-type]
    )


def test_ac1_india_levies_in_order() -> None:
    first = line("1000000", BCD="7.5", IGST="18")
    [result] = compute_levies(IN_RULE, "INR", [first], {}, export_country="DE")
    assert [x.levy_code for x in result.levies] == ["BCD", "SWS", "IGST"]
    assert amounts(result) == {
        "BCD": D("75000.00"),
        "SWS": D("7500.00"),
        "IGST": D("194850.00"),
    }
    bcd, sws, igst = result.levies
    assert (bcd.base_amount, bcd.rate) == (D("1000000"), D("7.5"))
    assert (sws.base_amount, sws.rate) == (D("75000"), D("10"))  # the pack's own rate
    assert (igst.base_amount, igst.rate) == (D("1082500"), D("18"))
    assert {x.source for x in result.levies} == {DutySource.PACK}
    # what the pack says about recovery, not what we assume
    assert [x.recoverable for x in result.levies] == [x.recoverable for x in IN_RULE.levies]


def test_ac2_additions_by_basis() -> None:
    assert additions_needed(ValueBasis.CIF, "FOB") == ("freight", "insurance")
    assert additions_needed(ValueBasis.CIF, "CFR") == ("insurance",)
    assert additions_needed(ValueBasis.CIF, "CIF") == ()
    assert additions_needed(ValueBasis.CIF, None) == ()
    assert additions_needed(ValueBasis.CFR, "FOB") == ("freight",)
    assert additions_needed(ValueBasis.CFR, "CFR") == ()
    assert additions_needed(ValueBasis.FOB, "FOB") == ()


def test_ac2_additions_are_apportioned_by_value() -> None:
    values = customs_values([D("600000"), D("400000")], D("60000"), "INR")
    assert values == [D("636000.00"), D("424000.00")]


@pytest.mark.parametrize(
    ("total", "weights", "currency"),
    [
        ("100.01", ["1", "1", "1"], "INR"),
        ("10", ["1", "2", "3"], "JPY"),
        ("1.001", ["5", "5", "5", "5", "5", "5", "5"], "KWD"),
        ("0.01", ["1", "1"], "INR"),
    ],
)
def test_ac2_shares_add_up_exactly_with_the_remainder_on_the_last_line(
    total: str, weights: list[str], currency: str
) -> None:
    shares = apportion(D(total), [D(w) for w in weights], currency)
    assert sum(shares) == D(total)
    assert len(shares) == len(weights)
    # every line but the last is a whole number of minor units
    digits = {"INR": 2, "JPY": 0, "KWD": 3}[currency]
    for share in shares[:-1]:
        assert share == share.quantize(D(1).scaleb(-digits))


def test_apportion_with_no_value_puts_it_all_on_the_last_line() -> None:
    assert apportion(D("50"), [D(0), D(0)], "INR") == [D(0), D("50")]
    assert apportion(D("50"), [], "INR") == []


def test_ac3_a_levy_without_a_rate_names_the_line_and_levy() -> None:
    with pytest.raises(DutyError) as raised:
        compute_levies(
            IN_RULE,
            "INR",
            [line("1000", 1, BCD="5", IGST="18"), line("1000", 2, IGST="18")],
            {},
            export_country=None,
        )
    assert raised.value.code == "levy_rate_missing"
    assert raised.value.params["line_no"] == 2
    assert raised.value.params["levy"] == "BCD"


@pytest.mark.parametrize("bad", ["", "  ", "abc", "-1", "1001", "NaN"])
def test_ac3_an_unusable_entered_rate_is_refused(bad: str) -> None:
    code = "levy_rate_missing" if not bad.strip() else "levy_rate_invalid"
    with pytest.raises(DutyError) as raised:
        compute_levies(IN_RULE, "INR", [line("1000", BCD=bad)], {}, export_country=None)
    assert raised.value.code == code


@pytest.mark.parametrize(
    ("currency", "value", "rate", "expected"),
    [
        ("INR", "10.00", "0.25", "0.03"),  # 0.025 rounds half up, not to even
        ("INR", "33.33", "7.5", "2.50"),
        ("JPY", "1000", "0.25", "3"),  # 2.5 -> 3
        ("JPY", "999", "0.5", "5"),  # 4.995 -> 5
        ("KWD", "100.123", "1", "1.001"),  # three decimals kept
        ("KWD", "33.333", "7.5", "2.500"),
        ("KWD", "0.500", "0.1", "0.001"),  # 0.0005 -> 0.001
    ],
)
def test_ac4_rounding_half_up_to_the_currency_minor_unit(
    currency: str, value: str, rate: str, expected: str
) -> None:
    rule = simple_rule(levy("BCD"))
    [result] = compute_levies(rule, currency, [line(value, BCD=rate)], {}, export_country=None)
    assert result.levies[0].amount == D(expected)
    assert result.levies[0].amount.as_tuple().exponent == D(expected).as_tuple().exponent


def test_ac4_each_line_is_rounded_and_the_total_is_the_sum_of_rounded_lines() -> None:
    rule = simple_rule(levy("BCD"))
    lines = [line("10.00", n, BCD="0.25") for n in (1, 2, 3)]
    computed = compute_levies(rule, "INR", lines, {}, export_country=None)
    assert [amounts(c)["BCD"] for c in computed] == [D("0.03")] * 3
    assert sum(amounts(c)["BCD"] for c in computed) == D("0.09")  # not round(0.075)


def test_ac5_an_override_wins_and_feeds_later_levies() -> None:
    target = line("1000000", BCD="7.5", IGST="18")
    [result] = compute_levies(
        IN_RULE, "INR", [target], {(target.line_id, "BCD"): D("0")}, export_country=None
    )
    assert amounts(result) == {"BCD": D("0"), "SWS": D("0.00"), "IGST": D("180000.00")}
    bcd = result.levies[0]
    assert (bcd.source, bcd.rate) == (DutySource.ENTERED, None)
    assert result.levies[1].source is DutySource.PACK


def test_an_override_needs_no_entered_rate() -> None:
    target = line("1000")  # no rates at all
    overrides = {(target.line_id, "BCD"): D("10"), (target.line_id, "IGST"): D("5")}
    [result] = compute_levies(IN_RULE, "INR", [target], overrides, export_country=None)
    assert amounts(result)["BCD"] == D("10")
    assert amounts(result)["IGST"] == D("5")


def test_a_pack_rate_beats_the_entered_one() -> None:
    [result] = compute_levies(
        IN_RULE, "INR", [line("1000", BCD="5", SWS="99", IGST="0")], {}, export_country=None
    )
    assert result.levies[1].rate == D("10")


def test_a_base_uplift_widens_the_base_but_is_never_a_line() -> None:
    rule = simple_rule(
        levy("DUTY"),
        levy(
            "VAT",
            base=(CUSTOMS_VALUE, "DUTY"),
            rate=D("15"),
            base_uplift=D("10"),
            uplift_exempt_origins=("DE",),
            uplift_exempt_when="origin",
        ),
    )
    plain = LineInput(uuid.uuid4(), 1, D("1000"), {"DUTY": "10"}, origin="CN")
    exempt = LineInput(uuid.uuid4(), 2, D("1000"), {"DUTY": "10"}, origin="DE")
    first, second = compute_levies(rule, "ZAR", [plain, exempt], {}, export_country=None)
    assert [x.levy_code for x in first.levies] == ["DUTY", "VAT"]
    assert first.levies[1].base_amount == D("1200")  # 1000 + 100 duty + 10 % uplift
    assert first.levies[1].amount == D("180.00")
    assert second.levies[1].base_amount == D("1100")
    assert second.levies[1].amount == D("165.00")


def test_a_rule_with_no_levies_computes_nothing() -> None:
    [result] = compute_levies(simple_rule(), "INR", [line("1000")], {}, export_country=None)
    assert result.levies == []
