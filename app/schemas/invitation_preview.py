"""The public invitation preview (#61, ACC-03): what the accept-invitation page may show before the
person signs in or up. Nothing else: no tenant id, no slug, no full email address."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import Role

# The page explains each one; a sent invitation is still `pending` to the invitee, and one the
# auth provider could not deliver shows as `expired` (ask for a new one).
InvitationPreviewStatus = Literal["pending", "expired", "accepted", "revoked"]


class InvitationPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_name: str = Field(description="The inviting workspace's display name.")
    workspace_initial: str = Field(
        min_length=1, max_length=1, description="For the workspace avatar."
    )
    workspace_country: str = Field(description="ISO 3166-1 alpha-2.")
    role: Role
    role_label: str
    invited_by: str | None = Field(description="The inviter's first name.")
    email_masked: str = Field(description="The invited address, masked (`n***@h***.example`).")
    status: InvitationPreviewStatus
    expires_at: datetime
