"""#998 money at risk: the `proceeds_caution_risk` kind (the #885 alert), its action and its
sentences. Extends the #661 groups. Pack-neutral: `{rule}` is the pack's own label."""

from __future__ import annotations

from typing import Final

from app.core.copy.money_at_risk import (
    MONEY_AT_RISK_ACTION_LABELS,
    MONEY_AT_RISK_EXPLANATIONS,
    MONEY_AT_RISK_KIND_LABELS,
)
from app.core.copy.money_at_risk_ai import MONEY_AT_RISK_DRAFTS

MONEY_AT_RISK_KIND_LABELS.update({"proceeds_caution_risk": "Proceeds near the regulator's limit"})
MONEY_AT_RISK_ACTION_LABELS.update({"chase_buyer_before_limit": "Chase the buyer before the limit"})
# Params: {amount}, {customer}, {date} (the limit date), {when}, {rule} (the pack's label).
# `_passed`: the limit has passed, or the bill is already on the caution list.
MONEY_AT_RISK_EXPLANATIONS.update(
    {
        "proceeds_caution_risk": (
            "{amount} from {customer} is still not realised; from {date} ({when}) the "
            "regulator's limit applies: {rule}. Chase the buyer before then."
        ),
        "proceeds_caution_risk_passed": (
            "{amount} from {customer} is still not realised and the regulator's limit applies "
            "since {date}: {rule}. Chase the buyer and talk to your bank."
        ),
    }
)

# The manual twin of the AI draft (#671) for this action: a message to the buyer.
MONEY_AT_RISK_DRAFTS.update(
    {
        "chase_buyer_before_limit": {
            "subject": "Overdue payment for {ref}",
            "body": (
                "Dear {party},\n\n{amount} for {ref} is still unpaid and well past its due date. "
                "We must receive it before {date}. Please let us know today when the payment "
                "will be made.\n\nKind regards,\n{company}"
            ),
        }
    }
)

MONEY_AT_RISK_CAUTION_TEXT: Final[dict[str, str]] = {
    "no_rule": "the regulator's limit",
}


# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
