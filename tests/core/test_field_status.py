"""Field status rules: what auto-accepts, what a confirm or a correction does."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.document_constants import FieldStatus as S
from app.core.field_status import (
    ai_may_overwrite,
    initial_status,
    status_after_confirm,
    status_after_correct,
)

D = Decimal


@pytest.mark.parametrize(
    ("confidence", "threshold", "boxed", "validators", "expected"),
    [
        (D("0.99"), D("0.95"), True, True, S.AUTO_ACCEPTED),
        (D("0.95"), D("0.95"), True, None, S.AUTO_ACCEPTED),  # at the threshold
        (D("0.94"), D("0.95"), True, True, S.NEEDS_REVIEW),
        (D("0.99"), None, True, True, S.NEEDS_REVIEW),  # no calibration, no auto-accept
        (None, D("0.95"), True, True, S.NEEDS_REVIEW),
        (D("0.99"), D("0.95"), False, True, S.NEEDS_REVIEW),  # no evidence box
        (D("0.99"), D("0.95"), True, False, S.NEEDS_REVIEW),  # a validator failed
    ],
)
def test_initial_status(
    confidence: Decimal | None,
    threshold: Decimal | None,
    boxed: bool,
    validators: bool | None,
    expected: S,
) -> None:
    assert (
        initial_status(
            confidence=confidence,
            threshold=threshold,
            has_boxed_evidence=boxed,
            validators_passed=validators,
        )
        is expected
    )


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        (S.NEEDS_REVIEW, S.CONFIRMED),
        (S.AUTO_ACCEPTED, S.CONFIRMED),
        (S.CONFIRMED, S.CONFIRMED),
        (S.CORRECTED, S.CORRECTED),
    ],
)
def test_confirm(current: S, expected: S) -> None:
    assert status_after_confirm(current) is expected


@pytest.mark.parametrize("current", list(S))
def test_correct_with_a_new_value_is_always_corrected(current: S) -> None:
    assert status_after_correct(current, value_changed=True) is S.CORRECTED


@pytest.mark.parametrize("current", list(S))
def test_correct_with_the_same_value_is_a_confirmation(current: S) -> None:
    assert status_after_correct(current, value_changed=False) is status_after_confirm(current)


@pytest.mark.parametrize(
    ("current", "allowed"),
    [
        (S.NEEDS_REVIEW, True),
        (S.AUTO_ACCEPTED, True),
        (S.CONFIRMED, False),
        (S.CORRECTED, False),
    ],
)
def test_ai_never_overwrites_a_persons_work(current: S, allowed: bool) -> None:
    assert ai_may_overwrite(current) is allowed
