"""Value sets for document reading and the document check workflow (ADRs 0046-0048).

Each mirrors a `CHECK` constraint in migration 0022 (ADR 0006: no Postgres enums).
"""

from __future__ import annotations

from enum import StrEnum


class ExtractionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    # Fields were written (each with its own status: auto-accepted or needs review).
    SUCCEEDED = "succeeded"
    # Nothing could be read reliably (type unknown, every model failed): a person looks.
    NEEDS_REVIEW = "needs_review"
    # Nothing was decided (providers down, budget, rate limit): the worker retries later.
    DEFERRED = "deferred"
    FAILED = "failed"
    # Not for reading (a document we generated, or no pages to read).
    SKIPPED = "skipped"


ACTIVE_EXTRACTION_STATUSES = frozenset({ExtractionStatus.QUEUED, ExtractionStatus.RUNNING})


class ExtractionTrigger(StrEnum):
    RENDERED = "rendered"  # automatically, after the pages were rendered
    MANUAL = "manual"  # POST /documents/{id}/extract
    # Document reading in shadow mode (ADR 0212): read on upload, written only to `shadow_runs`;
    # never shown as the document's reading.
    SHADOW = "shadow"


class TypeMethod(StrEnum):
    DECLARED = "declared"  # the uploader chose the type
    FEATURES = "features"  # deterministic title/keyword features
    MODEL = "model"  # the document_type reader


class TextMode(StrEnum):
    TEXT = "text"  # PDF text layer on every page
    OCR = "ocr"  # OCR on every page
    MIXED = "mixed"  # some pages each way
    VISION = "vision"  # no words at all: a vision model read the page images
    NONE = "none"


class SecondOpinion(StrEnum):
    AGREE = "agree"
    DISAGREE = "disagree"
    UNAVAILABLE = "unavailable"


class ReviewReason(StrEnum):
    """Why a field was left for a person (shown with its signals)."""

    NOT_CALIBRATED = "not_calibrated"
    BELOW_THRESHOLD = "below_threshold"
    VALIDATOR_FAILED = "validator_failed"
    NO_EVIDENCE_BOX = "no_evidence_box"
    EVIDENCE_NOT_ALIGNED = "evidence_not_aligned"
    SECOND_OPINION_DISAGREES = "second_opinion_disagrees"
    SECOND_OPINION_UNAVAILABLE = "second_opinion_unavailable"
    INSTRUCTIONS_IN_DOCUMENT = "instructions_in_document"
    TYPE_CONFLICT = "type_conflict"


class ThresholdMethod(StrEnum):
    MANUAL = "manual"  # an admin typed it
    CALIBRATED = "calibrated"  # fitted on labelled examples for >= 99.5% precision


# A field-type threshold below this would auto-accept guesses; refuse it.
MIN_AUTO_ACCEPT_THRESHOLD = 0.5
