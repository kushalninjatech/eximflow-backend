"""#315 scrips (ADR 0377)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS, TIMER_KIND_LABELS

SCRIPS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that scrip.",
    "movement_not_found": "We couldn't find that entry on this scrip.",
    "programme_unknown": "{programme} isn't an incentive programme of your country pack.",
    "programme_has_no_scrips": "{programme} doesn't pay its credit in scrips.",
    "currency_invalid": "Choose an ISO 4217 currency for the scrip.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "scrip_dates": "The expiry date must be after the day the scrip was issued.",
    "scrip_exists": "A {programme} scrip numbered {number} is already in your register.",
    "incentive_not_found": "We couldn't find one of the incentive claims.",
    "incentive_programme_mismatch": (
        "Link only {programme} claims to this scrip; {ref} is a claim under {other}."
    ),
    "incentive_not_credited": (
        "Only claims with the credit recorded can be linked to a scrip; {ref} isn't credited yet."
    ),
    "incentive_currency_mismatch": "{ref} was credited in {other}, not in {currency}.",
    "exceeds_scrip_balance": "That is more than the scrip's balance of {balance}.",
    "scrip_not_transferable": "{programme} scrips can't be transferred to another trader.",
    "scrip_closed": "This scrip is {status}, so nothing more can be used or transferred.",
    "scrip_movement_date": "The date must be on or after {issued} and before {expires}.",
    "customs_declaration_not_found": "We couldn't find that customs declaration.",
    "movement_reversed": "That entry was already reversed.",
    "reversal_reason": "Say why the entry is reversed.",
    "created": "Scrip {number} ({programme}) recorded: {amount}, expires {expires}",
    "updated": "Scrip {number} changed",
    "expiry_changed": "Scrip {number} now expires {expires}: {reason}",
    "utilised": "Scrip {number}: {amount} used against {reference}",
    "transferred": "Scrip {number}: {amount} transferred to {counterparty} for {price}",
    "reversed": "Scrip {number}: {kind} of {amount} reversed: {reason}",
    "expired": "Scrip {number} expired with {balance} unused",
    "expiring_task": "Use or transfer scrip {number} ({programme}) before {date}",
    "expiring_detail": (
        "{balance} is left on this scrip and it expires on {date} ({days} days). Use it "
        "against an import's duty or transfer it to another trader before then; unused credit "
        "lapses."
    ),
    "expiring_notification_what": "scrip {number}",
}
SCRIP_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Active",
    "partly_used": "Partly used",
    "used": "Used",
    "transferred": "Transferred",
    "expired": "Expired",
}
SCRIP_MOVEMENT_LABELS: Final[dict[str, str]] = {
    "utilise": "Used against an import",
    "transfer": "Transferred",
}
SCRIP_EVENTS: Final[dict[str, str]] = {
    "scrip.created": "Scrip recorded",
    "scrip.updated": "Scrip changed",
    "scrip.utilised": "Scrip used against an import",
    "scrip.transferred": "Scrip transferred",
    "scrip.movement_reversed": "Scrip entry reversed",
    "scrip.expiring": "A scrip is about to expire",
    "scrip.expired": "Scrip expired with a balance",
}
SUBJECT_LABELS.update({"scrip": "Scrip"})
TIMER_KIND_LABELS.update({"scrip.expiry": "a duty-credit scrip reaching its expiry date"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
