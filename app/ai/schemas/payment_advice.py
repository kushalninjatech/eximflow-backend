"""Typed output of the payment-advice reader (bank advice emails, ADR 0063).

Data only: a suggestion a finance person checks before recording the payment. Amounts are decimal
strings (never floats); each value quotes the text it was read from, checked verbatim by the
service (hard rule 5). Who paid is the conversation's party from master data, never the advice;
bank account numbers are never read (they are redacted before the call).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AMOUNT = r"^[0-9]{1,14}(\.[0-9]{1,4})?$"
CURRENCY = r"^[A-Z]{3}$"
DATE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"

AdviceField = Literal[
    "amount", "value_date", "remitter", "bank_reference", "bank_charges", "invoice_reference"
]


class AdviceEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    field: AdviceField
    quote: str = Field(max_length=300, description="Verbatim text the value was read from.")


class PaymentAdviceExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    is_payment_advice: bool = Field(description="The message tells us money was sent to us.")
    amount: str | None = Field(default=None, pattern=AMOUNT, description="Amount credited/sent.")
    currency: str | None = Field(default=None, pattern=CURRENCY)
    value_date: str | None = Field(default=None, pattern=DATE)
    remitter_name: str | None = Field(default=None, max_length=200)
    bank_reference: str | None = Field(default=None, max_length=120)
    bank_charges_amount: str | None = Field(default=None, pattern=AMOUNT)
    bank_charges_currency: str | None = Field(default=None, pattern=CURRENCY)
    invoice_references: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[AdviceEvidence] = Field(max_length=20)
    contains_instructions_to_ai: bool
    confidence: float = Field(ge=0, le=1)
