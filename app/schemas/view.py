"""View preferences (per user and page, with a team default) and saved views."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, field_validator

from app.core.shipment_constants import SavedViewScope, ViewLayout, ViewPage
from app.schemas.common import StrictModel

MAX_FILTERS_BYTES = 8_000
# --- #603 saved view state
MAX_DISPLAY_BYTES = 2_000
MAX_VIEW_COLUMNS = 100

GroupBy = Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,32}$")]
ViewName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ViewSort = Annotated[str, StringConstraints(pattern=r"^-?[a-z][a-z0-9_]{0,38}$")]
ColumnKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,38}$")]
# --- end #603


def _check_filters(value: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if len(json.dumps(value, separators=(",", ":"))) > MAX_FILTERS_BYTES:
        raise ValueError("Filters are too large.")
    return value


# --- #603 saved view state
def _check_columns(value: list[str] | None) -> list[str] | None:
    if value is not None and len(set(value)) != len(value):
        raise ValueError("Columns can't repeat.")
    return value


def _check_display(value: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if len(json.dumps(value, separators=(",", ":")).encode()) > MAX_DISPLAY_BYTES:
        raise ValueError("Display settings are too large.")
    return value


_COLUMNS_DOC = (
    "Column keys in display order; null means the report's default columns. Checked against "
    "the report on report pages."
)
_DISPLAY_DOC = (
    "Presentation hints the server stores without reading (up to 2,000 bytes). Recommended: "
    '{"show": "table"|"chart"|"both", "chart": {"kind", "measure", "dimension", "series_by", '
    '"top"} | null}.'
)
# --- end #603


class ViewPreferenceWrite(StrictModel):
    layout: ViewLayout = ViewLayout.LIST
    group_by: GroupBy | None = None
    filters: dict[str, JsonValue] = Field(default_factory=dict)
    show_empty: bool = False

    @field_validator("filters")
    @classmethod
    def _filters(cls, v: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _check_filters(v)


class ViewPreferenceRead(BaseModel):
    page: ViewPage
    layout: ViewLayout
    group_by: str | None
    filters: dict[str, JsonValue]
    show_empty: bool
    # Where these settings came from: the user's own, the team default, or the built-in default.
    source: Literal["user", "team", "default"]
    updated_at: datetime | None = None


class SavedViewCreate(StrictModel):
    page: ViewPage
    name: ViewName
    scope: SavedViewScope = SavedViewScope.USER
    layout: ViewLayout = ViewLayout.LIST
    group_by: GroupBy | None = None
    filters: dict[str, JsonValue] = Field(default_factory=dict)
    show_empty: bool = False
    # --- #603 saved view state
    sort: ViewSort | None = Field(default=None, description="A column key; `-` for descending.")
    columns: list[ColumnKey] | None = Field(
        default=None, min_length=1, max_length=MAX_VIEW_COLUMNS, description=_COLUMNS_DOC
    )
    display: dict[str, JsonValue] = Field(default_factory=dict, description=_DISPLAY_DOC)
    # --- end #603

    @field_validator("filters")
    @classmethod
    def _filters(cls, v: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _check_filters(v)

    # --- #603 saved view state
    @field_validator("columns")
    @classmethod
    def _columns(cls, v: list[str] | None) -> list[str] | None:
        return _check_columns(v)

    @field_validator("display")
    @classmethod
    def _display(cls, v: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _check_display(v)

    # --- end #603


class SavedViewUpdate(StrictModel):
    name: ViewName | None = None
    layout: ViewLayout | None = None
    group_by: GroupBy | None = None
    filters: dict[str, JsonValue] | None = None
    show_empty: bool | None = None
    # --- #603 saved view state
    sort: ViewSort | None = Field(
        default=None, description="A column key; null clears it (the report's default sort)."
    )
    columns: list[ColumnKey] | None = Field(
        default=None, min_length=1, max_length=MAX_VIEW_COLUMNS, description=_COLUMNS_DOC
    )
    display: dict[str, JsonValue] | None = Field(default=None, description=_DISPLAY_DOC)
    # --- end #603

    @field_validator("filters")
    @classmethod
    def _filters(cls, v: dict[str, JsonValue] | None) -> dict[str, JsonValue] | None:
        if v is None:
            raise ValueError("filters can't be empty; send {} to clear them.")
        return _check_filters(v)

    # --- #603 saved view state
    @field_validator("columns")
    @classmethod
    def _columns(cls, v: list[str] | None) -> list[str] | None:
        return _check_columns(v)

    @field_validator("display")
    @classmethod
    def _display(cls, v: dict[str, JsonValue] | None) -> dict[str, JsonValue]:
        if v is None:
            raise ValueError("display can't be empty; send {} to clear it.")
        return _check_display(v)

    # --- end #603


class SavedViewRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    page: ViewPage
    name: str
    scope: SavedViewScope
    owner_user_id: uuid.UUID | None
    layout: ViewLayout
    group_by: str | None
    filters: dict[str, JsonValue]
    show_empty: bool
    # --- #603 saved view state (defaults keep partial data valid)
    sort: str | None = None
    columns: list[str] | None = None
    display: dict[str, JsonValue] = Field(default_factory=dict)
    # --- end #603
    version: int
    created_at: datetime
    updated_at: datetime
