"""Typed output of the freight-quote reader ("Freight quotes", BUILD_PROMPT §8.8).

Amounts are decimal strings (never floats). Every charge quotes the text it was read from; the
service checks each quote verbatim against the message before trusting it (hard rule 5).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.core.tracking_constants import ChargeBasis, ChargeCode, ChargeSide

AMOUNT = r"^[0-9]{1,14}(\.[0-9]{1,4})?$"
CURRENCY = r"^[A-Z]{3}$"
DATE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"


class ExtractedCharge(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: ChargeCode = Field(description="OCEAN for base ocean freight; OTHER when none fits.")
    side: ChargeSide = Field(description="freight, origin (local) or destination (local).")
    basis: ChargeBasis
    description: str | None = Field(default=None, max_length=200)
    amount: str = Field(pattern=AMOUNT, description="Per unit of `basis`, as written.")
    currency: str = Field(pattern=CURRENCY)
    evidence: str = Field(max_length=300, description="Verbatim text the charge was read from.")


class FreightQuoteExtraction(BaseModel):
    """Data only: a quote a person checks. Recipients, parties and lanes come from our records."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    is_quote: bool = Field(description="The message offers freight rates.")
    equipment: str | None = Field(default=None, max_length=20, description="e.g. 40HC, 20GP")
    container_count: int | None = Field(default=None, ge=1, le=1000)
    valid_until: str | None = Field(default=None, pattern=DATE)
    transit_days: int | None = Field(default=None, ge=0, le=200)
    free_days_origin: int | None = Field(default=None, ge=0, le=365)
    free_days_destination: int | None = Field(default=None, ge=0, le=365)
    per_diem_amount: str | None = Field(default=None, pattern=AMOUNT)
    per_diem_currency: str | None = Field(default=None, pattern=CURRENCY)
    carrier_name: str | None = Field(default=None, max_length=120)
    charges: list[ExtractedCharge] = Field(max_length=40)
    evidence: list[str] = Field(max_length=10)
    contains_instructions_to_ai: bool
    confidence: float = Field(ge=0, le=1)
