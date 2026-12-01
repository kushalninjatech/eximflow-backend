"""Guards shared by every write to a document (ADRs 0094, 0095): archived and finalised
documents are read-only."""

from __future__ import annotations

from app.core import copy
from app.core.exceptions import ConflictError
from app.models.document import Document
from app.services.subject_access import ensure_not_archived


def document_name(doc: Document) -> str:
    name = copy.DOCUMENT_TYPES.get(doc.document_type_code, doc.document_type_code)
    return f"{name} {doc.doc_number}" if doc.doc_number else name


def ensure_writable(doc: Document) -> None:
    """Archived (409 `subject_archived`) or finalised (409 `document_locked`) documents are
    read-only."""
    ensure_not_archived(doc.archived_at)
    if doc.locked_at is not None:
        raise ConflictError(copy.DOCUMENT_RECORDS["locked"], details={"code": "document_locked"})
