"""#195 apply a playbook to a shipment (TSK-04)."""

from __future__ import annotations

from typing import Final

PLAYBOOK_APPLY: Final[dict[str, str]] = {
    "applied": "Applied playbook {name}: {created} tasks added, {skipped} skipped",
}


# Each copy module wraps its own groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
