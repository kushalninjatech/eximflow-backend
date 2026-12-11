"""#93 import declaration duty and tax (BM-114, CUS-07): customs copy for the duty computation."""

from __future__ import annotations

from app.core.copy.base import CUSTOMS

CUSTOMS.update(
    {
        "customs_value_rule_missing": "The pack states no import valuation yet.",
        "customs_value_addition_missing": (
            "Add the {what} to the declaration: its value basis is {declared} and the customs "
            "value is on {pack}."
        ),
        "customs_value_currency": (
            "The {what} is in {currency}; enter it in {declaration_currency} or {base_currency}."
        ),
        "exchange_rate_missing": (
            "Enter the declaration's currency and exchange rate to {base_currency} first."
        ),
        "duty_line_value_missing": "Line {line_no} has no value.",
        "levy_rate_missing": "Line {line_no}: enter the rate for {levy} ({name}).",
        "levy_rate_invalid": "Line {line_no}: the rate for {levy} must be a percentage.",
        "declaration_not_import": "Duties and taxes are computed on import declarations only.",
        "declaration_locked": "This declaration is cleared; its duties and taxes are locked.",
        "duty_line_not_found": "That line isn't on this declaration.",
        "duty_levy_unknown": "{levy} isn't a levy of the {country} import valuation.",
        "duty_amount_precision": "An amount in {currency} has at most {digits} decimals.",
        "duties_computed": "{label}: duties and taxes computed",
        "duty_overridden": "{label}: {levy} on line {line_no} set to {amount} {currency}",
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
