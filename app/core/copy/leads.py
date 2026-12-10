"""#316 leads

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import (
    IMPORT_DUPLICATE_REASONS,
    IMPORT_FIELD_LABELS,
    IMPORT_FIELD_NOTES,
    IMPORT_KIND_LABELS,
    IMPORT_ROW_ERRORS,
    NOTIFICATION_KIND_LABELS,
    NOTIFICATION_TEXT,
)

LEADS: Final[dict[str, str]] = {
    "source_not_found": "Lead source not found.",
    "signature_invalid": (
        "The lead's signature doesn't match. Sign the raw body with the source's secret "
        "(X-EximFlow-Signature: sha256=<hex HMAC-SHA256>)."
    ),
    "body_invalid": "Send the lead as a JSON object or as a form (name=value&...).",
    "lead_empty": "The lead has no email, phone, message or product we could read.",
    "too_large": "A lead can be at most {limit_kb} KB.",
    "too_many": "Too many leads for this source. Try again in {seconds} seconds.",
    "name_taken": "A lead source named '{name}' already exists.",
    "owner_not_member": "The default owner must be an active member of this workspace.",
    "marketplace_kind": "Only a marketplace source can name a marketplace.",
}
NOTIFICATION_KIND_LABELS["lead_received"] = "New leads"
NOTIFICATION_TEXT["lead_received"] = {
    "title": "New lead from {source}",
    "body": "{record} · {who}",
}
IMPORT_KIND_LABELS["leads"] = "leads"
IMPORT_FIELD_LABELS.update(
    {
        "message": "Message",
        "lead_reference": "Lead reference",
        "lead_source": "Lead source",
    }
)
IMPORT_FIELD_NOTES["leads"] = {
    "lead_source": (
        "The name of one of your lead sources (Settings, Lead sources). Leave it empty for a "
        "marketplace export without a source."
    ),
    "lead_reference": (
        "The marketplace's own id of the lead. The same id twice from the same lead source (or "
        "twice with no lead source) is a duplicate."
    ),
    "contact_name": "The buyer's name, as the lead gave it. Not checked.",
    "legal_name": "The buyer's company, as the lead gave it. No party is created from it.",
    "email": "The buyer's email. The same email and product within 14 days is a duplicate.",
    "phone": "The buyer's phone number.",
    "country": "The buyer's country, as the lead gave it.",
    "name": "What the buyer asked for, in their words.",
    "quantity": "The quantity in the buyer's words, like 2 FCL monthly.",
    "message": "The buyer's message.",
}
IMPORT_ROW_ERRORS.update(
    {
        "lead_source_unknown": "No lead source is named '{value}'. Add it in Settings first.",
        "lead_unreachable": "Add an email or phone number for this lead.",
        "lead_email_invalid": "'{value}' isn't an email address.",
    }
)
IMPORT_DUPLICATE_REASONS.update(
    {
        "lead_source_ref": "Same lead reference as {other}",
        "lead_email_product": "Same email and product within 14 days as {other}",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
