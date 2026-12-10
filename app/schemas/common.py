"""Reusable constrained types for request/response schemas."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
)

_SCALE = Decimal("0.0001")


def _no_float(value: object) -> object:
    """JSON numbers arrive as floats and can't be exact; amounts and quantities must be strings."""
    if isinstance(value, float):
        raise ValueError('Send this as a string, like "1250.50", so it stays exact.')
    return value


def _fixed4(value: Decimal) -> str:
    return format(value.quantize(_SCALE), "f")


# Input: Decimal from a string or int, never a float. Output: always 4 decimal places, as a string,
# whether the value came from the database (NUMERIC(18,4)) or was just written.
DecimalIn = Annotated[Decimal, BeforeValidator(_no_float)]
Decimal4 = Annotated[Decimal, PlainSerializer(_fixed4, return_type=str, when_used="json")]


def _upper(value: object) -> object:
    """Codes are case-insensitive on input; normalise BEFORE the pattern check runs."""
    return value.strip().upper() if isinstance(value, str) else value


CountryCode = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z]{2}$")]
CurrencyCode = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z]{3}$")]
# E.164: + then up to 15 digits, no leading zero.
PhoneE164 = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+[1-9]\d{6,14}$")]
UnitCode = Annotated[
    str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9_-]{1,7}$")
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL.match(value) or len(value) > 320:
        raise ValueError("Enter a valid email address.")
    return value


def _domain(value: str) -> str:
    value = value.strip().lower().removeprefix("@")
    if not _DOMAIN.match(value):
        raise ValueError("Enter a domain like example.com.")
    return value


Email = Annotated[str, AfterValidator(_email)]
EmailDomain = Annotated[str, AfterValidator(_domain)]
PositiveMoney = Annotated[
    Decimal, BeforeValidator(_no_float), Field(ge=0, max_digits=18, decimal_places=4)
]


class StrictModel(BaseModel):
    """Request bodies: unknown fields are an error, not silently dropped."""

    model_config = ConfigDict(extra="forbid")


class TaxId(StrictModel):
    type: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=32)]
    value: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=64)]
