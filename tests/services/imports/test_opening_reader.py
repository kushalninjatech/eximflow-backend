"""The row reader of the open-balance kinds (ADR 0112 §5): typed values, one error per problem,
blank values that aren't required are simply absent."""

from __future__ import annotations

from decimal import Decimal

from app.core.integration_constants import ImportField
from app.services.imports.opening.reader import RowReader, same_value

F = ImportField


def read(**values: str) -> RowReader:
    return RowReader({ImportField(k): v for k, v in values.items()})


def codes(reader: RowReader) -> list[tuple[str | None, str]]:
    return [(e.field.value if e.field else None, e.code) for e in reader.errors]


def test_text_and_length() -> None:
    reader = read(notes="  two   spaces ", applicant="x" * 11)
    assert reader.text(F.NOTES) == "two spaces"
    assert reader.text(F.APPLICANT, max_len=10) is None
    assert reader.text(F.ISSUING_BANK) is None
    assert reader.text(F.LC_NUMBER, required=True) is None
    assert codes(reader) == [("applicant", "too_long"), ("lc_number", "required")]


def test_amounts_without_a_known_currency_are_positive_numbers() -> None:
    reader = read(lc_amount="1,000.50", drawn_amount="-1", settled_amount="0")
    assert reader.amount(F.LC_AMOUNT, None) == Decimal("1000.50")
    assert reader.amount(F.DRAWN_AMOUNT, None) is None
    assert reader.amount(F.SETTLED_AMOUNT, None, allow_zero=True) == Decimal(0)
    assert codes(reader) == [("drawn_amount", "not_positive")]


def test_zero_or_quantity() -> None:
    reader = read(shipped_quantity="0", quantity="abc", moq="-3")
    assert reader.zero_or_quantity(F.SHIPPED_QUANTITY) == Decimal(0)
    assert reader.zero_or_quantity(F.QUANTITY) == Decimal(0)
    assert reader.zero_or_quantity(F.MOQ) == Decimal(0)
    assert reader.zero_or_quantity(F.UNIT_PRICE) == Decimal(0)
    assert codes(reader) == [("quantity", "not_a_number"), ("moq", "not_positive")]


def test_prices() -> None:
    reader = read(unit_price="2.12345", moq="x", invoice_amount="-1")
    assert reader.price(F.UNIT_PRICE) is None
    assert reader.price(F.MOQ) is None
    assert reader.price(F.INVOICE_AMOUNT) is None
    assert reader.price(F.FX_RATE) is None
    assert codes(reader) == [
        ("unit_price", "out_of_range"),
        ("moq", "not_a_number"),
        ("invoice_amount", "not_positive"),
    ]


def test_whole_numbers_and_percents() -> None:
    reader = read(presentation_days="21", payment_terms_days="1.5", tolerance_plus="x")
    assert reader.whole(F.PRESENTATION_DAYS, 0, 365) == 21
    assert reader.whole(F.PAYMENT_TERMS_DAYS, 0, 365) is None
    assert reader.percent(F.TOLERANCE_PLUS) is None
    assert reader.percent(F.TOLERANCE_MINUS) is None
    assert reader.whole(F.QUANTITY, 0, 1) is None
    assert codes(reader) == [
        ("payment_terms_days", "out_of_range"),
        ("tolerance_plus", "not_a_number"),
    ]
    bad = read(presentation_days="many")
    assert bad.whole(F.PRESENTATION_DAYS, 0, 365) is None
    assert codes(bad) == [("presentation_days", "not_a_number")]


def test_codes_and_words() -> None:
    reader = read(currency="usd", incoterm="cif hamburg", country="Atlantis", unit="bushels")
    assert reader.currency(F.CURRENCY) == "USD"
    assert reader.incoterm(F.INCOTERM) == "CIF"
    assert reader.country(F.COUNTRY) is None
    assert reader.unit(F.UNIT) is None
    assert reader.countries(F.COUNTRIES) == []
    assert reader.containers(F.CONTAINER_NUMBERS) == []
    assert reader.breaks(F.PRICE_BREAKS) == []
    assert reader.boolean(F.ACTIVE, default=True) is True
    assert codes(reader) == [("country", "country_unknown"), ("unit", "unit_unknown")]


def test_same_value() -> None:
    assert same_value("U.S.D.", "usd")
    assert same_value(None, "")
    assert not same_value("FOB", "CIF")
