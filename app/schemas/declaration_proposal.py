"""The export declaration proposed from a filed shipping bill's document (#648, ADR 0720; CUS-04).

Suggest mode: nothing here is stored. `create` is a body `POST /customs-declarations` accepts;
`update` holds only the fields that differ from the stored declaration, for
`PATCH /customs-declarations/{id}`.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

from app.schemas.common import StrictModel
from app.schemas.customs import DeclarationCreate, DeclarationUpdate


class DeclarationProposalIn(StrictModel):
    document_id: uuid.UUID


class DeclarationProposalSource(BaseModel):
    """Where a proposed value came from: the document's field (review status, text, evidence)."""

    path: str
    field_key: str
    row_index: int | None
    document_field_id: uuid.UUID
    status: str
    value_text: str | None
    quote: str | None
    page: int | None


class DeclarationProposalIssue(BaseModel):
    """What the country pack (or the declaration form) would refuse or warn about."""

    path: str
    code: str
    message: str
    severity: Literal["error", "warning"]


class DeclarationProposalMismatch(BaseModel):
    """A difference between the document and the shipment's invoice side (ADR 0720 rules)."""

    field_key: str
    label: str
    row_ref: str | None
    result: Literal["blocking", "check"]
    rule: str
    declaration_value: str | None
    invoice_value: str | None
    invoice_source: str | None
    # The pack says this difference holds up the IGST refund (IN, on payment of IGST only).
    blocks_igst_refund: bool


class DeclarationProposalRead(BaseModel):
    """`update` lists only what changes (sent fields are applied; `{}`: nothing to change)."""

    document_id: uuid.UUID
    shipment_id: uuid.UUID
    country: str
    type_code: str
    action: Literal["create", "update"]
    existing_declaration_id: uuid.UUID | None
    existing_version: int | None
    create: DeclarationCreate | None
    update: DeclarationUpdate | None
    sources: list[DeclarationProposalSource]
    not_read: list[str]
    issues: list[DeclarationProposalIssue]
    mismatches: list[DeclarationProposalMismatch]
    # Plain-language notes on how the comparison was made (#955), e.g. no GSTR-1 line uploaded.
    notes: list[str] = []
