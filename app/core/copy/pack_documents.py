"""#679 pack documents (ADR 0710)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import DOCUMENT_TYPES

COMPOSE_PACK_FORMS: Final[dict[str, str]] = {
    "doc_type_not_offered": "This document is only drafted for companies in {countries}.",
}
DOCUMENT_TYPES.update({"EVD": "Export value declaration"})
