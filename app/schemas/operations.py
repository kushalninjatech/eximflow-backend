"""The Operations screen (BUILD_PROMPT §1.4, ADR 0042)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.core.approval_constants import AutomationKey
from app.core.shipment_constants import CutoffKind, RiskLevel, ShipmentPhase
from app.schemas.activity import EventRead
from app.schemas.payments import BucketTotal, CurrencyAmount
from app.schemas.shipment import ShipmentTracks


class DecisionsWaiting(BaseModel):
    count: int
    oldest_at: datetime | None


class AutomationActivity(BaseModel):
    automation: AutomationKey
    name: str
    count: int


class OvernightActivity(BaseModel):
    since: datetime
    total: int
    by_automation: list[AutomationActivity]


class AtRiskShipment(BaseModel):
    id: uuid.UUID
    ref: str
    phase: ShipmentPhase
    # The four status chips (ADR 0071).
    tracks: ShipmentTracks
    risk_level: RiskLevel
    risk_label: str
    # The first (most severe) reason, ready to show.
    reason: str | None
    etd: datetime | None


class AtRisk(BaseModel):
    count: int
    shipments: list[AtRiskShipment]


class PhaseCount(BaseModel):
    phase: ShipmentPhase
    label: str
    count: int


class CutoffClock(BaseModel):
    shipment_id: uuid.UUID
    ref: str
    kind: CutoffKind
    label: str
    # The countdown target (UTC); clients render it in the tenant's time zone.
    at: datetime
    seconds_left: int


class DocumentsSummary(BaseModel):
    # Required documents of active shipments: approved or waived / being reviewed / not in yet.
    ready: int
    in_review: int
    awaited: int
    # Open cross-document mismatches (discrepancies) on active shipments.
    mismatches: int


class ReceivablesSummary(BaseModel):
    """From the payments module (ADR 0063). Amounts need finance access (ADR 0044): others see
    counts and buckets with `amount: null`."""

    available: bool
    message: str
    amounts_visible: bool = False
    outstanding: list[CurrencyAmount] = Field(default_factory=list)
    overdue: list[CurrencyAmount] = Field(default_factory=list)
    ageing: list[BucketTotal] = Field(default_factory=list)
    overdue_invoices: int = 0
    reminders_waiting: int = 0
    realisation_open: int = 0


class OperationsSummary(BaseModel):
    generated_at: datetime
    decisions: DecisionsWaiting
    overnight: OvernightActivity
    at_risk: AtRisk
    # Active shipments per board phase, in board order (empty phases included).
    phases: list[PhaseCount]
    next_cutoffs: list[CutoffClock]
    documents: DocumentsSummary
    receivables: ReceivablesSummary
    # Latest work done by automations, with display lines ("AI at work").
    ai_feed: list[EventRead]
