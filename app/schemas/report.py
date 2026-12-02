"""Reports (RPT-01…RPT-09, ADR 0109): the catalogue and a report's data."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, JsonValue

from app.core.payment_constants import FxRateSource
from app.core.record_constants import ExportFormat
from app.core.report_constants import ColumnType, FilterType, ReportKey, Sensitivity

# One cell of a row. Money and quantities are exact decimals (JSON strings); dates are ISO dates;
# times are ISO date-times in the workspace's time zone.
ReportCell = bool | int | Decimal | datetime | date | str | None


class ReportOption(BaseModel):
    code: str
    label: str


class ReportColumnRead(BaseModel):
    key: str
    label: str
    type: ColumnType
    # MONEY: the row column holding the currency, or `currency` when fixed (the base currency).
    currency_column: str | None = None
    currency: str | None = None
    # QUANTITY: the row column holding the unit (UN/ECE Rec 20).
    unit_column: str | None = None
    # REF: the kind of record the cell opens; its id is in the row's `links`.
    link_type: str | None = None
    sortable: bool
    summable: bool
    # Set when the column needs more than reading the report (costs or receivable amounts):
    # the caller sees it because their role may.
    restricted: Sensitivity | None = None
    options: list[ReportOption] | None = None


class ReportFilterRead(BaseModel):
    key: str
    label: str
    type: FilterType
    # ENUM filters take one code or a list.
    multiple: bool = False
    options: list[ReportOption] | None = None
    # A setting of the report (FX rate source) rather than a condition on rows.
    parameter: bool = False


class ReportGroupRead(BaseModel):
    key: str
    label: str


class ReportDefinitionRead(BaseModel):
    key: ReportKey
    title: str
    description: str
    screen: str
    columns: list[ReportColumnRead]
    filters: list[ReportFilterRead]
    group_by: list[ReportGroupRead]
    default_sort: str
    formats: list[ExportFormat]


class ReportCatalogue(BaseModel):
    items: list[ReportDefinitionRead]
    base_currency: str
    time_zone: str


class ReportAmountRead(BaseModel):
    """A total in one currency (money) or unit (quantities); neither for counts. `amount` is null
    when a base-currency total would be partial (a rate is missing)."""

    currency: str | None = None
    unit: str | None = None
    amount: Decimal | None


class ReportTotalsRead(BaseModel):
    count: int
    values: dict[str, list[ReportAmountRead]]


class ReportGroupBlock(BaseModel):
    key: str | None
    label: str | None
    count: int
    values: dict[str, list[ReportAmountRead]]


class ReportRow(BaseModel):
    id: uuid.UUID
    group: str | None = None
    values: dict[str, ReportCell]
    # REF column key -> the id of the record it opens.
    links: dict[str, uuid.UUID]


class ReportRateRead(BaseModel):
    """1 `currency` = `rate` units of the base currency (ADR 0103)."""

    currency: str
    rate: Decimal
    rate_date: date
    source: FxRateSource
    inverse: bool


class ReportData(BaseModel):
    key: ReportKey
    title: str
    as_of: date
    time_zone: str
    generated_at: datetime
    base_currency: str
    filters: dict[str, JsonValue]
    group_by: str | None
    sort: str
    columns: list[ReportColumnRead]
    costs_visible: bool
    amounts_visible: bool
    rows: list[ReportRow]
    # Subtotals of the groups on this page (all of their rows, not just this page's).
    groups: list[ReportGroupBlock]
    totals: ReportTotalsRead
    rates: list[ReportRateRead]
    missing_rates: list[str]
    notes: list[str]
    next_cursor: str | None = None
