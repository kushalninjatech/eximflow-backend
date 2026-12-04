"""Shadow mode (ADR 0212): what a job would have done (typed per job), how it compared, and the
accuracy dashboard (screen AI-12)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from app.core.ai_features import AIMode
from app.core.shadow import ShadowJob, ShadowRunStatus, Verdict

MAX_REVIEW_NOTE = 2000

# ================================================================ what a job would have done


class _Output(BaseModel):
    """Every job's shadow output: typed, nothing unknown (a refactor can't drop a field)."""

    model_config = ConfigDict(extra="forbid")


class ShadowField(_Output):
    """One field Document reading would have written."""

    key: str
    row: int | None = None
    # Sensitive values (bank details) are stored encrypted (`enc:v1:…`, ADR 0067).
    value: str | None = None
    normalized: JsonValue = None
    sensitive: bool = False
    # `auto_accepted` would have skipped review: a wrong value here is a critical error.
    status: str
    confidence: Decimal


class ExtractionShadowOutput(_Output):
    document_type: str | None = None
    fields: list[ShadowField] = Field(default_factory=list)


class LinkShadowOutput(_Output):
    decision: str
    target_type: str | None = None
    target_id: uuid.UUID | None = None
    score: float | None = None
    # The ranked candidates (top 5), for "the person chose the AI's runner-up".
    candidates: list[uuid.UUID] = Field(default_factory=list)


class IntentShadowOutput(_Output):
    intent: str | None = None
    secondary_intents: list[str] = Field(default_factory=list)
    status: str
    would_hold: bool = False
    risk_flags: list[str] = Field(default_factory=list)
    # What the inbox card would have suggested.
    acknowledge: bool = False
    record_payment: bool = False
    create_requirement: bool = False
    commitment_due_at: datetime | None = None


class ProposalShadowOutput(_Output):
    """An approval `ApprovalService.propose` would have created (and how it would have routed)."""

    automation: str
    action_type: str
    summary: str
    channel: str | None = None
    recipient_party_id: uuid.UUID | None = None
    recipient_contact_ids: list[uuid.UUID] = Field(default_factory=list)
    recipient_class: str | None = None
    first_contact: bool = False
    route: str
    route_reason: str
    risk_flags: list[str] = Field(default_factory=list)
    payload: dict[str, JsonValue] = Field(default_factory=dict)


class ShadowInvoice(_Output):
    invoice_id: uuid.UUID
    matched_by: str


class PaymentShadowOutput(_Output):
    is_payment_advice: bool
    amount: Decimal | None = None
    currency: str | None = None
    value_date: date | None = None
    payer_party_id: uuid.UUID | None = None
    bank_charges: Decimal | None = None
    invoices: list[ShadowInvoice] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ShadowCharge(_Output):
    code: str
    side: str
    basis: str
    unit_amount: Decimal
    currency: str


class FreightShadowOutput(_Output):
    charges: list[ShadowCharge] = Field(default_factory=list)
    carrier_name: str | None = None
    transit_days: int | None = None
    valid_until: date | None = None
    container_count: int | None = None
    issues: list[str] = Field(default_factory=list)


# ================================================================ writing a run


class ShadowRunCreate(BaseModel):
    """What a sink records. `context` holds trusted ids and times only (never message text)."""

    job: ShadowJob
    subject_type: str = Field(max_length=40)
    subject_id: uuid.UUID
    output: dict[str, JsonValue]
    context: dict[str, JsonValue] = Field(default_factory=dict)
    action_type: str | None = Field(default=None, max_length=40)
    recipient_class: str | None = Field(default=None, max_length=32)
    ai_run_ids: list[uuid.UUID] = Field(default_factory=list)
    model: str | None = Field(default=None, max_length=100)
    prompt_version: str | None = Field(default=None, max_length=64)
    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    dedupe_key: str = Field(max_length=200)
    # Defaults to the job's observation window from the run's creation.
    observe_until: datetime | None = None


class ShadowRunRef(BaseModel):
    id: uuid.UUID
    created_at: datetime
    created: bool


# ================================================================ the accuracy dashboard (AI-12)


class RateRead(BaseModel):
    """A proportion with its sample size and 95% Wilson interval (`value` null when n = 0)."""

    value: float | None
    n: int
    successes: int
    lower: float
    upper: float


class VerdictCounts(BaseModel):
    match: int = 0
    partial: int = 0
    miss: int = 0
    false_positive: int = 0
    no_human_action: int = 0


class AccuracySliceRead(BaseModel):
    """One action type and recipient class of a job (proposal jobs)."""

    action_type: str | None
    recipient_class: str | None
    runs: int
    compared: int
    verdicts: VerdictCounts
    match_rate: RateRead
    critical_errors: int


class AccuracyJobRead(BaseModel):
    job: ShadowJob
    name: str
    description: str
    # The job's feature and its effective mode now (history stays readable when off).
    feature: str
    mode: AIMode
    mode_label: str
    runs: int
    compared: int
    pending: int
    verdicts: VerdictCounts
    # match / (match + partial + miss + false positive).
    match_rate: RateRead
    # Fields equal to what the person entered (Document reading only).
    field_accuracy: RateRead | None = None
    critical_errors: int
    critical_error_rate: RateRead
    slices: list[AccuracySliceRead] = Field(default_factory=list)
    last_run_at: datetime | None = None


class AccuracyRead(BaseModel):
    """`GET /ai/accuracy`: per job over a period (days by the shadow run's date, UTC)."""

    date_from: date
    date_to: date
    confidence: float
    jobs: list[AccuracyJobRead]
    # How the numbers are made, in one paragraph for the screen.
    method: str


class ShadowMatchRead(BaseModel):
    verdict: Verdict
    verdict_label: str
    critical_error: bool
    field_scores: dict[str, JsonValue]
    fields_scored: int
    fields_matched: int
    details: dict[str, JsonValue]
    human_action_at: datetime | None
    compared_at: datetime


class ShadowSampleRead(BaseModel):
    """One shadow run: what the AI would have done and, once compared, what the person did."""

    id: uuid.UUID
    job: ShadowJob
    created_at: datetime
    subject_type: str
    subject_id: uuid.UUID
    action_type: str | None
    recipient_class: str | None
    output: dict[str, JsonValue]
    confidence: Decimal | None
    model: str | None
    prompt_version: str | None
    status: ShadowRunStatus
    observe_until: datetime
    match: ShadowMatchRead | None = None
    # A reviewer's note on a compared sample (it never changes the verdict or the numbers).
    reviewed: bool = False
    review_note: str | None = None
    reviewed_at: datetime | None = None
    reviewed_by: uuid.UUID | None = None


class SampleReviewCreate(BaseModel):
    """`POST /ai/accuracy/samples/{id}/review`."""

    note: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_REVIEW_NOTE),
        Field(description="Why the sample came out as it did, e.g. the person was right."),
    ]


class ShadowSamplePage(BaseModel):
    items: list[ShadowSampleRead]
    next_cursor: str | None = None


SampleVerdictFilter = Literal[
    "match", "partial", "miss", "false_positive", "no_human_action", "pending"
]
