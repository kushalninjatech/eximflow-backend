"""#239 insurance policies (ADR 0354)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS

INSURANCE_POLICIES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that insurance policy.",
    "policy_no_taken": "Another live insurance policy already has the number {policy_no}.",
    "policy_no_taken_race": "Another live insurance policy just took that policy number.",
    "policy_terms_mismatch": (
        "Marine policies take marine terms and no credit terms; credit policies take credit "
        "terms and no marine terms."
    ),
    "policy_currency_mismatch": (
        "Every amount on the policy must be in the policy currency, {currency}."
    ),
    "policy_currency_invalid": "Choose a valid ISO 4217 currency for the policy.",
    "policy_dates": "The policy can't end before it starts.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "insurer_required": "Name the insurer, or choose it from your parties.",
    "insurer_party_invalid": "The insurer must be one of your parties with the insurer role.",
    "buyer_not_found": "We couldn't find one of the buyers among your parties.",
    "created": "Added insurance policy {policy_no} with {insurer}",
    "updated": "Updated insurance policy {policy_no}",
    "archived": "Archived insurance policy {policy_no}",
    "restored": "Restored insurance policy {policy_no}",
}
INSURANCE_POLICY_EVENTS: Final[dict[str, str]] = {
    "insurance_policy.created": "Insurance policy added",
    "insurance_policy.updated": "Insurance policy changed",
    "insurance_policy.archived": "Insurance policy archived",
    "insurance_policy.restored": "Insurance policy restored",
}
SUBJECT_LABELS.update({"insurance_policy": "Insurance policy"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
