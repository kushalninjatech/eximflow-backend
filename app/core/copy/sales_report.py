"""#299 sales report (ADR 0394)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import REPORT_DESCRIPTIONS, REPORT_TITLES

REPORT_TITLES.update({"sales": "Sales analysis"})
REPORT_DESCRIPTIONS.update(
    {
        "sales": (
            "Confirmed sales by product, category, buyer country, buyer, salesperson, month or "
            "quarter, with the change against the previous period or the same dates last year."
        )
    }
)
SALES_REPORT: Final[dict[str, str]] = {
    # Rows whose dimension is empty.
    "unassigned": "Unassigned",
    "no_country": "No country",
    "no_category": "No category",
}
SALES_REPORT_COMPARE: Final[dict[str, str]] = {
    "previous_period": "Previous period",
    "previous_year": "Same dates last year",
    "none": "No comparison",
}
PRODUCT_CATEGORY_LABELS: Final[dict[str, str]] = {
    "chemicals": "Chemicals",
    "pharma": "Pharmaceuticals",
    "textiles": "Textiles",
    "agri": "Agricultural products",
    "food": "Food",
    "engineering": "Engineering goods",
    "ceramics": "Ceramics",
    "electronics": "Electronics",
    "other": "Other",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
