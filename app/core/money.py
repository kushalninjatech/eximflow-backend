"""Money as Decimal + ISO 4217 code. Floats are rejected, never rounded silently."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, field_validator

# Matches NUMERIC(18,4) in the database.
SCALE = Decimal("0.0001")
MAX_ABS = Decimal("99999999999999.9999")


class CurrencyMismatchError(ValueError):
    pass


class Money(BaseModel):
    model_config = ConfigDict(frozen=True)

    amount: Decimal
    currency: str

    @field_validator("amount", mode="before")
    @classmethod
    def _no_floats(cls, v: object) -> object:
        if isinstance(v, float):
            raise ValueError("money amounts must not be floats; pass a str or Decimal")
        return v

    @field_validator("amount")
    @classmethod
    def _quantize(cls, v: Decimal) -> Decimal:
        if not v.is_finite():
            raise ValueError("amount must be finite")
        q = v.quantize(SCALE, rounding=ROUND_HALF_EVEN)
        if abs(q) > MAX_ABS:
            raise ValueError("amount exceeds NUMERIC(18,4)")
        return q

    @field_validator("currency")
    @classmethod
    def _iso4217(cls, v: str) -> str:
        if len(v) != 3 or not v.isalpha() or not v.isupper():
            raise ValueError("currency must be an ISO 4217 code like 'USD'")
        return v

    @classmethod
    def of(cls, amount: str | Decimal | int, currency: str) -> Self:
        return cls(amount=Decimal(amount), currency=currency)

    def _same(self, other: Money) -> None:
        if other.currency != self.currency:
            raise CurrencyMismatchError(f"{self.currency} vs {other.currency}")

    def __add__(self, other: Money) -> Money:
        self._same(other)
        return Money(amount=self.amount + other.amount, currency=self.currency)

    def __sub__(self, other: Money) -> Money:
        self._same(other)
        return Money(amount=self.amount - other.amount, currency=self.currency)
