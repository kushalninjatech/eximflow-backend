"""Incoterms 2020 rules, named places and transport modes."""

from __future__ import annotations

import pytest

from app.validators.codes import ValidationCode
from app.validators.incoterms import (
    INCOTERMS_2020,
    LEGACY_TERMS,
    IncotermUse,
    PlaceKind,
    TransportMode,
    includes_insurance,
    includes_main_carriage,
    parse_incoterm,
    validate_incoterm,
)

ANY_MODE = ["EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP"]
SEA_ONLY = ["FAS", "FOB", "CFR", "CIF"]


def test_eleven_rules() -> None:
    assert sorted(INCOTERMS_2020) == sorted(ANY_MODE + SEA_ONLY)


@pytest.mark.parametrize("term", ANY_MODE)
@pytest.mark.parametrize("mode", list(TransportMode))
def test_any_mode_rules_accept_every_mode(term: str, mode: TransportMode) -> None:
    r = validate_incoterm(term.lower(), "Synthetic Town", mode=mode, containerised=True)
    assert r.ok
    assert not r.warnings
    assert r.value is not None
    assert r.value.code == term


@pytest.mark.parametrize("term", SEA_ONLY)
@pytest.mark.parametrize("mode", [TransportMode.SEA, TransportMode.INLAND_WATERWAY])
def test_sea_rules_accept_sea_modes(term: str, mode: TransportMode) -> None:
    assert validate_incoterm(term, "Port of Synthetica", mode=mode, place_is_port=True).ok


@pytest.mark.parametrize(
    ("term", "replacement"), [("FAS", "FCA"), ("FOB", "FCA"), ("CFR", "CPT"), ("CIF", "CIP")]
)
@pytest.mark.parametrize(
    "mode", [TransportMode.AIR, TransportMode.ROAD, TransportMode.RAIL, TransportMode.MULTIMODAL]
)
def test_sea_rules_reject_other_modes(term: str, replacement: str, mode: TransportMode) -> None:
    r = validate_incoterm(term, "Somewhere", mode=mode)
    assert r.code is ValidationCode.INCOTERM_SEA_ONLY
    assert replacement in (r.message or "")


@pytest.mark.parametrize("term", SEA_ONLY)
def test_sea_rules_need_a_port(term: str) -> None:
    r = validate_incoterm(term, "Inland Depot", place_is_port=False)
    assert r.code is ValidationCode.INCOTERM_PORT_REQUIRED


@pytest.mark.parametrize("term", ANY_MODE + SEA_ONLY)
@pytest.mark.parametrize("place", [None, "", "   "])
def test_named_place_required(term: str, place: str | None) -> None:
    assert validate_incoterm(term, place).code is ValidationCode.INCOTERM_PLACE_REQUIRED


def test_named_place_optional_when_asked() -> None:
    assert validate_incoterm("FOB", None, require_place=False).ok


@pytest.mark.parametrize("term", SEA_ONLY)
def test_container_hint_is_a_warning(term: str) -> None:
    r = validate_incoterm(term, "Port", mode=TransportMode.SEA, containerised=True)
    assert r.ok
    assert r.warnings[0].code is ValidationCode.INCOTERM_CONTAINER_HINT


def test_several_issues_reported_together() -> None:
    r = validate_incoterm("CIF", "", mode=TransportMode.AIR, place_is_port=False)
    assert r.codes == (
        ValidationCode.INCOTERM_PLACE_REQUIRED,
        ValidationCode.INCOTERM_SEA_ONLY,
        ValidationCode.INCOTERM_PORT_REQUIRED,
    )


@pytest.mark.parametrize(("term", "replacement"), list(LEGACY_TERMS.items()))
def test_legacy_terms(term: str, replacement: str) -> None:
    r = validate_incoterm(term, "Place")
    assert r.code is ValidationCode.INCOTERM_LEGACY
    assert replacement in (r.message or "")


@pytest.mark.parametrize(("raw", "code"), [("", ValidationCode.REQUIRED), ("FOT", ValidationCode.INCOTERM_UNKNOWN), ("XYZ", ValidationCode.INCOTERM_UNKNOWN)])  # fmt: skip
def test_unknown(raw: str, code: ValidationCode) -> None:
    assert validate_incoterm(raw, "x").code is code


@pytest.mark.parametrize(
    ("term", "carriage", "insurance", "place"),
    [
        ("EXW", False, False, PlaceKind.PLACE),
        ("FCA", False, False, PlaceKind.PLACE),
        ("FAS", False, False, PlaceKind.PORT_OF_SHIPMENT),
        ("FOB", False, False, PlaceKind.PORT_OF_SHIPMENT),
        ("CFR", True, False, PlaceKind.PORT_OF_DESTINATION),
        ("CIF", True, True, PlaceKind.PORT_OF_DESTINATION),
        ("CPT", True, False, PlaceKind.PLACE_OF_DESTINATION),
        ("CIP", True, True, PlaceKind.PLACE_OF_DESTINATION),
        ("DAP", True, False, PlaceKind.PLACE_OF_DESTINATION),
        ("DPU", True, False, PlaceKind.PLACE_OF_DESTINATION),
        ("DDP", True, False, PlaceKind.PLACE_OF_DESTINATION),
    ],
)
def test_cost_split(term: str, carriage: bool, insurance: bool, place: PlaceKind) -> None:
    assert includes_main_carriage(term.lower()) is carriage
    assert includes_insurance(term) is insurance
    assert INCOTERMS_2020[term].place is place


def test_unknown_terms_include_nothing() -> None:
    assert not includes_main_carriage("XYZ")
    assert not includes_insurance("XYZ")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("CIF Rotterdam Incoterms® 2020", IncotermUse("CIF", "Rotterdam", "2020")),
        ("FOB Nhava Sheva", IncotermUse("FOB", "Nhava Sheva", None)),
        ("fob, Mundra (Incoterms 2020)", IncotermUse("FOB", "Mundra", "2020")),
        ("DAP: Synthetic Warehouse, Lagos", IncotermUse("DAP", "Synthetic Warehouse, Lagos", None)),
        ("EXW", IncotermUse("EXW", None, None)),
        ("C&F Jebel Ali", IncotermUse("C&F", "Jebel Ali", None)),
        ("DDP Hamburg Incoterms 2010", IncotermUse("DDP", "Hamburg", "2010")),
    ],
)
def test_parse(text: str, expected: IncotermUse) -> None:
    assert parse_incoterm(text) == expected


@pytest.mark.parametrize("text", ["", "12 Rotterdam", "F"])
def test_parse_failures(text: str) -> None:
    assert parse_incoterm(text) is None


def test_parsed_legacy_alias_validates_to_replacement() -> None:
    use = parse_incoterm("C&F Jebel Ali")
    assert use is not None
    assert validate_incoterm(use.term, use.named_place).code is ValidationCode.INCOTERM_LEGACY
