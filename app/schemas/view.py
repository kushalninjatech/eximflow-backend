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

GroupBy = Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,32}$")]
ViewName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


def _check_filters(value: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if len(json.dumps(value, separators=(",", ":"))) > MAX_FILTERS_BYTES:
        raise ValueError("Filters are too large.")
    return value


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

    @field_validator("filters")
    @classmethod
    def _filters(cls, v: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return _check_filters(v)


class SavedViewUpdate(StrictModel):
    name: ViewName | None = None
    layout: ViewLayout | None = None
    group_by: GroupBy | None = None
    filters: dict[str, JsonValue] | None = None
    show_empty: bool | None = None

    @field_validator("filters")
    @classmethod
    def _filters(cls, v: dict[str, JsonValue] | None) -> dict[str, JsonValue] | None:
        if v is None:
            raise ValueError("filters can't be empty; send {} to clear them.")
        return _check_filters(v)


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
    version: int
    created_at: datetime
    updated_at: datetime
