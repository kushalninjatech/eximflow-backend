"""#317 origin certificates (ADR 0359)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import DOCUMENT_TYPES, EVENT_LINES

ORIGIN_CERTIFICATES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that certificate of origin on this shipment.",
    "certificate_line_foreign": "Line {line} isn't a line of this shipment.",
    "criterion_on_non_preferential": (
        "Only a preferential certificate states an origin criterion. Remove the criterion or"
        " make the certificate preferential."
    ),
    "agreement_required": (
        "A preferential certificate names the trade agreement it is issued under."
    ),
    "agreement_on_non_preferential": (
        "A non-preferential certificate isn't issued under a trade agreement. Remove the"
        " agreement or make the certificate preferential."
    ),
    "form_unknown": (
        "{form} isn't a {kind} certificate form for goods from {exporting} to {importing}."
        " Choose one of the listed forms."
    ),
    "issuing_body_invalid": (
        "The issuing body must be one of your parties marked as a certifying body."
    ),
    "origin_country_required": (
        "State the country of origin of line {line}: neither the line nor its product has one."
    ),
    "exporting_country_required": (
        "State the exporting country: the shipment has no origin country."
    ),
    "field_required": "{field} can't be empty.",
    "certificate_transition_invalid": "A certificate that is {status} can't be marked {to}.",
    "certificate_issued_locked": (
        "This certificate has been issued: its form, agreement, countries, issuing body and"
        " lines can't change."
    ),
    "certificate_not_draft": (
        "Only a draft certificate's form, agreement, countries, issuing body and lines can change."
    ),
    "certificate_cancelled": "This certificate was cancelled and can't be changed.",
    "issued_before_applied": (
        "The certificate can't be issued before it was applied for ({applied_on})."
    ),
    "issued_document_invalid": (
        "Link the issued certificate as an uploaded document of type 'Certificate of origin"
        " (issued)' on this shipment."
    ),
    "audit_created": "Certificate of origin {form} added",
    "audit_updated": "Certificate of origin {form} changed",
    "audit_transition": "Certificate of origin {form} {status}",
}
ORIGIN_CERTIFICATE_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "draft",
    "applied": "applied for",
    "issued": "issued",
    "rejected": "rejected",
    "cancelled": "cancelled",
}
ORIGIN_KIND_LABELS: Final[dict[str, str]] = {
    "non_preferential": "non-preferential",
    "preferential": "preferential",
}
EVENT_LINES.update(
    {
        "origin_certificate.created": "Certificate of origin added: {form_code}",
        "origin_certificate.updated": "Certificate of origin changed: {form_code}",
        "origin_certificate.applied": "Certificate of origin applied for: {form_code}",
        "origin_certificate.issued": "Certificate of origin issued: {form_code}",
        "origin_certificate.rejected": "Certificate of origin rejected: {form_code}",
        "origin_certificate.cancelled": "Certificate of origin cancelled: {form_code}",
    }
)
DOCUMENT_TYPES.update({"COO_CERT": "Certificate of origin (issued)"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
