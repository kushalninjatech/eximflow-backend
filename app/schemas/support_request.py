"""Support request contract (ST-02 error state, SH-05 help menu)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.record_constants import (
    SUPPORT_ERROR_REFERENCE_PATTERN,
    SUPPORT_MESSAGE_MAX,
    SUPPORT_PAGE_MAX,
    SupportRequestKind,
)


class SupportRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: SupportRequestKind
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=SUPPORT_MESSAGE_MAX)
    ] = Field(description="What the person typed, plain text.")
    error_reference: (
        Annotated[str, StringConstraints(pattern=SUPPORT_ERROR_REFERENCE_PATTERN)] | None
    ) = Field(default=None, description="The `request_id` of the error being reported.")
    page: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, max_length=SUPPORT_PAGE_MAX, pattern=r"^/([^/\s]\S*)?$"
            ),
        ]
        | None
    ) = Field(default=None, description="The relative path the person was on.")


class SupportRequestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: SupportRequestKind
    created_at: datetime
    reference: str = Field(description="SUP-<8 characters>, quoted when the team replies.")
