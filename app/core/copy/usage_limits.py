"""#717 usage limits

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import AI_USAGE

AI_USAGE["allowance_locked"] = "EximFlow set this limit. Contact us to change it."
USAGE_LIMITS: Final[dict[str, str]] = {
    "workspace_not_found": "We could not find that workspace.",
    "seat_limit_reached": (
        "This workspace has reached its limit of {limit} members. Contact us to add more."
    ),
    "audit_set": "EximFlow set the {key} limit",
    "audit_cleared": "EximFlow removed the {key} limit override",
}
