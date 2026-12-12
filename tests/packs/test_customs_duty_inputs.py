"""#971 duty inputs on a declaration (BM-114, CUS-07): freight, insurance, per-line levy rates and
origin are accepted on import declarations of a pack with a customs valuation, validated and
normalised in the storage keys the duty computation (#93) reads; refused everywhere else."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.packs.base import DeclarationType
from app.packs.customs import (
    DUTY_DATA_KEYS,
    DUTY_LINE_KEYS,
    DeclarationInput,
    LineInput,
    declaration_type,
    duty_inputs_allowed,
    entered_levy_codes,
    split_duty_inputs,
    validate_declaration,
)
from app.packs.registry import get_pack

FREIGHT = {"amount": "40000", "currency": "inr"}

# (country, type, the levy code a person enters, a pack-rated levy code)
ALLOWED = [
    ("IN", "BILL_OF_ENTRY", "BCD", "SWS"),
    ("DE", "IMPORT_DECLARATION", "CUSTOMS_DUTY", "IMPORT_VAT"),
]
REFUSED = [("IN", "SHIPPING_BILL"), ("_global", "IMPORT_DECLARATION"), ("SG", "IMPORT_DECLARATION")]


def _type(country: str, code: str) -> DeclarationType:
    dtype = declaration_type(get_pack(country), code)
    assert dtype is not None
    return dtype


def _input(dtype: DeclarationType, data: dict[str, Any], line: dict[str, Any]) -> DeclarationInput:
    return DeclarationInput(
        direction=dtype.direction,
        base_currency="INR",
        data=data,
        lines=(LineInput(1, "Synthetic resin", data=line),),
    )


def _duty_issues(country: str, code: str, data: dict[str, Any], line: dict[str, Any]) -> set[Any]:
    """(path, code) of the issues on duty-input paths only (a pack's own required fields aside)."""
    dtype = _type(country, code)
    issues, _, _ = validate_declaration(get_pack(country), dtype, _input(dtype, data, line))
    duty = tuple(f"data.{k}" for k in DUTY_DATA_KEYS) + tuple(
        f"lines.1.data.{k}" for k in DUTY_LINE_KEYS
    )
    return {(i.field, i.code) for i in issues if i.field.startswith(duty)}


def test_allowed_on_imports_of_packs_with_a_customs_valuation() -> None:
    assert duty_inputs_allowed(get_pack("IN"), _type("IN", "BILL_OF_ENTRY"))
    assert duty_inputs_allowed(get_pack("AE"), _type("AE", "IMPORT_DECLARATION"))
    assert duty_inputs_allowed(get_pack("DE"), _type("DE", "IMPORT_DECLARATION"))
    assert not duty_inputs_allowed(get_pack("IN"), _type("IN", "SHIPPING_BILL"))
    assert not duty_inputs_allowed(get_pack("SG"), _type("SG", "IMPORT_DECLARATION"))
    assert not duty_inputs_allowed(get_pack("_global"), _type("_global", "IMPORT_DECLARATION"))


def test_entered_levy_codes_are_the_levies_without_a_pack_rate() -> None:
    assert entered_levy_codes(get_pack("IN")) == {"BCD", "IGST"}
    assert entered_levy_codes(get_pack("AE")) == frozenset()  # both pack-rated
    assert entered_levy_codes(get_pack("DE")) == {"CUSTOMS_DUTY"}
    assert entered_levy_codes(get_pack("SG")) == frozenset()


def test_split_duty_inputs() -> None:
    rest, reserved = split_duty_inputs({"boe_type": "x", "freight": FREIGHT}, DUTY_DATA_KEYS)
    assert rest == {"boe_type": "x"}
    assert reserved == {"freight": FREIGHT}


def test_inputs_are_normalised_into_the_storage_keys() -> None:
    dtype = _type("IN", "BILL_OF_ENTRY")
    d = _input(
        dtype,
        {"boe_type": "home_consumption", "freight": FREIGHT, "insurance": None},
        {"levy_rates": {"bcd": "7.5", "IGST": 18}, "origin_country": " cn "},
    )
    issues, data, lines = validate_declaration(get_pack("IN"), dtype, d)
    assert issues == ()
    assert data == {
        "boe_type": "home_consumption",
        "freight": {"amount": "40000", "currency": "INR"},
    }
    assert lines == ({"levy_rates": {"BCD": "7.5", "IGST": "18"}, "origin_country": "CN"},)


def test_empty_rates_store_nothing() -> None:
    dtype = _type("IN", "BILL_OF_ENTRY")
    issues, _, lines = validate_declaration(
        get_pack("IN"), dtype, _input(dtype, {}, {"levy_rates": {}})
    )
    assert issues == ()
    assert lines == ({},)


# Every row of the ticket's §2 issue table, across IN BoE, AE import, an EU member-state import,
# IN shipping bill and the `_global` import.
@pytest.mark.parametrize(("country", "code"), REFUSED)
def test_ac5_validation_table_refused_where_no_duty_applies(country: str, code: str) -> None:
    found = _duty_issues(
        country,
        code,
        {"freight": FREIGHT, "insurance": FREIGHT},
        {"levy_rates": {"BCD": "7.5"}, "origin_country": "CN"},
    )
    assert found == {
        ("data.freight", "field_unknown"),
        ("data.insurance", "field_unknown"),
        ("lines.1.data.levy_rates", "field_unknown"),
        ("lines.1.data.origin_country", "field_unknown"),
    }


@pytest.mark.parametrize(("country", "code", "entered", "rated"), ALLOWED)
def test_ac5_validation_table(country: str, code: str, entered: str, rated: str) -> None:
    # valid inputs: no issue on any duty path
    good = _duty_issues(
        country,
        code,
        {"freight": FREIGHT, "insurance": {"amount": "0", "currency": "USD"}},
        {"levy_rates": {entered.lower(): "1000"}, "origin_country": "cn"},
    )
    assert good == set()
    # malformed freight / insurance
    for bad in (
        "40000",
        {"amount": "40000"},
        {"amount": "-1", "currency": "INR"},
        {"amount": "abc", "currency": "INR"},
        {"amount": 1.5, "currency": "INR"},
        {"amount": "1", "currency": "RUPEES"},
        {"amount": "1", "currency": "ZZZ"},
        {"amount": "1", "currency": "INR", "extra": "x"},
    ):
        found = _duty_issues(country, code, {"freight": bad, "insurance": bad}, {})
        assert found == {("data.freight", "field_invalid"), ("data.insurance", "field_invalid")}
    # a pack-rated levy and an unknown code
    found = _duty_issues(country, code, {}, {"levy_rates": {rated: "10", "XYZ": "1"}})
    assert found == {
        (f"lines.1.data.levy_rates.{rated}", "levy_rate_unknown"),
        ("lines.1.data.levy_rates.XYZ", "levy_rate_unknown"),
    }
    # rates outside 0-1000, over 4 decimals, floats, booleans, text
    for rate in ("1000.5", "-1", -1, 7.5, True, "abc", "1.23456", "NaN"):
        found = _duty_issues(country, code, {}, {"levy_rates": {entered: rate}})
        assert found == {(f"lines.1.data.levy_rates.{entered}", "levy_rate_invalid")}, rate
    # rates that are not a map
    found = _duty_issues(country, code, {}, {"levy_rates": "7.5"})
    assert found == {("lines.1.data.levy_rates", "field_invalid")}
    # a code twice once upper-cased
    found = _duty_issues(country, code, {}, {"levy_rates": {entered: "1", entered.lower(): "2"}})
    assert found == {("lines.1.data.levy_rates", "field_invalid")}
    # origin: not an ISO alpha-2 country
    for origin in ("XX", "CHN", 12):
        found = _duty_issues(country, code, {}, {"origin_country": origin})
        assert found == {("lines.1.data.origin_country", "field_invalid")}


def test_ac5_validation_table_ae_has_no_rate_to_enter() -> None:
    found = _duty_issues(
        "AE",
        "IMPORT_DECLARATION",
        {"freight": {"amount": "100", "currency": "AED"}},
        {"levy_rates": {"CUSTOMS_DUTY": "5"}, "origin_country": "IN"},
    )
    assert found == {("lines.1.data.levy_rates.CUSTOMS_DUTY", "levy_rate_unknown")}


def test_trailing_zeros_count_as_the_same_rate() -> None:
    dtype = _type("IN", "BILL_OF_ENTRY")
    issues, _, lines = validate_declaration(
        get_pack("IN"), dtype, _input(dtype, {}, {"levy_rates": {"BCD": Decimal("7.500000")}})
    )
    assert issues == ()
    assert lines == ({"levy_rates": {"BCD": "7.500000"}},)
