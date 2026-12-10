"""#274 load plan (ADR 0356)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

LOAD_PLAN: Final[dict[str, str]] = {
    "no_packing_list": "Save the packing list before drafting the container load plan.",
    "over_payload": "Cargo weighs {gross} kg, over the {limit} kg payload.",
    "near_payload": "Cargo weighs {gross} kg, within 5% of the {limit} kg payload.",
    "over_volume": "Cargo takes {volume} m³, over the {limit} m³ the container holds.",
    "unassigned_one": "1 package not in a container",
    "unassigned_many": "{count} packages not in a container",
    "missing_dimensions": "{count} packages have no dimensions or volume, so the volume is not"
    " computed.",
    "missing_weight": "{count} packages have no gross weight, so the weight is understated.",
    "dg_mixed_classes": "Dangerous goods of classes {classes} share this container: check"
    " segregation.",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
