"""Statuses of the AI helper logs (ADR 0456): "Draft with AI" offers and questions answered as
reports. Pure: models and services import these; the database mirrors them in CHECK constraints
(migration 0588)."""

from __future__ import annotations

from enum import StrEnum


class AIDraftStatus(StrEnum):
    """What became of one "Draft with AI" offer (`ai_drafts.status`)."""

    # The draft was shown in the editor; the person hasn't saved or discarded the form yet.
    OFFERED = "offered"
    # The person saved the form (`fields_kept` / `fields_changed` say how much of the draft stayed).
    SAVED = "saved"
    # The person closed the form or cleared the draft without saving it.
    DISCARDED = "discarded"


class ReportQuestionStatus(StrEnum):
    """How one question asked of the reports ended (`report_question_runs.status`)."""

    # A report and its filters answer the question.
    ANSWERED = "answered"
    # No report answers it (`report_key` is null).
    UNSUPPORTED = "unsupported"
    # The AI call failed; the person opens a report by hand.
    FAILED = "failed"
