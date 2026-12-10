"""#739 origin price basis and trading parties (ADR 0287 amendment)."""

from __future__ import annotations

from app.core.copy.fta_origin_worksheets import ORIGIN, ORIGIN_RESULT

ORIGIN.update(
    {
        "origin_price_basis_not_accepted": (
            "{agreement} measures value on the {accepted} price. Enter the price on that basis."
        ),
        "origin_country_not_party": "{country} isn't a party to {agreement}.",
        "origin_trading_parties_required": (
            "{agreement} entered into force on different dates for different countries. Choose"
            " the exporting and importing countries."
        ),
        "origin_party_not_in_force": (
            "{agreement} isn't in force for {country}. A preference can't be claimed under it"
            " for this trade."
        ),
    }
)
ORIGIN_RESULT.update(
    {
        "fob_uplift": "The price is FOB, so the threshold is {uplift} points higher: {threshold} %.",
    }
)

# The groups above are already wrapped by their own module; this wraps any group defined here.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
