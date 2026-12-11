"""Problem codes of logged interactions (ENQ-05, INB-05, #972).

Raise sites: `app/services/interaction_service.py`.
"""

from __future__ import annotations

from typing import Final

from app.core.problem_codes import ProblemCode

NEXT_STEP_AT_REQUIRED: Final = ProblemCode(
    "next_step_at_required",
    422,
    "A follow-up task needs the date of the next step.",
)
INTERACTION_NOT_AUTHOR: Final = ProblemCode(
    "interaction_not_author",
    403,
    "Only the person who logged it can change it; an admin can also archive it.",
)
INTERACTION_EDIT_WINDOW_CLOSED: Final = ProblemCode(
    "interaction_edit_window_closed",
    409,
    "The log is older than its edit window and can no longer be corrected.",
)
INTERACTION_ARCHIVED: Final = ProblemCode(
    "interaction_archived",
    409,
    "The log is archived.",
)
