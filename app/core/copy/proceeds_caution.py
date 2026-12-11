"""#885 caution alert: the alerts-feed label and text of `proceeds_caution_risk` (unrealised export
proceeds near or past the regulator's limit). Pack-neutral: `{rule}` is the pack's own label."""

from __future__ import annotations

from typing import Final

from app.core.copy.alerts_feed import ALERT_FEED, ALERT_KIND_LABELS

ALERT_KIND_LABELS["proceeds_caution_risk"] = "Unrealised proceeds near the regulator's limit"
ALERT_FEED["proceeds_caution_risk"] = {
    "title": "Proceeds of shipping bill {ref}: {rule} from {date}",
    "message": "{customer} · {amount} not yet realised",
}

# Fillers for the text above.
PROCEEDS_CAUTION_TEXT: Final[dict[str, str]] = {
    "no_customer": "Customer",
    "hidden_amount": "an amount in {currency}",
    "and": " and ",
}


# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
