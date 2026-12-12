"""#283 realisation requests (ADR 0375)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS

REALISATION_REQUESTS: Final[dict[str, str]] = {
    "not_found": "Realisation request not found.",
    "request_not_in_pack": (
        "Your country pack ({pack}) has no rule for {kind} requests, so EximFlow can't record one."
    ),
    "invoice_not_found": "One of the invoices isn't in this workspace.",
    "invoice_not_open": (
        "Invoice {ref} has nothing left to realise (it is {status}). Pick open invoices only."
    ),
    "invoice_not_tracked": (
        "Invoice {ref} isn't an export your country pack tracks realisation for."
    ),
    "mixed_currency": "The invoices are in different currencies. Raise one request per currency.",
    "mixed_entity": (
        "The invoices belong to different legal entities. Raise one request per entity."
    ),
    "realisation_not_found": "One of the realisation records isn't in this workspace.",
    "realisation_not_open": "Realisation record of {ref} is {status}, not open.",
    "realisation_other_pack": (
        "Realisation record of {ref} follows the {pack} pack, not your workspace's {home} pack."
    ),
    "realisation_other_invoice": (
        "Realisation record of {ref} belongs to an invoice that isn't in this request."
    ),
    "request_exists": (
        "{ref} is already in {request}, a {kind} request that is still {status}. Withdraw it or"
        " wait for the bank's decision."
    ),
    "requested_date_required": "Give the new deadline you are asking the bank for.",
    "requested_date_not_later": ("The new deadline must be after the current one ({deadline})."),
    "amount_required": "Give the amount to write off or reduce.",
    "field_not_for_kind": "{field} doesn't apply to a {kind} request.",
    "amount_precision": "{currency} amounts have at most {places} decimal places.",
    "amount_exceeds_outstanding": (
        "The amount is more than the invoices still owe ({outstanding})."
    ),
    "invalid_transition": "A {status} request can't be marked {to}.",
    "request_closed": "This request is {status}; it can't be changed.",
    "bank_reference_required": "Give the bank's reference for its approval.",
    "decided_on_without_decision": (
        "A decision date goes with approving or rejecting the request."
    ),
    "decided_on_in_future": "The bank's decision date can't be after today ({today}).",
    "above_pack_limit": "{label}: {actual} is above {value} {unit}.",
    "limit_not_checked": "{label}: couldn't compare with {value} {unit}.",
    "created": "{kind} request {ref} raised",
    "updated": "Realisation request {ref} changed",
    "status_changed": "Realisation request {ref} marked {status}",
    # Reason of the internal credit note an approved write-off or reduction books (ADR 0375).
    "note_reason_write_off": "Write-off approved by {bank} ref {reference} ({ref})",
    "note_reason_reduction": "Reduction approved by {bank} ref {reference} ({ref})",
    "default_authority": "the bank",
    "extension_entry": "Extension approved by {bank} ref {reference} ({ref})",
}
REALISATION_REQUEST_KIND_LABELS: Final[dict[str, str]] = {
    "extension": "Extension of time",
    "write_off": "Write-off",
    "reduction": "Reduction in value",
}
REALISATION_REQUEST_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "sent": "Sent to bank",
    "approved": "Approved",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
REALISATION_REQUEST_EVENTS: Final[dict[str, str]] = {
    "realisation_request.created": "Realisation request raised",
    "realisation_request.updated": "Realisation request changed",
    "realisation_request.sent": "Realisation request sent to the bank",
    "realisation_request.approved": "Realisation request approved by the bank",
    "realisation_request.rejected": "Realisation request rejected by the bank",
    "realisation_request.withdrawn": "Realisation request withdrawn",
    "realisation.extension_approved": "Realisation deadline extended",
}
SUBJECT_LABELS.update({"realisation_request": "Realisation request"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
