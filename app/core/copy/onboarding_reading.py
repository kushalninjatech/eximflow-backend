"""#687 onboarding reading

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.ai_runs_api import AI_RUN_TASK_SUMMARIES

AI_RUN_TASK_SUMMARIES["onboarding_read"] = "Read an old document into proposed records"
AI_RUN_TASK_SUMMARIES["onboarding_read_vision"] = (
    "Read a scanned old document into proposed records"
)
