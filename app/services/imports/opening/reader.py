"""Read one row's values into typed values, collecting a `RowError` per problem (ADR 0112 §5).

Every method returns None (and records an error) when a value is there but unusable, and None
without an error when it is blank and not required, so a row reports all its problems at once.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import date
from decimal import Decimal

from app.core.integration_constants import ImportField
from app.core.order_constants import IncotermCode
from app.services.imports.parsing import (
    ParseError,
    parse_amount,
    parse_breaks,
    parse_choice,
    parse_containers,
    parse_date,
    parse_decimal,
    parse_percent,
    parse_quantity,
    parse_words,
)
from app.services.imports.values import (
    RowError,
    parse_bool,
    parse_country,
    parse_unit,
    row_error,
)
from app.validators.iso import validate_currency
from app.validators.locode import normalize_locode

F = ImportField
# NUMERIC(18,4) unit prices: not rounded to the currency's minor unit (ADR 0023 §1).
PRICE_PLACES = 4


class RowReader:
    def __init__(self, values: Mapping[ImportField, str]) -> None:
        self.values = values
        self.errors: list[RowError] = []

    # ---------------------------------------------------------------- basics

    def has(self, field: ImportField) -> bool:
        return bool(self.values.get(field, "").strip())

    def fail(self, field: ImportField | None, code: str, **params: object) -> None:
        self.errors.append(row_error(field, code, **params))

    def _parse_error(self, field: ImportField, exc: ParseError) -> None:
        self.fail(field, exc.code, **exc.params)

    def _missing(self, field: ImportField, required: bool) -> bool:
        if self.has(field):
            return False
        if required:
            self.fail(field, "required")
        return True

    def text(self, field: ImportField, *, required: bool = False, max_len: int = 500) -> str | None:
        if self._missing(field, required):
            return None
        value = " ".join(self.values[field].split())
        if len(value) > max_len:
            self.fail(field, "too_long", limit=max_len)
            return None
        return value

    # ---------------------------------------------------------------- numbers and dates

    def date(self, field: ImportField, *, required: bool = False) -> date | None:
        if self._missing(field, required):
            return None
        try:
            return parse_date(self.values[field])
        except ParseError as exc:
            self._parse_error(field, exc)
            return None

    def amount(
        self,
        field: ImportField,
        currency: str | None,
        *,
        required: bool = False,
        allow_zero: bool = False,
    ) -> Decimal | None:
        """Money in `currency` (no currency known yet: only checked as a positive number)."""
        if self._missing(field, required):
            return None
        raw = self.values[field]
        try:
            if currency is None:
                value = parse_decimal(raw)
                if value < 0 or (value == 0 and not allow_zero):
                    raise ParseError("not_positive", value=raw.strip())
                return value
            return parse_amount(raw, currency, allow_zero)
        except ParseError as exc:
            self._parse_error(field, exc)
            return None

    def quantity(self, field: ImportField, *, required: bool = False) -> Decimal | None:
        if self._missing(field, required):
            return None
        try:
            return parse_quantity(self.values[field])
        except ParseError as exc:
            self._parse_error(field, exc)
            return None

    def zero_or_quantity(self, field: ImportField) -> Decimal:
        """A quantity that may be 0 (blank means 0)."""
        if not self.has(field):
            return Decimal(0)
        raw = self.values[field]
        try:
            value = parse_decimal(raw)
        except ParseError as exc:
            self._parse_error(field, exc)
            return Decimal(0)
        if value == 0:
            return value
        try:
            return parse_quantity(raw)
        except ParseError as exc:
            self._parse_error(field, exc)
            return Decimal(0)

    def price(self, field: ImportField, *, required: bool = False) -> Decimal | None:
        """A unit price: not negative, at most 4 decimals."""
        if self._missing(field, required):
            return None
        raw = self.values[field]
        try:
            value = parse_decimal(raw)
        except ParseError as exc:
            self._parse_error(field, exc)
            return None
        if value < 0:
            self.fail(field, "not_positive", value=raw.strip())
            return None
        if value.as_tuple().exponent < -PRICE_PLACES:  # type: ignore[operator]
            self.fail(field, "out_of_range", low=0, high="4 decimals")
            return None
        return value

    def percent(self, field: ImportField) -> Decimal | None:
        if self._missing(field, False):
            return None
        try:
            return parse_percent(self.values[field])
        except ParseError as exc:
            self._parse_error(field, exc)
            return None

    def whole(self, field: ImportField, low: int, high: int) -> int | None:
        if self._missing(field, False):
            return None
        raw = self.values[field]
        try:
            value = parse_decimal(raw)
        except ParseError as exc:
            self._parse_error(field, exc)
            return None
        if value != value.to_integral_value() or not low <= value <= high:
            self.fail(field, "out_of_range", low=low, high=high)
            return None
        return int(value)

    # ---------------------------------------------------------------- codes and words

    def currency(self, field: ImportField, *, required: bool = False) -> str | None:
        if self._missing(field, required):
            return None
        raw = self.values[field].strip()
        result = validate_currency(raw.upper(), tradable=True)
        if not result.ok or result.value is None:
            self.fail(field, "currency_unknown", value=raw)
            return None
        return result.value

    def incoterm(self, field: ImportField, *, required: bool = False) -> IncotermCode | None:
        if self._missing(field, required):
            return None
        raw = self.values[field].strip()
        code = raw.upper().split()[0] if raw.split() else ""
        try:
            return IncotermCode(code)
        except ValueError:
            self.fail(field, "incoterm_unknown", value=raw)
            return None

    def country(self, field: ImportField, *, required: bool = False) -> str | None:
        if self._missing(field, required):
            return None
        raw = self.values[field].strip()
        country = parse_country(raw)
        if country is None:
            self.fail(field, "country_unknown", value=raw)
        return country

    def countries(self, field: ImportField) -> list[str]:
        if not self.has(field):
            return []
        out: list[str] = []
        for part in self.values[field].replace(";", ",").split(","):
            if not part.strip():
                continue
            country = parse_country(part.strip())
            if country is None:
                self.fail(field, "country_unknown", value=part.strip())
            elif country not in out:
                out.append(country)
        return out

    def unit(self, field: ImportField) -> str | None:
        if self._missing(field, False):
            return None
        raw = self.values[field].strip()
        unit = parse_unit(raw)
        if unit is None:
            self.fail(field, "unit_unknown", value=raw)
        return unit

    def boolean(self, field: ImportField, *, default: bool) -> bool:
        if not self.has(field):
            return default
        raw = self.values[field].strip()
        flag = parse_bool(raw)
        if flag is None:
            self.fail(field, "not_yes_no", value=raw)
            return default
        return flag

    def choice[T](
        self,
        field: ImportField,
        words: Mapping[str, T],
        *,
        choices: str,
        required: bool = False,
    ) -> T | None:
        """One of `words` (keys in `parse_words` form); the error says `choices`."""
        if self._missing(field, required):
            return None
        try:
            return parse_choice(self.values[field], words)
        except ParseError as exc:
            self.fail(field, exc.code, choices=choices, **exc.params)
            return None

    def port(self, field: ImportField, known: Collection[str]) -> str | None:
        if self._missing(field, False):
            return None
        raw = self.values[field].strip()
        code = normalize_locode(raw)
        if len(code) != 5 or code not in known:
            self.fail(field, "port_unknown", value=raw)
            return None
        return code

    def containers(self, field: ImportField) -> list[str]:
        if not self.has(field):
            return []
        try:
            return parse_containers(self.values[field])
        except ParseError as exc:
            self._parse_error(field, exc)
            return []

    def breaks(self, field: ImportField) -> list[tuple[Decimal, Decimal]]:
        if not self.has(field):
            return []
        try:
            return parse_breaks(self.values[field])
        except ParseError as exc:
            self._parse_error(field, exc)
            return []


def same_value(a: str | None, b: str | None) -> bool:
    """Two cells say the same thing (case, spacing and punctuation ignored)."""
    return parse_words(a or "").replace(" ", "") == parse_words(b or "").replace(" ", "")
