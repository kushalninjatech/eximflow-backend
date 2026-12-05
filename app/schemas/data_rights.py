"""Workspace export and deletion (ADR 0068)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import DataRequestKind, DataRequestStatus
from app.schemas.common import StrictModel


class WorkspaceDeleteRequest(StrictModel):
    """Typed confirmation: the workspace name exactly as shown."""

    confirm_name: str = Field(min_length=1, max_length=200)


# --- #73 retention per record type (ADR 0282)
class RetentionSummaryItem(BaseModel):
    """Documents of one type a deletion keeps, and the rule that keeps the longest of them."""

    document_type: str
    count: int
    retain_until_max: date
    basis: str  # "IN:BOOKS_OF_ACCOUNT", "EU:ACCOUNTING_VOUCHERS:DE" or "default"
    # Some of them count from a start the product couldn't compute exactly (ADR 0282).
    start_assumed: bool


# --- end #73


class DataRequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: DataRequestKind
    status: DataRequestStatus
    requested_by: uuid.UUID | None
    created_at: datetime
    scheduled_for: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime | None
    size_bytes: int | None
    sha256: str | None
    summary: dict[str, Any]
    error: str | None
    # Export only, while ready: a short-lived download link.
    download_url: str | None = None
    # Deletion only: what the law of the workspace's country requires us to keep.
    retention_basis: str | None = None
    # --- #73 Deletion only: the statutory documents kept, per document type (ADR 0282).
    retention_summary: list[RetentionSummaryItem] | None = None
