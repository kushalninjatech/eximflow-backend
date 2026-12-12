"""Draft with AI API (ADR 0456 "Draft with AI"; #94; screen AI-09)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.ai.drafts.kinds import DraftKind
from app.core.subjects import SubjectType
from app.schemas.common import StrictModel

MAX_CURRENT_KEYS = 200
MAX_OUTCOME_PATHS = 200

Path = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class DraftSubject(StrictModel):
    type: SubjectType
    id: uuid.UUID


class DraftSource(StrictModel):
    """Exactly one of `message_id`, `document_id` or `text`."""

    message_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    text: Annotated[str, StringConstraints(min_length=1, max_length=20_000)] | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> DraftSource:
        given = [v for v in (self.message_id, self.document_id, self.text) if v is not None]
        if len(given) != 1:
            raise ValueError("Give exactly one of message_id, document_id or text.")
        return self


class AIDraftCreate(StrictModel):
    kind: DraftKind
    subject: DraftSubject | None = None
    source: DraftSource | None = None
    # The form's current values: used only to skip filled paths (never sent to the model).
    current: dict[str, JsonValue] | None = None
    instruction: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None

    @field_validator("current")
    @classmethod
    def _few_keys(cls, v: dict[str, JsonValue] | None) -> dict[str, JsonValue] | None:
        if v is not None and len(v) > MAX_CURRENT_KEYS:
            raise ValueError(f"At most {MAX_CURRENT_KEYS} fields in current.")
        return v


class DraftEvidenceRead(BaseModel):
    kind: Literal["message", "document", "text", "record"]
    message_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    record_type: str | None = None
    record_id: uuid.UUID | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    quote: str | None = None
    source_label: str
    # False only for a value read by the vision model from a page image (#604): check it.
    verified: bool = True


class DraftFieldRead(BaseModel):
    path: str
    label: str
    value: str
    display: str | None = None
    confidence: float = Field(ge=0, le=1)
    evidence: list[DraftEvidenceRead] = Field(min_length=1)
    reasoning: str | None = None
    # --- #697
    from_source: bool = Field(
        default=False,
        description="The value is an amount read from the source: check it before saving.",
    )


class DraftMissingRead(BaseModel):
    path: str
    label: str
    reason: Literal[
        "not_stated",
        "evidence_not_found",
        "invalid_value",
        "no_catalogue_match",
        "no_list_price",
        "tax_id_invalid",
        "unsupported_fact",
        "supplier_required",
        "no_cost_price",
        "no_valid_hs_code",
        "hs_suggest_unavailable",
        # --- #200 lc_application
        "purchase_order_required",
        "purchase_order_not_priced",
        "registration_type_unknown",
        "registration_invalid",
        # --- #694 shipment_booking and packing_list
        "port_timezone_unknown",
        "ambiguous_date",
        "no_shipment_line",
        # --- #695 product_dg and party_document_requirements
        "un_number_unknown",
        "document_type_unknown",
        # --- #697 credit_note and price_list (amounts from the source)
        "amount_not_in_quote",
        "currency_mismatch",
        # --- #878 cost_sheet, counter_offer and the credit note from a receipt
        "no_quotation_line",
        "no_short_payment",
    ]


class DraftRunRead(BaseModel):
    id: uuid.UUID
    model: str
    prompt_version: str


class AIDraftRead(BaseModel):
    draft_id: uuid.UUID
    kind: DraftKind
    fields: list[DraftFieldRead]
    missing: list[DraftMissingRead]
    run: DraftRunRead


class DraftKindFieldRead(BaseModel):
    path: str
    label: str


class AIDraftKindRead(BaseModel):
    kind: DraftKind
    label: str
    fields: list[DraftKindFieldRead]


class AIDraftOutcome(StrictModel):
    status: Literal["saved", "discarded"]
    kept: Annotated[list[Path], Field(max_length=MAX_OUTCOME_PATHS)] = Field(default_factory=list)
    changed: Annotated[list[Path], Field(max_length=MAX_OUTCOME_PATHS)] = Field(
        default_factory=list
    )
