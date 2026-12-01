"""Deterministic normalisers for canonical fields (test-first, parametrised)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import JsonValue

from app.core.document_constants import FieldDataType as T
from app.core.document_constants import FieldNormalizer as N
from app.core.field_normalizers import NormalizationError, normalize, parse_date, parse_decimal


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12450", "12450"),
        ("12,450.00", "12450.00"),
        ("12.450,00", "12450.00"),
        ("12 450,5", "12450.5"),
        ("1'234.5", "1234.5"),
        ("1,234", "1234"),
        ("1,5", "1.5"),
        ("1.234.567", "1234567"),
        ("-3.25", "-3.25"),
        ("USD 99.90", "99.90"),
        ("Total: 1,234,567.891", "1234567.891"),
    ],
)
def test_parse_decimal(raw: str, expected: str) -> None:
    assert parse_decimal(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "abc", "1,23,4", "1.23.4"])
def test_parse_decimal_rejects(raw: str) -> None:
    with pytest.raises(NormalizationError):
        parse_decimal(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-11-30", "2026-11-30"),
        ("2026/1/5", "2026-01-05"),
        ("30/11/2026", "2026-11-30"),
        ("11/30/2026", "2026-11-30"),
        ("05.05.2026", "2026-05-05"),
        ("30-Nov-2026", "2026-11-30"),
        ("30 November 2026", "2026-11-30"),
        ("1st Dec. 2026", "2026-12-01"),
        ("Nov 30, 2026", "2026-11-30"),
        ("SEPT 3 2026", "2026-09-03"),
    ],
)
def test_parse_date(raw: str, expected: str) -> None:
    assert parse_date(raw) == expected


@pytest.mark.parametrize(
    "raw", ["03/04/2026", "2026-02-30", "31 Foo 2026", "tomorrow", "2026", "13/13/2026"]
)
def test_parse_date_rejects_ambiguous_or_invalid(raw: str) -> None:
    with pytest.raises(NormalizationError):
        parse_date(raw)


@pytest.mark.parametrize(
    ("normalizer", "data_type", "raw", "expected"),
    [
        (
            N.UPPER_STRIP_PUNCT,
            T.TEXT,
            "Rhein Chemie Synthetic GmbH.",
            "RHEIN CHEMIE SYNTHETIC GMBH",
        ),
        (N.UPPER_STRIP_PUNCT, T.TEXT, "  Müller & Co., KG ", "MÜLLER CO KG"),
        (N.UPPER_STRIP_SPACE, T.CODE, "inv / 26 - 0042", "INV/26-0042"),
        (N.UPPER_COLLAPSE_WS, T.TEXT, "sodium\n bicarbonate", "SODIUM BICARBONATE"),
        (N.ADDRESS_NORM, T.ADDRESS, "12 Hafenstr.\nHamburg", "12 HAFENSTR. HAMBURG"),
        (N.UPPER, T.CODE, " cif ", "CIF"),
        (N.DIGITS_ONLY, T.CODE, "2836.30.00", "28363000"),
        (N.ISO_DATE, T.DATE, "30/11/2026", "2026-11-30"),
        (N.DECIMAL, T.NUMBER, "1,000.50", "1000.5"),
        (N.DECIMAL, T.NUMBER, "7.00", "7"),
        (N.PERCENT, T.NUMBER, "+/- 10 %", "10"),
        (N.INT, T.NUMBER, "1,200 bags", 1200),
        (N.MONEY, T.MONEY, "USD 12,345.6", {"amount": "12345.6000", "currency": "USD"}),
        (N.MONEY, T.MONEY, "€ 99", {"amount": "99.0000", "currency": "EUR"}),
        (N.MONEY, T.MONEY, "$ 99", {"amount": "99.0000", "currency": None}),
        (N.MONEY, T.MONEY, "1500", {"amount": "1500.0000", "currency": None}),
        (N.CURRENCY, T.CODE, "usd", "USD"),
        (N.CURRENCY, T.CODE, "₹", "INR"),
        (N.CURRENCY, T.CODE, "US$", None),
        (N.UNIT_TO_KG, T.NUMBER, "12,450.00 KGS", {"value": "12450", "unit": "KGM"}),
        (N.UNIT_TO_KG, T.NUMBER, "12.45 MT", {"value": "12450", "unit": "KGM"}),
        (N.UNIT_TO_KG, T.NUMBER, "100 lbs", {"value": "45.3592", "unit": "KGM"}),
        (N.UNIT_TO_KG, T.NUMBER, "500", {"value": "500", "unit": "KGM"}),
        (N.UNIT_TO_CBM, T.NUMBER, "28.5 CBM", {"value": "28.5", "unit": "MTQ"}),
        (N.UNIT_TO_CBM, T.NUMBER, "1000 cft", {"value": "28.3168", "unit": "MTQ"}),
        (N.UNIT_AWARE, T.NUMBER, "1,000 pcs", {"value": "1000", "unit_text": "PCS"}),
        (N.UNIT_AWARE, T.NUMBER, "1000", {"value": "1000", "unit_text": None}),
        (N.COUNTRY_TO_ISO2, T.CODE, "de", "DE"),
        (N.COUNTRY_TO_ISO2, T.CODE, "Germany", None),  # needs a lookup, not a guess
        (N.PORT_TO_UNLOCODE, T.CODE, "DE HAM", "DEHAM"),
        (N.PORT_TO_UNLOCODE, T.CODE, "Hamburg", None),
        (N.ISO6346_LIST, T.LIST, "MSCU 123456 7, tgbu1234560", ["MSCU1234567", "TGBU1234560"]),
        (N.ISO6346_LIST, T.LIST, "MSCU1234567 / MSCU1234567", ["MSCU1234567"]),
        (N.UPPER_LIST, T.LIST, "ml-1; ml-2\nml-1", ["ML-1", "ML-2"]),
        (N.BOOLEAN, T.BOOLEAN, "Yes", True),
        (N.BOOLEAN, T.BOOLEAN, "claused", False),
        (None, T.TEXT, "  free   text ", "free text"),
        (None, T.DATE, "2026-12-01", "2026-12-01"),
        (None, T.NUMBER, "3", "3"),
        (None, T.CODE, "ab c", "ABC"),
        (None, T.LIST, "a, b", ["A", "B"]),
        (None, T.BOOLEAN, "no", False),
        (None, T.MONEY, "EUR 5", {"amount": "5.0000", "currency": "EUR"}),
        (None, T.ADDRESS, "a\nb", "A B"),
    ],
)
def test_normalize(normalizer: N | None, data_type: T, raw: str, expected: JsonValue) -> None:
    assert normalize(normalizer, data_type, raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_empty_values_normalise_to_none(raw: str | None) -> None:
    assert normalize(N.ISO_DATE, T.DATE, raw) is None


@pytest.mark.parametrize(
    ("normalizer", "data_type", "raw", "message"),
    [
        (N.ISO_DATE, T.DATE, "soon", "date"),
        (N.DECIMAL, T.NUMBER, "n/a", "number"),
        (N.INT, T.NUMBER, "2.5", "whole number"),
        (N.UNIT_TO_KG, T.NUMBER, "12 tons", "kg, t or lb"),
        (N.UNIT_TO_CBM, T.NUMBER, "3 pallets", "cbm"),
        (N.ISO6346_LIST, T.LIST, "none", "container"),
        (N.BOOLEAN, T.BOOLEAN, "maybe", "yes or no"),
        (N.DIGITS_ONLY, T.CODE, "abc", "digit"),
        (N.CURRENCY, T.CODE, "dollars", "currency"),
    ],
)
def test_normalize_rejects_with_a_helpful_message(
    normalizer: N, data_type: T, raw: str, message: str
) -> None:
    with pytest.raises(NormalizationError, match=message):
        normalize(normalizer, data_type, raw)


def test_every_normalizer_is_handled() -> None:
    samples = {
        N.ISO_DATE: "2026-01-01",
        N.MONEY: "1",
        N.DECIMAL: "1",
        N.PERCENT: "1",
        N.INT: "1",
        N.UNIT_AWARE: "1",
        N.UNIT_TO_KG: "1",
        N.UNIT_TO_CBM: "1",
        N.ISO6346_LIST: "MSCU1234567",
        N.BOOLEAN: "yes",
        N.DIGITS_ONLY: "1",
        N.CURRENCY: "USD",
    }
    for normalizer in N:
        assert normalize(normalizer, T.TEXT, samples.get(normalizer, "x1")) is not None or (
            normalizer in (N.COUNTRY_TO_ISO2, N.PORT_TO_UNLOCODE)
        )
