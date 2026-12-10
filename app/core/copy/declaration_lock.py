"""#650 declaration lock (ADR 0102 "Declaration lock")

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import DOCUMENT_RECORDS, PAYMENTS

PAYMENTS["invoice_locked_by_declaration"] = (
    "Export declaration {number} is filed, so this invoice can't change. Record the "
    "declaration's amendment first, or use a credit or debit note once the invoice is issued."
)
PAYMENTS["declaration_amendment_invalid"] = (
    "Choose an amendment recorded on the filed export declaration after this record last "
    "changed: each amendment allows one change."
)
DOCUMENT_RECORDS["document_locked_by_declaration"] = (
    "Export declaration {number} is filed, so this commercial invoice can't get a new version. "
    "Record the declaration's amendment first, then revise it citing that amendment."
)
