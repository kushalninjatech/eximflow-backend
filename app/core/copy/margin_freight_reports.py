"""#313 margin and freight reports (ADR 0394)"""

from __future__ import annotations

from typing import Final

from app.core.copy.base import REPORT_DESCRIPTIONS, REPORT_TITLES

REPORT_TITLES.update({"margin": "Margin by shipment", "freight": "Freight cost"})
REPORT_DESCRIPTIONS.update(
    {
        "margin": (
            "Each shipment's revenue, costed and actual cost and margin, the variance between "
            "them and the cost group that drives it."
        ),
        "freight": (
            "Each shipment's lane, carrier and forwarder, TEU, freight and local charges, cost "
            "per TEU, transit days and whether it arrived on time."
        ),
    }
)
MARGIN_FREIGHT_REPORT: Final[dict[str, str]] = {
    "too_large": (
        "This report covers more than the {max} shipments it can work out at once. "
        "Narrow the ETD dates or pick a buyer, carrier or forwarder."
    ),
}
# Cost groups a shipment's variance is attributed to (the `variance_driver` column and group).
VARIANCE_DRIVER_LABELS: Final[dict[str, str]] = {
    "purchase": "Purchase cost",
    "freight": "Freight",
    "local": "Local charges",
    "fx": "Exchange rate",
    "other": "Other costs",
    "none": "No variance",
}
FREIGHT_MODE_LABELS: Final[dict[str, str]] = {
    "sea_fcl": "Sea, full container",
    "sea_lcl": "Sea, part container",
    "air": "Air",
}

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
