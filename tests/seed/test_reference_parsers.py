"""Row parsers and validators for the reference CSVs (hermetic)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.reference_constants import PortFunction
from app.seed.reference import (
    CountryRow,
    CurrencyRow,
    HsHeadingRow,
    ImdgClassRow,
    IncotermRow,
    PortRow,
    UnitRow,
    parse_port_functions,
)

F = PortFunction


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("1-------", {F.SEAPORT}),
        ("12345---", {F.SEAPORT, F.RAIL, F.ROAD, F.AIRPORT}),
        ("-23--6--", {F.RAIL, F.ROAD, F.ICD}),
        ("---4----", {F.AIRPORT}),
        ("0-------", set()),
        ("----5-7B", set()),
        ("1234567B", {F.SEAPORT, F.RAIL, F.ROAD, F.AIRPORT, F.ICD}),
    ],
)
def test_parse_port_functions(code: str, expected: set[PortFunction]) -> None:
    assert parse_port_functions(code) == expected


@pytest.mark.parametrize("code", ["", "1---", "1--------"])
def test_parse_port_functions_needs_eight_positions(code: str) -> None:
    with pytest.raises(ValueError, match="8 positions"):
        parse_port_functions(code)


def _port(**over: str) -> dict[str, str]:
    row = {
        "unlocode": "DEHAM",
        "name": "Hamburg",
        "name_ascii": "Hamburg",
        "country_code": "DE",
        "subdivision": "HH",
        "function_code": "12345---",
        "iata_code": "",
        "status": "AF",
        "latitude": "53.51667",
        "longitude": "9.93333",
        "coordinates_source": "unlocode",
    }
    return row | over


def test_port_row_to_record_derives_function_flags_and_blanks() -> None:
    record = PortRow.model_validate(_port()).to_record()
    assert record["is_seaport"] is True
    assert record["is_airport"] is True
    assert record["is_icd"] is False
    assert record["iata_code"] is None
    assert record["latitude"] == Decimal("53.51667")
    assert record["coordinates_source"] == "unlocode"


def test_port_row_folds_the_search_name() -> None:
    record = PortRow.model_validate(
        _port(unlocode="SEGOT", country_code="SE", name="Göteborg", name_ascii="Göteborg")
    ).to_record()
    assert record["name"] == "Göteborg"
    assert record["name_ascii"] == "Goteborg"


def test_port_without_coordinates_is_valid() -> None:
    row = PortRow.model_validate(_port(latitude="", longitude="", coordinates_source=""))
    assert row.latitude is None
    assert row.to_record()["coordinates_source"] is None


@pytest.mark.parametrize(
    "over",
    [
        {"unlocode": "DEHA"},
        {"unlocode": "deham"},
        {"unlocode": "DEHA1"},  # digits 0 and 1 are not used in UN/LOCODE
        {"country_code": "NL"},  # code must start with the country
        {"latitude": "91.00000"},
        {"longitude": "-180.50000"},
        {"latitude": "53.516671"},  # more precision than the column keeps
        {"latitude": ""},  # half a coordinate
        {"coordinates_source": ""},
        {"coordinates_source": "guess"},
        {"function_code": "12345"},
        {"subdivision": "-"},
        {"name": ""},
        {"extra": "x"},
    ],
)
def test_port_row_rejects(over: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        PortRow.model_validate(_port(**over))


def test_currency_row() -> None:
    row = CurrencyRow.model_validate(
        {"code": "XAU", "numeric": "959", "name": "Gold", "minor_units": ""}
    )
    assert row.minor_units is None
    with pytest.raises(ValidationError):
        CurrencyRow.model_validate(
            {"code": "US", "numeric": "840", "name": "x", "minor_units": "2"}
        )
    with pytest.raises(ValidationError):
        CurrencyRow.model_validate(
            {"code": "USD", "numeric": "840", "name": "x", "minor_units": "5"}
        )


def _country(**over: str) -> dict[str, str]:
    row = {
        "iso2": "IN",
        "iso3": "IND",
        "numeric": "356",
        "name": "India",
        "region": "Asia",
        "subregion": "Southern Asia",
        "default_currency": "INR",
        "eu_member": "false",
        "phone_prefix": "+91",
    }
    return row | over


def test_country_row_parses_booleans_and_blanks() -> None:
    row = CountryRow.model_validate(_country(eu_member="true", numeric="", phone_prefix="+1-809"))
    assert row.eu_member is True
    assert row.numeric is None
    assert row.key() == ("IN",)


@pytest.mark.parametrize(
    "over", [{"iso2": "IND"}, {"iso3": "IN"}, {"phone_prefix": "91"}, {"default_currency": "inr"}]
)
def test_country_row_rejects(over: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        CountryRow.model_validate(_country(**over))


def test_unit_base_must_have_factor_one() -> None:
    ok = {
        "code": "KGM",
        "name": "kilogram",
        "symbol": "kg",
        "kind": "weight",
        "factor_to_base": "1",
        "is_base": "true",
    }
    assert UnitRow.model_validate(ok).to_record()["kind"] == "weight"
    with pytest.raises(ValidationError, match="base unit"):
        UnitRow.model_validate(ok | {"factor_to_base": "1000"})
    with pytest.raises(ValidationError):
        UnitRow.model_validate(ok | {"factor_to_base": "0", "is_base": "false"})
    with pytest.raises(ValidationError):
        UnitRow.model_validate(ok | {"kind": "time"})


def test_unit_without_fixed_factor() -> None:
    row = UnitRow.model_validate(
        {
            "code": "SET",
            "name": "set",
            "symbol": "",
            "kind": "count",
            "factor_to_base": "",
            "is_base": "false",
        }
    )
    assert row.factor_to_base is None


@pytest.mark.parametrize(
    ("code", "number", "parent", "valid"),
    [
        ("3", "3", "", True),
        ("2.1", "2", "2", True),
        ("2.1", "2", "", False),  # a division needs its class as parent
        ("3", "3", "3", False),  # a class has no parent
        ("2.1", "3", "3", False),  # code and class disagree
        ("1.7", "1", "1", False),
    ],
)
def test_imdg_hierarchy(code: str, number: str, parent: str, valid: bool) -> None:
    raw = {
        "code": code,
        "class_number": number,
        "parent_code": parent,
        "name": "n",
        "description": "d",
    }
    if valid:
        ImdgClassRow.model_validate(raw)
    else:
        with pytest.raises(ValidationError):
            ImdgClassRow.model_validate(raw)


def test_hs_heading_must_sit_in_its_chapter() -> None:
    HsHeadingRow.model_validate({"code": "0910", "chapter_code": "09", "description": "Spices"})
    with pytest.raises(ValidationError, match="chapter"):
        HsHeadingRow.model_validate({"code": "0910", "chapter_code": "08", "description": "x"})


def test_incoterm_record_stores_enum_values() -> None:
    row = IncotermRow.model_validate(
        {
            "code": "FOB",
            "name": "Free On Board",
            "version": "2020",
            "transport_scope": "sea_only",
            "place_type": "port_of_shipment",
            "risk_transfer": "r",
            "cost_transfer": "c",
            "sort_order": "9",
        }
    )
    assert row.to_record()["transport_scope"] == "sea_only"
    with pytest.raises(ValidationError):
        IncotermRow.model_validate(row.model_dump(mode="json") | {"transport_scope": "air"})
