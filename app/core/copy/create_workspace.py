"""#28 create workspace (ADR 0457)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES

WORKSPACE_CREATION: Final[dict[str, str]] = {
    "country_invalid": "{code} is not an ISO 3166-1 alpha-2 country code.",
    "currency_invalid": "{code} is not an ISO 4217 currency code.",
    "trade_roles_duplicate": "Choose each trade role once.",
    "name_invalid": "Enter the company name without web addresses or HTML.",
    "idempotency_key_required": (
        "Send an Idempotency-Key header so the workspace is created only once."
    ),
    "idempotency_key_reused": (
        "This Idempotency-Key was already used for a different workspace. Use a new key."
    ),
    "workspace_creation_in_progress": (
        "This workspace is still being created. Try again in a minute."
    ),
    "region_unavailable": (
        "Workspaces can't be created in the {requested} data region here yet. "
        "Choose {available} or leave it empty."
    ),
    "workspace_limit": (
        "You've created {limit} workspaces in the last 24 hours. Try again tomorrow."
    ),
    "auth_provider_unavailable": (
        "The sign-in service isn't responding, so the workspace wasn't created. "
        "Try again in a moment."
    ),
    "auth_provider_refused": (
        "The sign-in service couldn't create this workspace. Check the name and try again."
    ),
    "api_key_refused": "Sign in as a person to create a workspace.",
}
EVENT_LINES.update({"workspace.created": "Workspace created"})
