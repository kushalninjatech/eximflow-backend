"""Share links (SHP-21, ADR 0391).

The wire shape is the frontend's `ShareLink`, `ShareLinkCreated`, `ShareLinkCreate` and
`ShareLinkFilters` (`lib/api/share-links/types.ts`), field for field. The token and the URL appear
only on `ShareLinkCreated`, the response to the create; reads never carry them, nor the hash.

The expiry window, the document set and the shipment are checked by the service, so bad input
answers with the ticket's codes (`expiry_out_of_range`, `document_set_empty`,
`documents_not_on_shipment`) rather than a generic schema error.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from app.core.share_tokens import ShareLinkStatus, ShareSubjectType
from app.schemas.common import Email, StrictModel

MAX_DOCUMENTS = 100

RecipientName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
ShareNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class ShareLinkCreate(StrictModel):
    subject_type: ShareSubjectType
    shipment_id: uuid.UUID
    # A document set's documents (all on `shipment_id`); leave empty for a whole shipment.
    document_ids: Annotated[list[uuid.UUID], Field(max_length=MAX_DOCUMENTS)] = Field(
        default_factory=list
    )
    recipient_name: RecipientName
    recipient_email: Email | None = None
    show_commercial: bool = False
    allow_download: bool = False
    note: ShareNote | None = None
    # Required; in the future and at most 90 days ahead.
    expires_at: AwareDatetime


class ShareLinkRead(BaseModel):
    id: uuid.UUID
    subject_type: ShareSubjectType
    shipment_id: uuid.UUID
    shipment_ref: str
    document_ids: list[uuid.UUID]
    recipient_name: str
    recipient_email: str | None
    show_commercial: bool
    allow_download: bool
    note: str | None
    expires_at: datetime
    status: ShareLinkStatus
    # The token's last four characters, to tell links apart.
    token_hint: str
    created_by_name: str
    created_at: datetime
    revoked_at: datetime | None
    revoked_by_name: str | None
    last_viewed_at: datetime | None
    view_count: int


class ShareLinkCreated(ShareLinkRead):
    """The only response that carries the token and its URL: they are never shown again."""

    token: str
    url: str
