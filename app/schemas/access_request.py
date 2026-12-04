"""Access request contract (ST-03 "No access" state)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ACCESS_REQUEST_PATH_PATTERN = r"^/[A-Za-z0-9/_\-\[\]]{0,200}$"
ACCESS_REQUEST_WHAT_MAX = 80
ACCESS_REQUEST_MESSAGE_MAX = 500


class AccessRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Annotated[str, StringConstraints(pattern=ACCESS_REQUEST_PATH_PATTERN)] = Field(
        description="The in-app path the member could not open. Display data only: never fetched.",
        examples=["/payments/margin"],
    )
    what: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, min_length=1, max_length=ACCESS_REQUEST_WHAT_MAX
            ),
        ]
        | None
    ) = Field(
        default=None, description="A short plain-text label for the page.", examples=["Margins"]
    )
    message: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, min_length=1, max_length=ACCESS_REQUEST_MESSAGE_MAX
            ),
        ]
        | None
    ) = Field(default=None, description="Why the member needs it, plain text.")


class AccessRequestRead(BaseModel):
    requested_at: datetime = Field(description="When the request was first made (UTC).")
    notified: int = Field(
        ge=0, description="How many owners and admins were notified; 0 for a repeat."
    )
    already_requested: bool = Field(
        description="True when the same member asked for the same page in the last 24 hours."
    )
