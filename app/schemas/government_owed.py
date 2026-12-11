"""Owed by the government (#866, HOM-04): a read-only view over money at risk (#661): what the
government owes the exporter, per programme, with days waiting and the next action."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from app.core.money_at_risk_constants import MoneyAtRiskKind
from app.schemas.alerts import AlertSubject
from app.schemas.common import Decimal4
from app.schemas.money import FxRateUsed, MoneyFigure
from app.schemas.money_at_risk import MoneyAtRiskAction

GovernmentProgrammeKind = Literal["incentive", "refund", "drawback", "scrip", "other"]


class GovernmentOwedLine(BaseModel):
    # The money-at-risk line's key.
    key: str
    kind: MoneyAtRiskKind
    kind_label: str
    # The programme code, or "SCRIPS".
    group: str
    group_label: str
    currency: str
    amount: Decimal4
    base_amount: Decimal4 | None
    # The claim's or the scrip's status value.
    status: str
    status_label: str
    waiting_since: date
    days_waiting: int
    due_on: date | None
    days_left: int | None
    subject: AlertSubject
    # Money at risk's sentence and next step, unchanged.
    explanation: str
    suggested_action: MoneyAtRiskAction


class GovernmentOwedGroup(BaseModel):
    group: str
    label: str
    programme_kind: GovernmentProgrammeKind
    count: int
    total: MoneyFigure
    # The most days any line of the group has waited.
    oldest_days: int


class GovernmentOwed(BaseModel):
    generated_at: datetime
    as_of: date
    base_currency: str
    rates: list[FxRateUsed]
    missing_rates: list[str]
    # Over every line after the `group` filter.
    total: MoneyFigure
    count: int
    oldest: GovernmentOwedLine | None
    # Every group with lines, whatever the filter.
    groups: list[GovernmentOwedGroup]
    # At most 200, oldest first.
    items: list[GovernmentOwedLine]
    truncated: bool
