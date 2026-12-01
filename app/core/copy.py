"""Every display string the API returns lives here, so wording is reviewable in one place.

Product voice (see the prototype's wording rules): never "agent"; say "AI",
"Suggested by AI", or the automation's job name. Verb-first actions.
Keys are stable; values are English and will move to i18n catalogues.
"""

from __future__ import annotations

from typing import Final

AUTOMATION_NAMES: Final[dict[str, str]] = {
    "smart_inbox": "Smart inbox",
    "document_reading": "Document reading",
    "document_check": "Document check",
    "document_drafting": "Document drafting",
    "follow_ups": "Follow-ups",
    "freight_quotes": "Freight quotes",
    "live_tracking": "Live tracking",
    "collections": "Collections",
}

LABELS: Final[dict[str, str]] = {
    "suggested_by_ai": "Suggested by AI",
    "read_by_ai": "Read by AI",
    "ai_analysis": "AI analysis",
    "not_stated": "Not stated",
    "sent_for_you": "Sent for you",
}

HEALTH: Final[dict[str, str]] = {
    "ok": "All systems working",
    "degraded": "Some systems are not responding",
}

REFERENCE: Final[dict[str, str]] = {
    "port_not_found": "We couldn't find a port with that UN/LOCODE.",
    "bad_cursor": "This page link is no longer valid. Reload the list.",
}


FIELD_GROUPS: Final[dict[str, str]] = {
    "parties": "Parties",
    "references": "References",
    "commercial": "Commercial terms",
    "goods": "Goods",
    "lines": "Goods lines",
    "transport": "Transport",
    "equipment": "Containers",
    "dangerous_goods": "Dangerous goods",
    "certificate": "Certificate",
    "insurance": "Insurance",
    "letter_of_credit": "Letter of credit",
    "payment": "Payment",
    "customs": "Customs",
}

DOCUMENTS: Final[dict[str, str]] = {
    "not_found": "Document not found.",
    "empty_file": "The file is empty.",
    "too_large": "The file is larger than {limit_mb} MB. Split it or compress it and try again.",
    "unsupported_type": "Upload a PDF, PNG, JPEG or TIFF file.",
    "rejected": "This file was blocked by the virus scan.",
    "unknown_type": "We don't know the document type {code}.",
    "newer_version_exists": "A newer version of this document exists. Upload against that one.",
    "subject_mismatch": "A new version must stay on the same shipment or order as the one it replaces.",
    "page_not_found": "This page doesn't exist.",
    "page_not_ready": "This page isn't ready yet. Try again in a moment.",
    "field_unknown": "There's no field called {key}.",
    "field_not_found": "This field hasn't been read from the document.",
    "row_required": "Say which row of the table this value belongs to.",
    "row_not_allowed": "This field isn't part of a table, so it has no rows.",
    "render_failed": "We couldn't prepare the pages of this file.",
    "uploaded": "Uploaded {name}",
    "uploaded_version": "Uploaded version {version} of {name}",
    "corrected": "Corrected {label}",
    "confirmed": "Confirmed {label}",
    "read_fields": "Read {count} fields from {name}",
}


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *FIELD_GROUPS.values(),
        *DOCUMENTS.values(),
    ]
