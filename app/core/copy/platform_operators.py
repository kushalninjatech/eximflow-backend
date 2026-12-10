"""#168 platform operators (ADR 0269): the `/ops/v1` refusals

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

OPS: Final[dict[str, str]] = {
    "operator_only": "This area is for EximFlow staff only.",
    "step_up_required": "Confirm it's you with your second factor to continue.",
    # Operator management (the command line in #168).
    "no_such_user": "No such user: they must sign in once (Clerk creates the user)",
    "already_operator": "This person is already a platform operator.",
    "not_an_operator": "This person isn't a platform operator.",
    "staff_org_not_a_workspace": "EximFlow staff sign-ins can't open a workspace.",
}
