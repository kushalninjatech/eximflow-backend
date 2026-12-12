"""#318 claims (ADR 0378)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import MATCHED_ON_LABELS, SUBJECT_LABELS, TIMER_KIND_LABELS

CLAIMS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that claim.",
    "party_not_found": "We couldn't find that party in this workspace.",
    "shipment_not_found": "We couldn't find that shipment in this workspace.",
    "sales_order_not_found": "We couldn't find that sales order in this workspace.",
    "invoice_not_found": "We couldn't find that invoice in this workspace.",
    "policy_not_found": "We couldn't find that insurance policy in this workspace.",
    "owner_not_found": "The owner must be an active member of this workspace.",
    "owner_cannot_write": "The owner gets the claim's deadline reminders, so choose someone who "
    "can edit claims.",
    "counterparty_required": "Say who the claim is with: choose a party or type a name.",
    "claim_direction": "A {kind} claim is one we file, not one we receive.",
    "claim_currency": "Give every amount of a claim in its currency ({currency}).",
    "claim_currency_unknown": "Use an ISO 4217 currency code, like USD or EUR.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "claimed_required": "Enter the amount claimed.",
    "claim_dates": "Check the dates: none can be in the future, and the loss is found after it "
    "happened.",
    "claim_required": "A claim always has {field}; it can't be cleared.",
    "use_settlement": "A claim is settled by recording its settlement, not by changing its status.",
    "invalid_transition": "A claim can't move from {status} to {to}.",
    "reason_required": "Say why in at least {min} characters.",
    "claim_closed": "This claim is {status}, so it can't be changed.",
    "claim_in_use_settled": "A settled claim stays on record and can't be archived.",
    "claim_in_use_open": "This claim is in progress. Withdraw it before archiving it.",
    "created": "Claim {ref} recorded: {title}",
    "updated": "Claim {ref} changed",
    "status_changed": "Claim {ref} moved from {status} to {to}",
    "archived": "Claim {ref} archived",
    "edited": "Changed {fields}",
    "survey_updated": "Survey updated",
    "time_bar_task": "Claim {ref}: time bar on {date} ({days} left)",
    "time_bar_detail": (
        "The nearest deadline on claim {ref} with {counterparty} is {date}. Notify, file or settle "
        "before then, or record why it no longer applies."
    ),
    "day": "1 day",
    "days": "{n} days",
}
CLAIM_STATUS_LABELS: Final[dict[str, str]] = {
    "draft": "Draft",
    "lodged": "Lodged",
    "surveying": "Surveying",
    "negotiating": "Negotiating",
    "agreed": "Agreed",
    "settled": "Settled",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
}
CLAIM_KIND_LABELS: Final[dict[str, str]] = {
    "quality": "Quality",
    "quantity": "Quantity",
    "transit_damage": "Transit damage",
    "credit_insurance": "Credit insurance",
    "other": "Other",
}
CLAIM_DIRECTION_LABELS: Final[dict[str, str]] = {
    "received": "Received",
    "filed": "Filed",
}
CLAIM_FIELD_LABELS: Final[dict[str, str]] = {
    "title": "title",
    "counterparty_party_id": "counterparty",
    "counterparty_name": "counterparty",
    "counterparty_country": "counterparty country",
    "counterparty_role": "counterparty role",
    "shipment_id": "shipment",
    "sales_order_id": "sales order",
    "invoice_id": "invoice",
    "policy_id": "policy",
    "currency": "currency",
    "claimed_amount": "amount claimed",
    "assessed_amount": "amount assessed",
    "agreed_amount": "amount agreed",
    "fx_rate": "exchange rate",
    "incident_date": "incident date",
    "discovered_on": "discovery date",
    "notified_on": "notification date",
    "due_date": "due date",
    "notice_due_on": "notice deadline",
    "suit_due_on": "suit deadline",
    "description": "description",
    "quantity_affected": "quantity affected",
    "quantity_unit": "quantity unit",
    "root_cause": "root cause",
    "corrective_action": "corrective action",
    "survey": "survey",
    "owner_id": "owner",
}
CLAIM_EVENTS: Final[dict[str, str]] = {
    "claim.created": "Claim recorded",
    "claim.updated": "Claim changed",
    "claim.status_changed": "Claim status changed",
    "claim.archived": "Claim archived",
    "claim.time_bar_reminder": "Claim time bar approaching",
}
SUBJECT_LABELS.update({"claim": "Claim"})
TIMER_KIND_LABELS.update({"claim.time_bar": "a claim's time bar approaching"})
MATCHED_ON_LABELS.update({"title": "Title"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
