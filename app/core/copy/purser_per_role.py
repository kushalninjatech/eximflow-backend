"""#655 Purser per role

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import PURSER

PURSER["not_enabled_for_role"] = (
    "Purser isn't switched on for your role. An admin can switch it on in Settings > AI."
)
AI_SETTINGS_CUSTOM_ROLE_NOT_FOUND: Final = "One or more custom roles don't exist or are archived."
