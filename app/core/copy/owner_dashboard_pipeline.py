"""#652 owner dashboard pipeline

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

PIPELINE_STAGE_LABELS: Final[dict[str, str]] = {
    "quoted": "Quoted",
    "ordered": "Ordered",
    "in_production": "In production",
    "ready_to_ship": "Ready to ship",
    "on_the_water": "On the water",
}
