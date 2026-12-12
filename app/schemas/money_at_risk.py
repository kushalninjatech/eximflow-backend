"""Money at risk (#661, ADR 0701, HOM-04): money about to be lost or left unclaimed, one line per
record, with totals per kind and the money that was flagged and later came in."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.money_at_risk_constants import MoneyAtRiskKind, SuggestedActionCode
from app.schemas.alerts import AlertSubject
from app.schemas.common import Decimal4
from app.schemas.money import FxRateUsed, MoneyFigure


class MoneyAtRiskAction(BaseModel):
    """The next step, as a code and a label (nothing is drafted or sent here)."""

    code: SuggestedActionCode
    label: str


class MoneyAtRiskLine(BaseModel):
    # The alert key format with the money kind: `kind:subject_type:subject_id`.
    key: str
    kind: MoneyAtRiskKind
    kind_label: str
    currency: str
    amount: Decimal4
    # At the listed rate; null while the currency has no rate.
    base_amount: Decimal4 | None
    due_on: date | None
    # Negative once the date has passed.
    days_left: int | None
    subject: AlertSubject
    # One deterministic sentence.
    explanation: str
    suggested_action: MoneyAtRiskAction
    # When the nightly snapshot first saw it (today when not yet snapshotted).
    first_seen_on: date
    # --- #671 AI layer: the latest snapshot's AI rank (1 = first) and sentence; null when not
    # ranked (AI off, refused, or beyond the items ranked).
    ai_rank: int | None = None
    ai_explanation: str | None = None
    # Who the next step usually goes to (deterministic): the claim's broker, the forward's bank,
    # the buyer before a proceeds deadline; null when the person picks.
    suggested_party_id: uuid.UUID | None = None


class MoneyAtRiskKindTotal(BaseModel):
    kind: MoneyAtRiskKind
    label: str
    count: int
    total: MoneyFigure
    # --- #998 false when this kind's money is already counted under another kind (it is listed
    # with its own total, but left out of the grand total): the FE shows "already counted above".
    in_grand_total: bool


class MoneyAtRiskAI(BaseModel):
    """The latest AI ranking (#671)."""

    ranked_at: datetime
    run_id: uuid.UUID
    items_ranked: int


class MoneyAtRisk(BaseModel):
    generated_at: datetime
    as_of: date
    base_currency: str
    rates: list[FxRateUsed]
    missing_rates: list[str]
    total: MoneyFigure
    # Money flagged earlier that came in this fiscal year; null for a member limited to some
    # legal entities (the history is workspace-wide).
    recovered: MoneyFigure | None
    # The first day of the fiscal year.
    recovered_since: date
    # Every kind, in a fixed order, count 0 included.
    kinds: list[MoneyAtRiskKindTotal]
    # At most 200, base amount first (largest first).
    items: list[MoneyAtRiskLine]
    truncated: bool
    # --- #671: the latest AI ranking; null when never ranked, refused or AI off.
    ai: MoneyAtRiskAI | None = None


type MoneyAtRiskOrder = Literal["default", "ai"]


class MoneyAtRiskDraftRequest(BaseModel):
    """Draft the next step of one item as a message that waits in Approvals."""

    model_config = ConfigDict(extra="forbid")

    party_id: uuid.UUID
    # Default: the party's first contact with an address for the channel.
    contact_id: uuid.UUID | None = None
    # Default: the party's preferred channel, else email.
    channel: Literal["email", "whatsapp"] | None = None
    # For the AI draft (and the approver); never sent as typed.
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class MoneyAtRiskDraftResult(BaseModel):
    approval_id: uuid.UUID
    summary: str
    status: str
    ai_drafted: bool
