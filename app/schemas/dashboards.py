"""Dashboards: saved sets of report widgets (ADR 0392).

The wire shape follows the frontend's `Dashboard`, `DashboardWidget`, `DashboardCreate` and
`DashboardUpdate` (`lib/api/reports/types.ts`). A widget names a report by key; that key, the
measure, the group-by and the filters are checked against the report catalogue by the service,
so a bad one answers with the ticket's codes (`unknown_report`, `widget_invalid`) and the widget's
index rather than a generic schema error.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from app.core.shipment_constants import SavedViewScope
from app.schemas.common import StrictModel

MAX_WIDGETS = 24
MAX_TITLE = 120

DashboardName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
WidgetTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE)
]
ColumnKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,64}$")]
WidgetId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class WidgetKind(StrEnum):
    KPI = "kpi"
    CHART = "chart"
    TABLE = "table"


class WidgetSize(StrEnum):
    S = "s"
    M = "m"
    L = "l"


class ChartKind(StrEnum):
    """The frontend's `ChartKind` values."""

    BAR = "bar"
    STACKED_BAR = "stacked_bar"
    HBAR = "hbar"
    LINE = "line"
    AREA = "area"
    SEGMENTED = "segmented"
    METER_LIST = "meter_list"
    DIVERGING_BAR = "diverging_bar"


class WidgetCompare(StrEnum):
    PREVIOUS_PERIOD = "previous_period"


class WidgetWrite(StrictModel):
    """A widget as a person saves it. `id` is kept on update when sent (and unique in the
    dashboard); on create every widget gets a new id."""

    id: WidgetId | None = None
    kind: WidgetKind
    title: WidgetTitle | None = None
    # A catalogue key; validated by the service (422 `unknown_report`).
    report_key: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    saved_view_id: uuid.UUID | None = None
    filters: dict[str, JsonValue] = Field(default_factory=dict)
    measure: ColumnKey | None = None
    group_by: ColumnKey | None = None
    chart_kind: ChartKind | None = None
    compare: WidgetCompare | None = None
    size: WidgetSize = WidgetSize.M

    @model_validator(mode="before")
    @classmethod
    def _drop_read_only(cls, data: Any) -> Any:
        # A widget read from the API can be sent back as it is.
        if isinstance(data, dict) and "unavailable" in data:
            return {k: v for k, v in data.items() if k != "unavailable"}
        return data


class WidgetRead(BaseModel):
    id: str
    kind: WidgetKind
    title: str | None
    report_key: str
    saved_view_id: uuid.UUID | None
    filters: dict[str, JsonValue]
    measure: str | None
    group_by: str | None
    chart_kind: ChartKind | None
    compare: WidgetCompare | None
    size: WidgetSize
    # The caller can't see this widget's report, measure, grouping or filters (the frontend shows
    # "Hidden for your role"); the widget carries no data for them.
    unavailable: bool = False


class DashboardCreate(StrictModel):
    name: DashboardName
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    scope: SavedViewScope = SavedViewScope.USER
    widgets: list[WidgetWrite] = Field(default_factory=list, max_length=MAX_WIDGETS)
    is_default: bool = False


class DashboardUpdate(StrictModel):
    name: DashboardName | None = None
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    widgets: list[WidgetWrite] | None = Field(default=None, max_length=MAX_WIDGETS)
    is_default: bool | None = None

    @model_validator(mode="after")
    def _no_nulls(self) -> DashboardUpdate:
        for field in ("name", "widgets", "is_default"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} can't be empty.")
        return self


class DashboardRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    scope: SavedViewScope
    owner_user_id: uuid.UUID | None
    is_default: bool
    widgets: list[WidgetRead]
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    version: int
