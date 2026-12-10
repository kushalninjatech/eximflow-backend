"""#284 guarantees

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS, TIMER_KIND_LABELS

BANK_GUARANTEES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that bank guarantee.",
    "party_not_found": "We couldn't find that party in this workspace.",
    "bank_not_found": "We couldn't find that bank.",
    "party_role_mismatch": "{name} isn't recorded as a bank. Pick a party with the role bank.",
    "currency_invalid": "Choose an ISO 4217 currency for the guarantee.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "expiry_before_issue": "The expiry date can't be before the issue date.",
    "claim_period_before_issue": "The claim period can't end before the issue date.",
    "linked_record_invalid": (
        "Link the guarantee to at most one order, letter of credit or customs record, and pick "
        "one that exists."
    ),
    "field_locked": (
        "Once a guarantee is active its {field} can't change. Record a reduction or an extension "
        "instead."
    ),
    "not_editable": "A guarantee that is {status} can't be changed.",
    "transition_not_allowed": "A guarantee that is {status} can't be moved to {to}.",
    "event_not_allowed": "A guarantee that is {status} can't take a {kind}.",
    "event_invalid": "A {kind} doesn't take that field.",
    "reason_required": "Say why you are cancelling this guarantee.",
    "event_before_issue": "That date is before the guarantee was issued.",
    "amount_required": "A {kind} needs an amount.",
    "result_required": "A claim needs a result: paid, refused or pending.",
    "reduction_not_lower": "A reduction must lower the amount below {current}.",
    "claim_exceeds_amount": "A claim can't be more than the current amount of {current}.",
    "extension_not_later": "An extension must move the expiry date later than {expiry}.",
    "label": "Bank guarantee",
    "created": "Bank guarantee {label} recorded: {amount}",
    "updated": "Bank guarantee {label} changed",
    "activated": "Bank guarantee {label} is active",
    "reduced": "Bank guarantee {label} reduced to {amount}",
    "claimed": "Claim of {amount} on bank guarantee {label}: {result}",
    "extended": "Bank guarantee {label} extended to {date}",
    "released": "Bank guarantee {label} released",
    "cancelled": "Bank guarantee {label} cancelled",
    "expired": "Bank guarantee {label} expired on {date}",
    "what": "{amount} guarantee",
    "when_expiry": "expires on {date} ({days} days left)",
    "when_claim_end": "claim period ends on {date}",
    "detail_expiry": (
        "{amount} guarantee {label} expires on {date}. Ask the bank to release it, or extend it, "
        "before then; the bank keeps charging commission until the original is returned."
    ),
    "detail_claim_end": (
        "The claim period of {amount} guarantee {label} ends on {date}. After that day it lapses "
        "and can be released."
    ),
}
BANK_GUARANTEE_EVENTS: Final[dict[str, str]] = {
    "bank_guarantee.created": "Bank guarantee recorded",
    "bank_guarantee.updated": "Bank guarantee changed",
    "bank_guarantee.activated": "Bank guarantee activated",
    "bank_guarantee.reduced": "Bank guarantee reduced",
    "bank_guarantee.claimed": "Claim recorded on a bank guarantee",
    "bank_guarantee.extended": "Bank guarantee extended",
    "bank_guarantee.released": "Bank guarantee released",
    "bank_guarantee.cancelled": "Bank guarantee cancelled",
    "bank_guarantee.expired": "Bank guarantee expired",
    "bank_guarantee.deadline": "A bank guarantee deadline is near",
}
SUBJECT_LABELS.update({"bank_guarantee": "Bank guarantee"})
# The activity feed reads `EVENT_LINES`, not a payload label.
EVENT_LINES.update(BANK_GUARANTEE_EVENTS)
TIMER_KIND_LABELS.update({"guarantee_deadline": "a bank guarantee reaching a deadline"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
