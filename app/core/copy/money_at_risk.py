"""#661 money at risk (ADR 0701): kind and action labels, the deterministic sentence per kind, and
the alerts-feed text of its two new kinds (incentives not claimed, scrips expiring)."""

from __future__ import annotations

from typing import Final

from app.core.copy.alerts_feed import ALERT_FEED

ALERT_FEED.update(
    {
        "incentive_unclaimed": {
            "title": "{programme} for {shipment}: {amount} not claimed",
            "message": "{state}",
        },
        "scrip_expiring": {
            "title": "Scrip {number} expires on {date}",
            "message": "{amount} still unused · {when}",
        },
    }
)

MONEY_AT_RISK_INCENTIVE_STATES: Final[dict[str, str]] = {
    "eligible": "Ready to claim · {due}",
    "blocked": "Blocked: clear what stops the claim · {due}",
    "due": "claim by {date} ({when})",
    "no_deadline": "no claim deadline set",
}

MONEY_AT_RISK_KIND_LABELS: Final[dict[str, str]] = {
    "incentive_unclaimed": "Incentives not claimed",
    "incentive_not_credited": "Incentives not credited",
    "scrip_expiring": "Scrips expiring",
    "proceeds_deadline": "Proceeds deadline",
    "ebrc_missing": "Realisation certificate missing",
    "forward_cover_unused": "Forward cover unused",
    "lc_presentation_closing": "LC presentation closing",
}

MONEY_AT_RISK_ACTION_LABELS: Final[dict[str, str]] = {
    "file_claim": "File the claim",
    "clear_blocker": "Clear what blocks the claim",
    "follow_up_claim": "Follow up the claim",
    "use_or_transfer_scrip": "Use or sell the scrip",
    "request_extension": "Ask the bank for an extension",
    "chase_buyer": "Chase the buyer",
    "chase_bank_certificate": "Ask the bank for the certificate",
    "use_or_roll_over_cover": "Use or roll over the cover",
    "present_documents": "Present the documents",
}

# One plain sentence per kind. Params: {amount} ("USD 40,000.00"), {ref}, {date} (the due date,
# or "no date set"), {when} ("5 days left", "2 days late"), {customer} (proceeds only).
# `proceeds_deadline_passed` is the proceeds sentence once the deadline has passed.
MONEY_AT_RISK_EXPLANATIONS: Final[dict[str, str]] = {
    "incentive_unclaimed": (
        "{amount} of incentive for {ref} has not been claimed yet (claim deadline: {date}); "
        "file the claim before the window closes."
    ),
    "incentive_unclaimed_blocked": (
        "{amount} of incentive for {ref} cannot be claimed yet (claim deadline: {date}); clear "
        "what blocks the claim, then file it."
    ),
    "incentive_not_credited": (
        "{amount} claimed for {ref} has not been credited yet (claim deadline: {date}); "
        "follow it up with the authority."
    ),
    "scrip_expiring": (
        "Scrip {ref} still holds {amount} and expires on {date} ({when}); use it against duty "
        "or sell it before then."
    ),
    "proceeds_deadline": (
        "{amount} from {customer} is due to be realised by {date} ({when}); chase the buyer "
        "before the deadline."
    ),
    "proceeds_deadline_passed": (
        "{amount} from {customer} was due to be realised by {date}; ask your bank to extend the "
        "period before it is reported."
    ),
    "ebrc_missing": (
        "{amount} was realised against {ref}, but no realisation certificate is on file yet; "
        "ask the bank for it."
    ),
    "forward_cover_unused": (
        "Forward {ref} still has {amount} unused and matures on {date} ({when}); use it or roll "
        "it over."
    ),
    "lc_presentation_closing": (
        "Documents under LC {ref} for {amount} must be presented by {date} ({when}), or the "
        "LC no longer protects the payment."
    ),
}

MONEY_AT_RISK_TEXT: Final[dict[str, str]] = {
    "no_date": "no date set",
    "no_customer": "the buyer",
    "no_ref": "this record",
    "refreshed": "Money at risk refreshed: {items} open, {recovered} recovered, {lost} lost",
}


# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
