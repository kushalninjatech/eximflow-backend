"""Document sets (ADR 0357, DOC-10): documents of one shipment, in order, with originals and
copies, merged into one PDF and sent as one message.

Which documents may be in a set (the shipment's own, each once) and which channels can send it are
the service's 422 `set_document_foreign` / `set_item_duplicate` / `channel_unavailable`, not
generic schema errors.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.common import StrictModel
from app.schemas.money import Notes
from app.schemas.pagination import Page

MAX_ITEMS = 40
MAX_COPIES = 99


class DocumentSetPurpose(StrEnum):
    BANK_PRESENTATION = "bank_presentation"
    BUYER = "buyer"
    CUSTOMS_BROKER = "customs_broker"
    INSURER = "insurer"
    OTHER = "other"


class DocumentSetStatus(StrEnum):
    """draft -> merged -> sent; any change to what the merged file shows -> draft again.
    `awaiting_approval` is reserved for sends an approval holds (today a person's send is the
    approval, so a send goes straight to `sent`)."""

    DRAFT = "draft"
    MERGED = "merged"
    AWAITING_APPROVAL = "awaiting_approval"
    SENT = "sent"


class DocumentSetChannel(StrEnum):
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    # Customer portals are P2 (E11): accepted by the schema, refused 422 `channel_unavailable`.
    PORTAL = "portal"


SetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Count = Annotated[int, Field(ge=0, le=MAX_COPIES)]


class DocumentSetItemIn(StrictModel):
    document_id: uuid.UUID
    originals: Count = 1
    copies: Count = 0


Items = Annotated[list[DocumentSetItemIn], Field(min_length=1, max_length=MAX_ITEMS)]


class DocumentSetCreate(StrictModel):
    name: SetName
    shipment_id: uuid.UUID
    purpose: DocumentSetPurpose
    lc_id: uuid.UUID | None = None
    recipient_party_id: uuid.UUID | None = None
    # In this order: positions 1..n.
    items: Items
    note: Notes | None = None


class DocumentSetUpdate(StrictModel):
    """Fields left out stay as they are; `items`, when sent, replaces the whole list."""

    name: SetName | None = None
    purpose: DocumentSetPurpose | None = None
    lc_id: uuid.UUID | None = None
    recipient_party_id: uuid.UUID | None = None
    items: Items | None = None
    note: Notes | None = None


class DocumentSetSend(StrictModel):
    recipient_party_id: uuid.UUID
    recipient_contact_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=10)]
    channel: DocumentSetChannel = DocumentSetChannel.EMAIL
    note: Notes | None = None
    # A first message to a contact needs this (hard rule 2), as on `POST /messages`.
    confirm_first_contact: bool = False


class DocumentSetItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: uuid.UUID
    document_type_code: str
    doc_number: str | None
    position: int
    originals: int
    copies: int
    # Known once the document's pages are rendered.
    page_count: int | None
    # Finalised (locked) documents are final; anything else is a draft.
    final: bool
    # --- #681 reissue: from the item's generated document (false/empty for uploaded documents).
    out_of_date: bool = False
    changed_fields: list[str] = []
    # --- end #681 reissue


class DocumentSetRead(BaseModel):
    id: uuid.UUID
    name: str
    shipment_id: uuid.UUID
    shipment_ref: str
    purpose: DocumentSetPurpose
    lc_id: uuid.UUID | None
    recipient_party_id: uuid.UUID | None
    recipient_name: str | None
    items: list[DocumentSetItemRead]
    status: DocumentSetStatus
    merged_document_id: uuid.UUID | None
    merged_at: datetime | None
    approval_id: uuid.UUID | None
    note: str | None
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


DocumentSetPage = Page[DocumentSetRead]


# --- #681 reissue (ADR 0711)
class DocumentSetReissued(BaseModel):
    previous_document_id: uuid.UUID
    document_id: uuid.UUID
    generated_document_id: uuid.UUID


class DocumentSetReissueRead(BaseModel):
    document_set: DocumentSetRead
    reissued: list[DocumentSetReissued]
    # Out-of-date items that redraft to the same file: left as they are.
    unchanged: list[uuid.UUID] = []


# --- end #681 reissue
