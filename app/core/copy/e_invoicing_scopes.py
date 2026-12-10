"""#57 e-invoicing scopes

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

E_INVOICING: Final[dict[str, str]] = {
    "scheme_unknown": "{code} isn't an e-invoicing scheme for this entity's country.",
    "changed": "E-invoicing scope of {scheme} changed for entity {code}",
    "since_required": "Say since when this entity is in scope; without a date no e-invoice is required.",
}
EVENT_LINES.update({"entity.e_invoicing_changed": "E-invoicing scope changed"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
