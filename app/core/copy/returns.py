"""#294 returns (ADR 0413)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

RETURNS: Final[dict[str, str]] = {
    "return_not_found": "We couldn't find that return.",
    "buyer_not_found": "We couldn't find that buyer in this workspace.",
    "shipment_not_found": "We couldn't find that shipment in this workspace.",
    "invoice_not_found": "We couldn't find that invoice in this workspace.",
    "line_not_found": "We couldn't find that shipment line.",
    "shipment_not_export": "Only goods we exported can be returned: {ref} is an import.",
    "buyer_not_on_shipment": "That buyer isn't the customer on shipment {ref}.",
    "invoice_not_for_shipment": "Invoice {number} isn't for shipment {ref}.",
    "line_not_on_shipment": "That line isn't on shipment {ref}.",
    "invoice_line_unsupported": (
        "Invoices don't carry lines of their own yet: pick the shipment line instead."
    ),
    "line_without_product": "Line {line_no} of {ref} has no product, so it can't be returned.",
    "unit_not_on_line": (
        "Line {line_no} is counted in {units}: return it in one of those, not {unit}."
    ),
    "quantity_exceeds_shipped": (
        "Only {available} {unit} of line {line_no} can still come back"
        " ({shipped} shipped, {returned} already returned)."
    ),
    "duplicate_line": "A shipment line can appear only once on a return.",
    "not_editable": "This return is {status} and can't be changed any more.",
    "transition_not_allowed": "A return that is {status} can't be moved to {to}.",
    "transition_not_physical": "Nothing comes back on this return, so it can't be {to}.",
    "transition_physical": "The goods come back on this return: record them in transit first.",
    "cancel_has_records": (
        "This return already has a credit note or a re-import shipment: cancel those first."
    ),
    "reason_required": "Say why you are cancelling this return.",
    "finance_required": "Agreeing a credit note needs finance access.",
    "trade_required": "Agreeing a return needs trade access.",
    "credit_note_needs_invoice": "Link the invoice first: a credit note is raised against it.",
    "credit_note_needs_value": (
        "The returned lines have no value, so there is no amount to credit."
    ),
    "credit_note_currency": (
        "The returned goods are valued in {currency} but invoice {number} is in {invoice_currency}."
    ),
    "reimport_not_applicable": "Nothing comes back on this return, so there is nothing to re-import.",
    "reimport_exists": "This return already has its re-import shipment ({ref}).",
    "reimport_not_agreed": "Agree the return before creating its re-import shipment.",
    "created": "Created return {ref} from shipment {shipment}",
    "updated": "Changed return {ref}",
    "agreed": "Agreed return {ref}: {resolution}",
    "agreed_credit_note": "Agreed return {ref}: credit note {note} for {amount}",
    "reimport_created": "Created re-import shipment {shipment} for return {ref}",
    "status_changed": "Return {ref} moved from {status} to {to}",
    "note_reason": "Return {ref}: {count} line(s) sent back ({reasons})",
    "next_replacement": "Create a replacement order for the returned goods.",
    "next_repair": "Repair the goods and ship them back to the buyer.",
    "stock_not_tracked": (
        "Received goods are not booked into stock from a return yet: record them as a lot by"
        " hand, on hold until checked."
    ),
    "line_unit_changed": (
        "Line {line_no} is now counted in {units}, but return {return_ref} counts it in {unit}:"
        " set the shipment line's unit back first."
    ),
    "line_removed_agree": (
        "{count} line(s) of return {ref} are no longer on the shipment: take them off the return,"
        " then agree it."
    ),
    "line_removed_reimport": (
        "{count} line(s) of return {ref} are no longer on shipment {shipment}, so the re-import"
        " shipment can't carry them: create it by hand."
    ),
}
RETURN_RESOLUTION_LABELS: Final[dict[str, str]] = {
    "credit_note": "Credit note",
    "replacement": "Replacement",
    "repair": "Repair",
    "discount_kept": "Buyer keeps the goods at a discount",
    "write_off": "Write-off",
}
RETURN_REASON_LABELS: Final[dict[str, str]] = {
    "quality": "Quality",
    "damage": "Damage",
    "wrong_item": "Wrong item",
    "short_shelf_life": "Short shelf life",
    "excess": "Excess quantity",
    "other": "Other",
}
RETURN_EVENTS: Final[dict[str, str]] = {
    "return.created": "Return opened",
    "return.updated": "Return changed",
    "return.agreed": "Return agreed",
    "return.reimport_created": "Re-import shipment created",
    "return.in_transit": "Returned goods in transit",
    "return.received": "Returned goods received",
    "return.closed": "Return closed",
    "return.cancelled": "Return cancelled",
}
SUBJECT_LABELS.update({"return": "Return"})
# The activity feed reads `EVENT_LINES`, not a payload label.
EVENT_LINES.update(RETURN_EVENTS)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
