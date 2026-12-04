"""Outside people (`/workspace/external-users`, ADR 0410): the shapes the "Outside people" screen
uses (frontend `lib/api/portals/types.ts`: `ExternalUser`, `ExternalUserCreate`,
`ExternalUserUpdate`, `ExternalAccess`)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.core.constants import ExternalAccessMode, ExternalUserKind, ExternalUserStatus
from app.schemas.access import Language
from app.schemas.common import Email, StrictModel

PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# One person's grants: enough for a broker on a busy lane, small enough to validate in one query.
MAX_GRANTS = 500


class ExternalAccess(StrictModel):
    """Every record of their company in their role (`all_for_party`: any ids sent are ignored and
    none are stored), or exactly the records picked here (`selected`)."""

    mode: ExternalAccessMode
    shipment_ids: Annotated[list[uuid.UUID], Field(max_length=MAX_GRANTS)] = Field(
        default_factory=list
    )
    purchase_order_ids: Annotated[list[uuid.UUID], Field(max_length=MAX_GRANTS)] = Field(
        default_factory=list
    )


class ExternalAccessRead(BaseModel):
    mode: ExternalAccessMode
    shipment_ids: list[uuid.UUID]
    purchase_order_ids: list[uuid.UUID]


class ExternalUserCreate(StrictModel):
    """Inviting sends the portal invitation: the member's click is the approval."""

    email: Email
    name: PersonName
    kind: ExternalUserKind
    party_id: uuid.UUID
    access: ExternalAccess
    language: Language = "en"


class ExternalUserUpdate(StrictModel):
    name: PersonName | None = None
    access: ExternalAccess | None = None
    language: Language | None = None
    # Suspend or lift a suspension; `invited` is the server's.
    status: Literal["active", "suspended"] | None = None


class ExternalUserRead(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    kind: ExternalUserKind
    party_id: uuid.UUID
    party_name: str
    party_country: str
    access: ExternalAccessRead
    language: str
    status: ExternalUserStatus
    invited_at: datetime
    invited_by_name: str
    invite_expires_at: datetime | None
    last_seen_at: datetime | None
    # Their uploads waiting for review (0 until the uploads ticket of #12).
    pending_uploads: int = 0
    version: int
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
