"""The data behind a generated document, its logged changes, finalising, revising, versions and
diffs (DOC-04, DOC-06, DOC-07, DOC-08; ADR 0095)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, JsonValue, StringConstraints

from app.core.compose_constants import ComposeDocType, GeneratedStatus
from app.core.document_constants import DocumentSource, DocumentStatus
from app.schemas.common import StrictModel
from app.schemas.compose import FindingSummary, GeneratedDocumentRead
from app.schemas.document import DocumentRead

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
OverridePath = Annotated[
    str, StringConstraints(pattern=r"^[a-z_][a-z0-9_]*(\.[a-z0-9_]+)*$", max_length=200)
]


class OverrideRead(BaseModel):
    """A value a person set over master data."""

    path: str
    value: Any
    # What master data says (None: master data has nothing there).
    original: Any
    changed_by: uuid.UUID | None
    changed_at: datetime | None


class OverrideLogRead(BaseModel):
    """One logged change: who, when, old -> new (newest first)."""

    path: str
    old_value: Any
    new_value: Any
    reason: str | None
    document_id: uuid.UUID
    changed_by: uuid.UUID | None
    changed_at: datetime


class DocumentDataRead(BaseModel):
    document_id: uuid.UUID
    generated_document_id: uuid.UUID
    document_type_code: ComposeDocType
    document_version: int
    status: GeneratedStatus
    locked: bool
    # ETag of `PUT /documents/{id}/data`.
    version: int
    # What the document prints from (master data with the changes applied) and master data alone.
    data: dict[str, Any]
    base: dict[str, Any]
    overrides: list[OverrideRead]
    history: list[OverrideLogRead]
    # Path prefixes and last segments that can't be changed here (amounts, our bank, the LC...).
    locked_paths: list[str]
    blocking_count: int
    findings: list[FindingSummary]


class DocumentDataUpdate(StrictModel):
    """The full set of changes over master data (a path left out goes back to master data)."""

    overrides: Annotated[dict[OverridePath, JsonValue], Field(max_length=200)]
    reason: Reason | None = None


class FinalizeResult(BaseModel):
    document: DocumentRead
    generated_document: GeneratedDocumentRead | None = None
    # Pending "finalize document" approvals closed because a person finalised it here.
    closed_approval_ids: list[uuid.UUID] = Field(default_factory=list)


class ReviseRequest(StrictModel):
    reason: Reason
    # --- #650: the declaration amendment that allows revising a declaration-locked CI.
    declaration_amendment_event_id: uuid.UUID | None = None


class RevisionRead(BaseModel):
    document: DocumentRead
    generated_document: GeneratedDocumentRead
    previous_document_id: uuid.UUID
    # Changes of the previous version that no longer apply to the current master data.
    dropped_overrides: list[str]


class DocumentVersionRead(BaseModel):
    id: uuid.UUID
    version: int
    is_current: bool
    source: DocumentSource
    status: DocumentStatus
    doc_number: str | None
    original_filename: str
    sha256: str
    locked_at: datetime | None
    locked_by: uuid.UUID | None
    revision_reason: str | None
    archived_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    generated_document_id: uuid.UUID | None
    generated_status: GeneratedStatus | None
    override_count: int


class DiffChange(BaseModel):
    path: str
    label: str
    old: Any
    new: Any


class DocumentDiffRead(BaseModel):
    document_id: uuid.UUID
    version: int
    against_id: uuid.UUID
    against_version: int
    # `data` for generated documents (their data), `fields` for received ones (key fields).
    basis: str
    changes: list[DiffChange]


# --- #331 signing (ADR 0362)
from app.schemas.signing import SignRequest  # noqa: E402


class FinalizeRequest(StrictModel):
    """Optional body of `POST /documents/{id}/finalize`: sign the finalised PDF as well."""

    sign: SignRequest | None = None


# --- end #331
