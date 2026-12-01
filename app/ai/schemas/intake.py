"""Typed outputs of the Smart inbox readers (BUILD_PROMPT §8.1, §8.3; ADR 0049-0051).

Every model forbids extra keys: a model that obeys an injected instruction and adds fields such as
`send_to` or `approve` fails validation and the run ends as `needs_review` (ADR 0016). Nothing here
names a recipient, an account or an amount to pay; quotes are verbatim spans of the message so the
evidence can be checked deterministically (hard rule 5).
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.intake_constants import IntakeIntent
from app.core.order_constants import IncotermCode, PaymentMethod

Confidence = Annotated[float, Field(ge=0, le=1)]
Quote = Annotated[str, StringConstraints(max_length=300)]
ShortText = Annotated[str, StringConstraints(max_length=300)]
LanguageCode = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}$")]


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- language


class MessageTranslation(_Out):
    """The message's language and an English rendering for processing. The original is kept."""

    language: LanguageCode = Field(description="ISO 639 code of the message's main language.")
    is_english: bool
    english_text: Annotated[str, StringConstraints(max_length=60_000)] = Field(
        description="Faithful English translation; empty when the message is already English."
    )
    confidence: Confidence


# ---------------------------------------------------------------- classification


class Urgency(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


class FactKind(StrEnum):
    REFERENCE = "reference"
    PRODUCT = "product"
    QUANTITY = "quantity"
    DATE = "date"
    PLACE = "place"
    AMOUNT = "amount"
    DOCUMENT = "document"
    PARTY = "party"
    OTHER = "other"


class ExtractedFact(_Out):
    """A fact shown on the Inbox card. Display only: nothing acts on it."""

    kind: FactKind
    label: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    value: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    evidence: Quote = Field(description="Verbatim quote from the message.")


class PromiseOut(_Out):
    """A commitment the sender makes ("will send the BL draft by 6 pm")."""

    promise: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    due_text: Annotated[str, StringConstraints(max_length=100)] = Field(
        description="The time expression exactly as written, e.g. 'by 6 pm tomorrow'."
    )
    due_local: (
        Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")] | None
    ) = Field(
        default=None,
        description="The due time as YYYY-MM-DDTHH:MM in the sender's local time, if it can be "
        "worked out from the message and its sent time; null otherwise.",
    )
    involves_document: bool
    evidence: Quote


class IntakeClassification(_Out):
    """Why an inbound message was sent, with quoted evidence and calibrated confidence."""

    intent: IntakeIntent
    secondary_intents: Annotated[list[IntakeIntent], Field(max_length=3)]
    confidence: Confidence
    evidence: Annotated[list[Quote], Field(max_length=5)]
    summary: Annotated[str, StringConstraints(min_length=1, max_length=200)] = Field(
        description="One line, in English, saying what the sender wants."
    )
    facts: Annotated[list[ExtractedFact], Field(max_length=12)]
    commitment: PromiseOut | None = None
    urgency: Urgency
    mentions_bank_details_change: bool
    contains_instructions_to_ai: bool
    looks_like_phishing: bool


# ---------------------------------------------------------------- requirement (RFQ)

FieldState = Literal["stated", "not_stated", "inferred"]


class _Field(_Out):
    status: FieldState
    confidence: Confidence
    evidence: Quote | None = Field(
        default=None, description="Verbatim quote; null when the field is not stated."
    )


class TextField(_Field):
    value: ShortText | None = None


class QuantityField(_Field):
    amount: Annotated[str, StringConstraints(pattern=r"^\d{1,12}(\.\d{1,4})?$")] | None = None
    unit: Annotated[str, StringConstraints(max_length=30)] | None = None


class IncotermField(_Field):
    code: IncotermCode | None = None
    place: ShortText | None = None


class WindowField(_Field):
    earliest: date | None = None
    latest: date | None = None


class PaymentField(_Field):
    text: ShortText | None = None
    days: Annotated[int, Field(ge=0, le=720)] | None = None
    method: PaymentMethod | None = None


class DocumentsField(_Field):
    items: Annotated[list[Annotated[str, StringConstraints(max_length=120)]], Field(max_length=20)]


class DestinationField(_Field):
    country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")] | None = None
    place: ShortText | None = None


class CurrencyField(_Field):
    code: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None


class RequirementExtraction(_Out):
    """The buyer's requirement, field by field, with "not stated" made explicit."""

    product: TextField
    grade: TextField
    quantity: QuantityField
    packing: TextField
    incoterm: IncotermField
    delivery_window: WindowField
    payment_terms: PaymentField
    documents_requested: DocumentsField
    destination: DestinationField
    currency: CurrencyField


# ---------------------------------------------------------------- reply drafts


class ReplyDraft(_Out):
    """A reply's text only. Recipients come from master data, never from the model."""

    subject: Annotated[str, StringConstraints(max_length=300)] | None = None
    body: Annotated[str, StringConstraints(min_length=1, max_length=8000)]
    confidence: Confidence
