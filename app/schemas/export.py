"""List exports (IMX-01, IMX-03)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.core.record_constants import ExportFormat, ExportResource, ExportStatus
from app.schemas.common import CountryCode, StrictModel

ColumnKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class ExportFilters(StrictModel):
    """The list's current filter. Each resource accepts the filters its list screen has."""

    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    status: Annotated[
        list[Annotated[str, StringConstraints(max_length=32)]], Field(max_length=20)
    ] = Field(default_factory=list)
    customer_id: uuid.UUID | None = None
    role: Annotated[str, StringConstraints(max_length=32)] | None = None
    country: CountryCode | None = None
    category: Annotated[str, StringConstraints(max_length=16)] | None = None
    is_dg: bool | None = None
    trade_direction: Annotated[str, StringConstraints(max_length=8)] | None = None
    created_from: AwareDatetime | None = None
    created_to: AwareDatetime | None = None
    include_inactive: bool = False


class ExportCreate(StrictModel):
    resource: ExportResource
    format: ExportFormat = ExportFormat.CSV
    filters: ExportFilters = Field(default_factory=ExportFilters)
    # Column keys in the order wanted; omitted: the resource's default columns.
    columns: Annotated[list[ColumnKey], Field(min_length=1, max_length=60)] | None = None


class ExportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    resource: ExportResource
    resource_label: str = ""
    format: ExportFormat
    filters: dict[str, object]
    columns: list[str]
    status: ExportStatus
    row_count: int | None
    size_bytes: int | None
    file_name: str | None
    error: str | None
    created_at: datetime
    created_by: uuid.UUID | None
    started_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime | None
    # Only on GET /exports/{id} of a ready export: a short-lived signed link.
    download_url: str | None = None
    download_expires_at: datetime | None = None


class ExportColumnRead(BaseModel):
    key: str
    label: str
    default: bool


class ExportResourceRead(BaseModel):
    resource: ExportResource
    label: str
    columns: list[ExportColumnRead]
    filters: list[str]
