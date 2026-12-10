"""#617 API-key entity scope

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import PLATFORM_ACCESS

PLATFORM_ACCESS.update(
    {
        "entity_wider_than_you": (
            "You can't make or change a key for a member who works in legal entities you don't."
        ),
    }
)
