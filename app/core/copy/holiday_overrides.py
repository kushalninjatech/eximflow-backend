"""#35 holiday overrides

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

HOLIDAY_OVERRIDES: Final[dict[str, str]] = {
    "not_found": "Holiday change not found.",
    "country_unknown": "{country} is not a country code we know.",
    "subdivision_unknown": "{country} has no region called {subdivision} in its calendar.",
    "exists": "{day} already has a holiday change for {country}. Remove it first.",
    "added": "Added a holiday on {day} for {country}",
    "removed": "Made {day} a working day for {country}",
    "archived": "Removed the holiday change on {day} for {country}",
}
