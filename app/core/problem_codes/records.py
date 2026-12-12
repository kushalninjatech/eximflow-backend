"""Problem codes of record access shared by every sub-resource route (ADR 0075, #972).

Raise sites: `app/services/subject_access.py` (`ensure_not_archived`, `SubjectAccess._resolve`).
"""

from __future__ import annotations

from typing import Final

from app.core.problem_codes import ProblemCode

SUBJECT_ARCHIVED: Final = ProblemCode(
    "subject_archived",
    409,
    "The record is archived; restore it before changing it or what is on it.",
)
COSTS_HIDDEN: Final = ProblemCode(
    "costs_hidden",
    403,
    "The document shows supplier costs, which your role can't see.",
)
