"""#116 export-control checks (ADR 0284)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

EXPORT_CONTROL_CHECKS: Final[dict[str, str]] = {
    "unresolved_order": (
        "Export controls aren't settled for every line of this order: classify each product, "
        "then decide whether each line needs a licence."
    ),
    "unresolved_declaration": (
        "Export controls aren't settled for every line of this shipment: settle them on the "
        "sales order before filing the export declaration. A line shipped without a sales-order "
        "line is first linked to the order line it delivers."
    ),
    "line_not_found": "That line isn't on this sales order.",
    "line_has_no_product": "Choose the line's product before deciding on its export controls.",
    "product_not_classified": (
        "Classify the product under {regime} before deciding on this line's export controls."
    ),
    "order_not_open": "A {status} sales order's export-control decisions can't change.",
    "reason_required": "Give the reason no licence is needed.",
    "override_reason_required": 'Give the reason for letting a "yes" answer go ahead.',
    "licence_missing": "Choose the licence that covers this line.",
    "licence_unexpected": "A licence is linked only when one is needed.",
    "licence_not_found": "Choose a licence the selling company holds.",
    "licence_regime_mismatch": "That licence was issued under {licence_regime}, not {regime}.",
    "catch_all_required": (
        "Answer the catch-all questions for a product that isn't on the list: military end use, "
        "a concern about weapons of mass destruction, a sanctioned end user."
    ),
    "override_unneeded": 'Nothing to override: no answer is "yes".',
    "override_forbidden": 'Only people who decide approvals can let a "yes" answer go ahead.',
    "decision_forbidden": "Only people who write trade data can record this decision.",
    "decided": "Export controls for line {line_no} of {ref} ({regime}): {outcome}",
    "outcome_no_licence": "no licence needed",
    "outcome_licence": "licence {number}",
    "outcome_licence_needed": "a licence is needed",
    "outcome_flagged": 'a catch-all answer is "yes"',
    "outcome_override": 'a "yes" catch-all answer let through: {reason}',
    "drawn": "Licence {number} drawn down for shipment {ref}",
    "drawdown_reversed": "Drawdowns of licence {number} for shipment {ref} reversed",
    "unmeasured_title": "Record what shipment {ref} used of licence {number}",
    "unmeasured_detail": (
        "Customs cleared line {line_no}, but what it used of licence {number} couldn't be "
        "measured: {why}. {drawn} Record the rest on the licence by hand so its balance stays "
        "right."
    ),
    "unmeasured_partly": "The part that could be measured was drawn.",
    "unmeasured_nothing": "Nothing was drawn.",
    "unmeasured_no_value": "the line has no value or price",
    "unmeasured_no_rate": "no {source} to {target} exchange rate in the last {days} days",
    "unmeasured_unit": "its unit {unit} can't be converted to the licence's unit {target}",
}
EVENT_LINES.update(
    {
        "sales_order.export_control_decided": "Export-control decision recorded",
        "export_licence.drawn": "Export licence drawn down",
        "export_licence.drawdown_reversed": "Export licence drawdown reversed",
        "export_licence.drawdown_unmeasured": "Export licence use couldn't be measured",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
