"""Status rules for extracted fields (BUILD_PROMPT §8.2 step 6, §9.3, §9.4). Pure.

- An AI-extracted field is `auto_accepted` only when it has a calibrated threshold, a confidence
  at or above it, no failed validator, and evidence boxed on the page. Anything less is
  `needs_review`. There is no default threshold: without calibration nothing auto-accepts.
- A person confirming a field makes it `confirmed`; a field a person already corrected stays
  `corrected` (its value came from a person either way).
- A person correcting a field makes it `corrected`. Entering the value it already has is a
  confirmation, not a correction.
- AI re-extraction never overwrites a field a person has confirmed or corrected.
"""

from __future__ import annotations

from decimal import Decimal

from app.core.document_constants import HUMAN_FIELD_STATUSES, FieldStatus


def initial_status(
    *,
    confidence: Decimal | None,
    threshold: Decimal | None,
    has_boxed_evidence: bool,
    validators_passed: bool | None = None,
) -> FieldStatus:
    if (
        threshold is None
        or confidence is None
        or not has_boxed_evidence
        or validators_passed is False
        or confidence < threshold
    ):
        return FieldStatus.NEEDS_REVIEW
    return FieldStatus.AUTO_ACCEPTED


def status_after_confirm(current: FieldStatus) -> FieldStatus:
    if current is FieldStatus.CORRECTED:
        return FieldStatus.CORRECTED
    return FieldStatus.CONFIRMED


def status_after_correct(current: FieldStatus, *, value_changed: bool) -> FieldStatus:
    if not value_changed:
        return status_after_confirm(current)
    return FieldStatus.CORRECTED


def ai_may_overwrite(current: FieldStatus) -> bool:
    return current not in HUMAN_FIELD_STATUSES
