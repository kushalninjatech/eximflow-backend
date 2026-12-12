"""Shadow mode vocabulary (ADR 0210 §6, ADR 0212). Pure.

A *shadow run* is what one AI job would have done on a real event while its feature is in `shadow`
mode: the proposed output, written to `shadow_runs` instead of records, approvals or the outbox. A
comparator later matches it with what a person did and writes a *shadow match* (one verdict per
run); nightly rollups turn matches into `ai_job_metrics_daily`.

`shadow_scope(job)` marks the code that runs a job in shadow. The model router lets a task whose
feature is in shadow call a model only inside a scope for that feature, so a code path that is not
shadow-aware still fails closed (`AIFeatureDisabledError`) instead of producing visible output.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Final

from app.core.ai_features import AIFeature

# Event-driven shadow jobs (app.workers.shadow): what a person would have asked for, in shadow.
SHADOW_PAYMENT_ADVICE_TASK: Final = "eximflow.shadow.payment_advice"
SHADOW_FREIGHT_QUOTE_TASK: Final = "eximflow.shadow.freight_quote"


class ShadowJob(StrEnum):
    """The jobs that run in shadow (AG1). Each has a comparator in
    `app/services/shadow/comparators/`."""

    # Document reading: fields read from an uploaded document.
    DOCUMENT_READING = "document_reading"
    # Smart inbox: which shipment or order a conversation belongs to (auto-link).
    INTAKE_LINKING = "intake_linking"
    # Smart inbox: why the message was sent (intent), judged by the person's next action.
    INTAKE_INTENT = "intake_intent"
    # Follow-ups: a templated reminder to a party about a missing item.
    FOLLOW_UPS = "follow_ups"
    # Collections: a payment suggested from a bank advice email, and the invoices it pays.
    PAYMENT_MATCHING = "payment_matching"
    # Freight quotes: charges read from a forwarder's reply.
    FREIGHT_QUOTE_READING = "freight_quote_reading"
    # Live tracking: an update to the buyer after departure, arrival or an ETA slip.
    BUYER_UPDATES = "buyer_updates"
    # --- #127 voice notes: what a voice note would have proposed (tasks, notes, replies...).
    VOICE_NOTE_READING = "voice_note_reading"


JOB_FEATURE: Final[dict[ShadowJob, AIFeature]] = {
    ShadowJob.DOCUMENT_READING: AIFeature.DOCUMENT_READING,
    ShadowJob.INTAKE_LINKING: AIFeature.SMART_INBOX,
    ShadowJob.INTAKE_INTENT: AIFeature.SMART_INBOX,
    ShadowJob.FOLLOW_UPS: AIFeature.FOLLOW_UPS,
    ShadowJob.PAYMENT_MATCHING: AIFeature.COLLECTIONS,
    ShadowJob.FREIGHT_QUOTE_READING: AIFeature.FREIGHT_QUOTES,
    ShadowJob.BUYER_UPDATES: AIFeature.LIVE_TRACKING,
    ShadowJob.VOICE_NOTE_READING: AIFeature.VOICE_NOTES,  # --- #127
}

# How long a comparator waits for the person's action before it closes a run (from the run).
OBSERVE_WINDOW: Final[dict[ShadowJob, timedelta]] = {
    ShadowJob.DOCUMENT_READING: timedelta(days=30),
    ShadowJob.INTAKE_LINKING: timedelta(days=7),
    ShadowJob.INTAKE_INTENT: timedelta(days=7),
    ShadowJob.FOLLOW_UPS: timedelta(days=5),
    ShadowJob.PAYMENT_MATCHING: timedelta(days=14),
    ShadowJob.FREIGHT_QUOTE_READING: timedelta(days=14),
    ShadowJob.BUYER_UPDATES: timedelta(days=3),
    ShadowJob.VOICE_NOTE_READING: timedelta(days=7),  # --- #127
}


class Verdict(StrEnum):
    """How a shadow run compared with what the person did (ADR 0210 §6)."""

    MATCH = "match"
    PARTIAL = "partial"
    MISS = "miss"
    # The AI would have acted; the person judged no action was needed.
    FALSE_POSITIVE = "false_positive"
    # Nothing to compare against (the person never reviewed or acted).
    NO_HUMAN_ACTION = "no_human_action"


# Verdicts that count in an agreement rate (`no_human_action` is excluded from `n`).
GRADED_VERDICTS: Final = frozenset(
    {Verdict.MATCH, Verdict.PARTIAL, Verdict.MISS, Verdict.FALSE_POSITIVE}
)


class ShadowRunStatus(StrEnum):
    PENDING = "pending"  # waiting for the person's action or the end of the window
    COMPARED = "compared"  # a shadow match exists


class MetricKey(StrEnum):
    """`ai_job_metrics_daily.metric`. Counts have `value = n`; rates have `value = successes/n`."""

    RUNS = "runs"
    COMPARED = "compared"
    MATCH = "match"
    PARTIAL = "partial"
    MISS = "miss"
    FALSE_POSITIVE = "false_positive"
    NO_HUMAN_ACTION = "no_human_action"
    CRITICAL_ERRORS = "critical_errors"
    # match / graded (graded = match + partial + miss + false_positive)
    MATCH_RATE = "match_rate"
    # fields equal to the person's / fields the person entered (document reading)
    FIELD_ACCURACY = "field_accuracy"
    # graded runs with a critical error / graded
    CRITICAL_ERROR_RATE = "critical_error_rate"


RATE_METRICS: Final = frozenset(
    {MetricKey.MATCH_RATE, MetricKey.FIELD_ACCURACY, MetricKey.CRITICAL_ERROR_RATE}
)


@dataclass(frozen=True, slots=True)
class ShadowScope:
    job: ShadowJob

    @property
    def feature(self) -> AIFeature:
        return JOB_FEATURE[self.job]


_SCOPE: ContextVar[ShadowScope | None] = ContextVar("eximflow_shadow_scope", default=None)


@contextmanager
def shadow_scope(job: ShadowJob) -> Iterator[ShadowScope]:
    """Run `job` in shadow: model calls of its feature are allowed while its mode is `shadow`."""
    scope = ShadowScope(job)
    token = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(token)


def current_shadow() -> ShadowScope | None:
    """The shadow job running in this context, if any (metering skips shadow work: ADR 0210 §9)."""
    return _SCOPE.get()


def in_shadow(feature: AIFeature) -> bool:
    scope = _SCOPE.get()
    return scope is not None and scope.feature is feature
