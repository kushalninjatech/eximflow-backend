"""#613 Purser entity scope

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import PURSER_NOT_AVAILABLE

PURSER_NOT_AVAILABLE.update(
    {
        "approvals_all_entities": (
            "Pending approvals are counted across every legal entity, so this figure isn't "
            "available to members limited to some entities."
        ),
    }
)
