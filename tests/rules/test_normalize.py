"""Normalisers behind the check operators."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.rules.checks import normalize as n


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Busan Textile Co., Ltd.", "BUSAN TEXTILE CO LTD"),
        ("Busan Textile Company Limited", "Busan Textile Co. Ltd"),
        ("Meridian Exports Pvt. Ltd.", "MERIDIAN EXPORTS PRIVATE LIMITED"),
        ("Rhein Chemie GmbH", "RHEIN CHEMIE G.M.B.H."),
        ("Al Noor Trading L.L.C.", "AL NOOR TRADING LLC"),
        ("Société Générale S.A.", "SOCIETE GENERALE SA"),
        ("Smith & Sons Inc", "Smith and Sons Incorporated"),
        ("  Acme\nTrading   Corp ", "ACME TRADING CORPORATION"),
        ("Østerby Handel AB", "Osterby Handel AB"),
    ],
)
def test_equivalent_names_normalise_equal(a: str, b: str) -> None:
    assert n.normalize_text(a) == n.normalize_text(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Busan Textile Co., Ltd.", "Busan Textile Corp."),
        ("Meridian Exports Pvt Ltd", "Meridian Exports LLP"),
        ("Rhein Chemie GmbH", "Rhein Chemie AG"),
        ("Al Noor Trading LLC", "Al Nour Trading LLC"),
    ],
)
def test_different_entities_stay_different(a: str, b: str) -> None:
    assert n.normalize_text(a) != n.normalize_text(b)


def test_legal_forms_are_canonical_anywhere_and_dropped_only_at_line_end() -> None:
    assert n.normalize_text("East India Company Traders Ltd") == "EAST INDIA CO TRADERS LTD"
    assert (
        n.normalize_text("East India Company Traders Ltd\n5 Road", drop_legal_form=True)
        == "EAST INDIA CO TRADERS 5 ROAD"
    )


def test_drop_legal_form() -> None:
    assert n.normalize_text("Acme Trading Co., Ltd.", drop_legal_form=True) == "ACME TRADING"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (12500, Decimal(12500)),
        (Decimal("1.5"), Decimal("1.5")),
        ("12,500.00 KGS", Decimal("12500.00")),
        ("NET WT 980.5 KG", Decimal("980.5")),
        ("1 250", Decimal(1250)),
        (".5", Decimal("0.5")),
        ("-3", Decimal(-3)),
        ("no number", None),
        (True, None),
        (None, None),
        (["1"], None),
    ],
)
def test_parse_decimal(raw: object, expected: Decimal | None) -> None:
    assert n.parse_decimal(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-11-12", date(2026, 11, 12)),
        ("2026-11-12T10:00:00Z", date(2026, 11, 12)),
        ("12 NOV 2026", date(2026, 11, 12)),
        ("12-Nov-2026", date(2026, 11, 12)),
        ("Nov 12, 2026", date(2026, 11, 12)),
        ("November 12th 2026", date(2026, 11, 12)),
        ("261112", date(2026, 11, 12)),
        (date(2026, 1, 1), date(2026, 1, 1)),
        ("12/11/2026", None),  # ambiguous: refused
        ("31 FEB 2026", None),
        ("2026-13-01", None),
        ("12 FOO 2026", None),
        (20261112, None),
    ],
)
def test_parse_date(raw: object, expected: date | None) -> None:
    assert n.parse_date(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        ("yes", True),
        ("CLEAN", True),
        ("no", False),
        ("claused", False),
        ("x", None),
        (1, None),
    ],
)
def test_parse_bool(raw: object, expected: bool | None) -> None:
    assert n.parse_bool(raw) is expected


def test_codes_and_lists() -> None:
    assert n.digits_only("5205.23.10") == "52052310"
    assert n.upper_strip_space(" de ham ") == "DEHAM"
    assert n.alnum_upper("De-Ham") == "DEHAM"
    assert n.container_id("mscu 123456-5") == "MSCU1234565"
    assert n.as_list("A, B;C\nD") == ["A", " B", "C", "D"]
    assert n.as_list(["x", "y"]) == ["x", "y"]
    assert n.as_list(3) is None
    assert n.tokens("Acetone, 99.5%") == ["ACETONE", "99", "5"]
