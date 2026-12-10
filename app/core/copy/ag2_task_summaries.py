"""#588 AG2 task summaries

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.ai_runs_api import AI_RUN_TASK_SUMMARIES

AI_RUN_TASK_SUMMARIES["desk_plan_documentation"] = (
    "Chose what the documentation desk should do next"
)
AI_RUN_TASK_SUMMARIES["desk_plan_logistics"] = "Chose what the logistics desk should do next"
AI_RUN_TASK_SUMMARIES["desk_plan_collections"] = "Chose what the collections desk should do next"
AI_RUN_TASK_SUMMARIES["desk_plan_sales"] = "Chose what the sales desk should do next"
AI_RUN_TASK_SUMMARIES["form_draft_text"] = "Drafted a form from a message"
AI_RUN_TASK_SUMMARIES["form_draft_vision"] = "Drafted a form from a document"
AI_RUN_TASK_SUMMARIES["hs_suggest"] = "Suggested tariff codes"
AI_RUN_TASK_SUMMARIES["report_query_plan"] = "Matched a question to a report"
