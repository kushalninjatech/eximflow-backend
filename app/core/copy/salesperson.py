"""#299 salesperson

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

SALESPERSON: Final[dict[str, str]] = {
    "not_member": "The salesperson must be an active member of this workspace.",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
