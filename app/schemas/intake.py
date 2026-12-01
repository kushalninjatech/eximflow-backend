"""Smart inbox cards and the Orders "AI analysis" panel (BUILD_PROMPT §1.4, §8.1, §8.3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.core.intake_constants import (
    AnalysisStatus,
    CommitmentStatus,
    IntakeIntent,
    LinkDecision,
    LinkTargetType,
    MatchMethod,
    RequirementAnalysisStatus,
    SuggestedActionKind,
    TermDeviationKind,
)
from app.core.integration_constants import LinkStatus, RiskFlag
from app.schemas.common import Decimal4, StrictModel

# ---------------------------------------------------------------- Inbox card


class EvidenceQuote(BaseModel):
    quote: str
    # Deterministic check: the quote occurs verbatim in the message (or its translation).
    found: bool


class CardFact(BaseModel):
    kind: str
    label: str
    value: str
    evidence: str
    found: bool


class MatchedReference(BaseModel):
    kind: str
    value: str


class LinkCandidateRead(BaseModel):
    target_type: LinkTargetType
    target_id: uuid.UUID
    label: str
    score: float
    signals: list[str]
    reasons: list[str]
    matched_refs: list[MatchedReference]


class SuggestedActionRead(BaseModel):
    kind: SuggestedActionKind
    label: str
    approval_id: uuid.UUID | None = None


class AttachmentRouteRead(BaseModel):
    attachment_id: uuid.UUID
    filename: str
    document_id: uuid.UUID | None = None
    status: str


class CommitmentRead(BaseModel):
    id: uuid.UUID
    message_id: uuid.UUID
    promise: str
    due_text: str | None
    due_at: datetime
    check_at: datetime
    due_source: str
    involves_document: bool
    status: CommitmentStatus
    evidence: str | None
    confidence: Decimal4 | None
    model: str | None
    prompt_version: str | None
    approval_id: uuid.UUID | None


class MessageAnalysisRead(BaseModel):
    message_id: uuid.UUID
    status: AnalysisStatus
    status_label: str
    reason: str | None
    language: str | None
    translated: bool
    intent: IntakeIntent | None
    intent_label: str | None
    secondary_intents: list[IntakeIntent]
    confidence: Decimal4 | None
    evidence: list[EvidenceQuote]
    summary: str | None
    facts: list[CardFact]
    urgency: str | None
    risk_flags: list[RiskFlag]
    risk_labels: list[str]
    link_decision: LinkDecision | None
    link_label: str | None
    link_candidates: list[LinkCandidateRead]
    linked_target_type: LinkTargetType | None
    linked_target_id: uuid.UUID | None
    suggested_actions: list[SuggestedActionRead]
    attachments: list[AttachmentRouteRead]
    commitment_id: uuid.UUID | None
    requirement_id: uuid.UUID | None
    model: str | None
    prompt_version: str | None
    created_at: datetime


class ThreadAnalysis(BaseModel):
    """GET /inbox/threads/{id}/analysis: the card for the latest message plus the history."""

    thread_id: uuid.UUID
    summary: str | None
    held: bool
    hold_reason: RiskFlag | None
    risk_flags: list[RiskFlag]
    link_status: LinkStatus
    party_id: uuid.UUID | None
    shipment_id: uuid.UUID | None
    order_id: uuid.UUID | None
    latest: MessageAnalysisRead | None
    messages: list[MessageAnalysisRead]
    commitments: list[CommitmentRead]


class ReplyDraftRequest(StrictModel):
    instruction: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


# ---------------------------------------------------------------- Orders AI analysis


class FieldResult(BaseModel):
    status: str  # stated | not_stated | inferred
    value: str | None
    confidence: Decimal4 | None
    evidence: list[EvidenceQuote]
    issues: list[str] = Field(default_factory=list)


class ProductMatchRead(BaseModel):
    line_no: int
    requested: str
    product_id: uuid.UUID | None
    sku: str | None
    name: str | None
    method: MatchMethod
    score: float
    alternatives: list[uuid.UUID] = Field(default_factory=list)


class RequiredDocumentRead(BaseModel):
    code: str
    name: str
    level: str
    provider: str
    reasons: list[str]


class CreditRead(BaseModel):
    currency: str | None
    open_amount: Decimal4
    open_orders: int
    limit: Decimal4 | None
    available: Decimal4 | None
    over_limit: bool


class TermDeviationRead(BaseModel):
    kind: TermDeviationKind
    requested: str
    usual: str
    message: str


class RequirementAnalysisRead(BaseModel):
    requirement_id: uuid.UUID
    status: RequirementAnalysisStatus
    reason: str | None
    runs: int
    analysed_at: datetime
    fields: dict[str, FieldResult]
    gaps: list[str]
    gap_labels: list[str]
    product_matches: list[ProductMatchRead]
    required_documents: list[RequiredDocumentRead]
    compliance_notes: list[str]
    credit: CreditRead | None
    term_deviations: list[TermDeviationRead]
    clarifying_question: str | None
    clarifying_approval_id: uuid.UUID | None
    quotation_id: uuid.UUID | None
    quotation_approval_id: uuid.UUID | None
    notes: list[str]
    model: str | None
    prompt_version: str | None


def decimal_or_none(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(round(value, 4)))
