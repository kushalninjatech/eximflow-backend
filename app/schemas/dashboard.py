"""The owner dashboard (HOM-04, ADR 0123): one read with every figure per currency and in the
base currency at the listed rates."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel

from app.core.money_constants import (
    AlertCode,
    AlertSeverity,
    DashboardPeriod,
    PipelineStageKey,
    ProceedsSource,
)
from app.core.payment_constants import AgeingBucket
from app.schemas.alerts import AlertCounts, AlertSubject
from app.schemas.common import Decimal4
from app.schemas.money import FxRateUsed, MoneyFigure
from app.schemas.operations import AtRiskShipment


class OrderBook(BaseModel):
    open_orders: int
    # Past their latest ship date.
    delayed: int
    # Open orders without a complete price (counted, not valued).
    unpriced: int
    value: MoneyFigure
    invoiced: MoneyFigure
    balance: MoneyFigure


class CashBlock(BaseModel):
    period: DashboardPeriod
    period_label: str
    date_from: date
    date_to: date
    received: MoneyFigure
    expected_next_30_days: MoneyFigure
    advances_held: MoneyFigure
    unmatched_receipts: MoneyFigure


class OverdueBucket(BaseModel):
    bucket: AgeingBucket
    label: str
    count: int
    figure: MoneyFigure


class OverdueBlock(BaseModel):
    count: int
    total: MoneyFigure
    buckets: list[OverdueBucket]


class ProceedsItem(BaseModel):
    source: ProceedsSource
    source_label: str
    invoice_id: uuid.UUID
    invoice_ref: str | None
    realisation_id: uuid.UUID | None
    customer_name: str | None
    shipment_id: uuid.UUID | None
    currency: str
    amount: Decimal4 | None
    deadline: date
    # Negative once the deadline has passed.
    days_left: int
    href: str


class ProceedsBlock(BaseModel):
    # False when the workspace's country pack doesn't track export proceeds.
    applies: bool
    window_days: int
    passed: int
    near: int
    items: list[ProceedsItem]


class ShipmentsAtRisk(BaseModel):
    count: int
    blocking: int
    watch: int
    items: list[AtRiskShipment]


class ApprovalsBlock(BaseModel):
    count: int
    oldest_at: datetime | None
    waiting_over_a_day: int


class AlertLink(BaseModel):
    href: str
    subject_type: str | None = None
    subject_id: uuid.UUID | None = None


class Alert(BaseModel):
    code: AlertCode
    severity: AlertSeverity
    severity_label: str
    title: str
    count: int
    link: AlertLink


# --- #652 owner dashboard figures
class TurnoverBlock(BaseModel):
    # Export commercial invoices issued, net of credit and debit notes (the export register).
    period: MoneyFigure
    fiscal_year: MoneyFigure
    fiscal_year_from: date


class TopBuyer(BaseModel):
    party_id: uuid.UUID
    name: str
    turnover: MoneyFigure
    # Of the fiscal-year base total, 2 dp half-up; null when either base value is unknown.
    share_pct: Decimal4 | None
    href: str


class IncentiveProgrammeRow(BaseModel):
    programme_code: str
    programme_name: str
    count: int
    pending: MoneyFigure


class IncentivesPendingBlock(BaseModel):
    # False when the workspace's country pack has no incentive programmes.
    applies: bool
    total: MoneyFigure
    programmes: list[IncentiveProgrammeRow]
    href: str


class DashboardPipelineStage(BaseModel):
    stage: PipelineStageKey
    label: str
    count: int
    href: str


class AttentionBlock(AlertCounts):
    href: str


# --- end #652


class OwnerDashboard(BaseModel):
    generated_at: datetime
    as_of: date
    time_zone: str
    base_currency: str
    amounts_visible: bool
    rates: list[FxRateUsed]
    missing_rates: list[str]
    order_book: OrderBook
    cash: CashBlock
    overdue: OverdueBlock
    proceeds: ProceedsBlock
    shipments_at_risk: ShipmentsAtRisk
    approvals: ApprovalsBlock
    alerts: list[Alert]
    # --- #652
    turnover: TurnoverBlock
    top_buyers: list[TopBuyer]
    incentives_pending: IncentivesPendingBlock
    pipeline: list[DashboardPipelineStage]
    attention: AttentionBlock
    # --- end #652
    # --- #661: null without `finance:read` (amounts hidden).
    money_at_risk: MoneyAtRiskBlock | None = None
    # --- #866 owed by the government: null without `finance:read`.
    owed_by_government: GovernmentOwedBlock | None = None
    # --- end #866


# --- #670 owner dashboard: profit of the shipments invoiced in the period
class ShipmentProfitRow(BaseModel):
    shipment_id: uuid.UUID
    ref: str
    actual_margin: Decimal4 | None
    actual_margin_pct: Decimal4 | None
    provisional: bool
    href: str


class OwnerProfit(BaseModel):
    period: DashboardPeriod
    period_label: str
    date_from: date
    date_to: date
    # The workspace's base currency; every amount is in it.
    currency: str
    amounts_visible: bool
    shipments: int
    # Null when the caller may not see margins: the flags can't be known without the amounts.
    provisional: int | None
    excluded: int | None
    truncated: bool
    revenue: Decimal4 | None
    actual_margin: Decimal4 | None
    margin_pct: Decimal4 | None
    best: list[ShipmentProfitRow]
    worst: list[ShipmentProfitRow]


# --- end #670


# --- #661 money at risk
class MoneyAtRiskBlock(BaseModel):
    """The same total and recovered figure as `GET /money-at-risk`."""

    total: MoneyFigure
    recovered: MoneyFigure | None
    count: int
    href: str


# --- #866 owed by the government
class GovernmentOwedOldest(BaseModel):
    subject: AlertSubject
    group_label: str
    days_waiting: int
    currency: str
    amount: Decimal4


class GovernmentOwedBlock(BaseModel):
    """The same total and count as `GET /money-at-risk/government`, and its oldest line."""

    total: MoneyFigure
    count: int
    oldest: GovernmentOwedOldest | None
    href: str


# --- end #866

OwnerDashboard.model_rebuild()
# --- end #661
