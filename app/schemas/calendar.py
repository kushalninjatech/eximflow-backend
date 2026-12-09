"""Holiday overrides and business-day arithmetic (#35)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.models.calendar import HolidayOverrideKind
from app.schemas.common import CountryCode


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


# `NIR` and `GB-NIR` are both accepted; the service stores `GB-NIR`.
Subdivision = Annotated[
    str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z0-9-]{1,6}$")
]


class HolidayOverrideCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country: CountryCode
    subdivision: Subdivision | None = None
    day: dt.date
    kind: HolidayOverrideKind
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class HolidayOverrideRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    country: str
    subdivision: str | None
    day: dt.date
    kind: HolidayOverrideKind
    reason: str
    archived_at: dt.datetime | None
    created_at: dt.datetime
    updated_at: dt.datetime


class HolidayItem(BaseModel):
    day: dt.date
    name: str
    source: Literal["library", "workspace"]
    # None for a library holiday nobody changed; "add" / "remove" for a workspace override
    # (a removed library holiday is listed with its library name and kind "remove").
    kind: HolidayOverrideKind | None
    override_id: uuid.UUID | None


class HolidayOverrideItem(BaseModel):
    """Every live override of the year, so a person can always find and undo one."""

    override_id: uuid.UUID
    day: dt.date
    kind: HolidayOverrideKind
    subdivision: str | None
    reason: str
    # False when it changes nothing: an `add` on a day the library already lists, a `remove` on
    # a day that is no holiday, or a change for a subdivision this calendar does not use.
    effective: bool


class HolidayList(BaseModel):
    country: str
    year: int
    calendar_known: bool
    items: list[HolidayItem]
    overrides: list[HolidayOverrideItem]


class BusinessDay(BaseModel):
    date: dt.date = Field(description="The day `days` business days after `from`.")
    calendar_known: bool = Field(
        description="False when the country's pack has no calendar: Saturday-Sunday, no holidays."
    )
