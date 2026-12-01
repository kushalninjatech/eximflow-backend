"""Confidence combination, Platt/isotonic calibration, ECE and auto-accept thresholds."""

from __future__ import annotations

import random
import uuid

import pytest

from app.ai.confidence import (
    ConfidenceSignals,
    IsotonicCalibrator,
    PlattCalibrator,
    SignalWeights,
    ThresholdTable,
    combine,
    expected_calibration_error,
    logit,
    sigmoid,
    threshold_for_precision,
)

# ---------------------------------------------------------------- combine


def test_no_signals_gives_the_prior() -> None:
    assert combine(ConfidenceSignals()) == pytest.approx(0.5)


def test_model_confidence_alone_passes_through() -> None:
    assert combine(ConfidenceSignals(model_confidence=0.8)) == pytest.approx(0.8)


@pytest.mark.parametrize(
    "field",
    ["validator_passed", "second_opinion_agrees", "cross_document_agrees"],
)
def test_agreeing_signals_raise_and_disagreeing_lower(field: str) -> None:
    base = combine(ConfidenceSignals(model_confidence=0.7))
    up = combine(ConfidenceSignals(model_confidence=0.7, **{field: True}))
    assert up > base
    down = combine(ConfidenceSignals(model_confidence=0.7, **{field: False}))
    assert down < base


def test_failed_validator_caps_the_score_whatever_else_agrees() -> None:
    score = combine(
        ConfidenceSignals(
            model_confidence=0.999,
            validator_passed=False,
            second_opinion_agrees=True,
            cross_document_agrees=True,
            evidence_quality=1.0,
        )
    )
    assert score <= SignalWeights().validator_fail_cap


def test_evidence_quality_is_neutral_at_half() -> None:
    assert combine(ConfidenceSignals(model_confidence=0.6, evidence_quality=0.5)) == pytest.approx(
        0.6
    )
    assert combine(ConfidenceSignals(model_confidence=0.6, evidence_quality=1.0)) > 0.6
    assert combine(ConfidenceSignals(model_confidence=0.6, evidence_quality=0.0)) < 0.6


def test_combined_score_is_monotone_in_model_confidence() -> None:
    scores = [
        combine(ConfidenceSignals(model_confidence=p / 10, validator_passed=True))
        for p in range(11)
    ]
    assert scores == sorted(scores)
    assert all(0 < s < 1 for s in scores)


@pytest.mark.parametrize("bad", [-0.1, 1.1])
def test_out_of_range_signals_are_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="within"):
        combine(ConfidenceSignals(model_confidence=bad))
    with pytest.raises(ValueError, match="within"):
        combine(ConfidenceSignals(evidence_quality=bad))


def test_logit_and_sigmoid_are_inverse_and_stable() -> None:
    for p in (0.01, 0.3, 0.5, 0.97):
        assert sigmoid(logit(p)) == pytest.approx(p)
    assert sigmoid(-1000) == pytest.approx(0.0)
    assert sigmoid(1000) == pytest.approx(1.0)
    assert logit(0.0) < -10
    assert logit(1.0) > 10


# ---------------------------------------------------------------- calibration data


def overconfident_sample(n: int = 2000, seed: int = 7) -> tuple[list[float], list[bool]]:
    """Model says s, but the true probability of being right is s**3 (overconfident)."""
    rng = random.Random(seed)  # noqa: S311 - synthetic data, not security
    scores, labels = [], []
    for _ in range(n):
        s = rng.uniform(0.5, 1.0)
        scores.append(s)
        labels.append(rng.random() < s**3)
    return scores, labels


def test_platt_reduces_calibration_error() -> None:
    scores, labels = overconfident_sample()
    platt = PlattCalibrator.fit(scores, labels)
    before = expected_calibration_error(scores, labels)
    after = expected_calibration_error([platt.predict(s) for s in scores], labels)
    assert after < before / 2
    assert platt.predict(0.9) < 0.9  # learnt to discount overconfidence


def test_platt_is_monotone_and_handles_separable_data() -> None:
    platt = PlattCalibrator.fit([0.1, 0.2, 0.8, 0.9], [False, False, True, True])
    assert platt.predict(0.1) < platt.predict(0.5) < platt.predict(0.9)
    assert 0 < platt.predict(0.99) < 1


def test_platt_identity_by_default() -> None:
    assert PlattCalibrator().predict(0.73) == pytest.approx(0.73)


def test_isotonic_reduces_calibration_error_and_is_monotone() -> None:
    scores, labels = overconfident_sample()
    iso = IsotonicCalibrator.fit(scores, labels)
    calibrated = [iso.predict(s) for s in scores]
    assert (
        expected_calibration_error(calibrated, labels)
        < expected_calibration_error(scores, labels) / 2
    )
    grid = [iso.predict(x / 100) for x in range(101)]
    assert grid == sorted(grid)
    assert all(0 <= y <= 1 for y in grid)


def test_isotonic_pools_adjacent_violators() -> None:
    iso = IsotonicCalibrator.fit([0.1, 0.2, 0.3, 0.4], [True, False, True, True])
    assert iso.ys == pytest.approx((0.5, 1.0, 1.0))
    assert iso.predict(0.0) == pytest.approx(0.5)
    assert iso.predict(1.0) == pytest.approx(1.0)


def test_isotonic_handles_tied_scores() -> None:
    iso = IsotonicCalibrator.fit([0.5, 0.5, 0.5], [True, False, True])
    assert iso.predict(0.5) == pytest.approx(2 / 3)


@pytest.mark.parametrize(
    ("scores", "labels", "match"),
    [([], [], "at least one"), ([0.1], [True, False], "differ"), ([1.5], [True], "within")],
)
def test_calibrators_validate_their_data(
    scores: list[float], labels: list[bool], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        PlattCalibrator.fit(scores, labels)
    with pytest.raises(ValueError, match=match):
        IsotonicCalibrator.fit(scores, labels)


def test_ece_is_zero_for_perfect_calibration() -> None:
    probs = [0.0] * 10 + [1.0] * 10
    labels = [False] * 10 + [True] * 10
    assert expected_calibration_error(probs, labels) == pytest.approx(0.0)
    assert expected_calibration_error([1.0] * 4, [False] * 4) == pytest.approx(1.0)


# ---------------------------------------------------------------- thresholds


def test_threshold_reaches_target_precision_with_support() -> None:
    scores = [i / 1000 for i in range(1000)]
    labels = [s >= 0.3 for s in scores]  # everything at or above 0.3 is right
    choice = threshold_for_precision(scores, labels, target=0.995, min_support=50)
    assert choice is not None
    assert choice.threshold == pytest.approx(0.3, abs=0.01)
    assert choice.precision >= 0.995
    assert choice.coverage == pytest.approx(0.7, abs=0.01)


def test_no_threshold_when_precision_unreachable_or_support_too_small() -> None:
    assert threshold_for_precision([0.9, 0.8], [False, True], target=0.995, min_support=1) is None
    assert threshold_for_precision([0.9, 0.8], [True, True], target=0.995, min_support=5) is None


def test_ties_are_accepted_or_rejected_together() -> None:
    scores = [0.9, 0.9, 0.9, 0.5]
    labels = [True, True, False, True]
    assert threshold_for_precision(scores, labels, target=0.99, min_support=1) is None


def test_threshold_table_prefers_tenant_override() -> None:
    tenant = uuid.uuid4()
    table = ThresholdTable.from_mapping({"hs_code": 0.97})
    table.set("hs_code", 0.99, tenant_id=tenant)
    assert table.lookup("hs_code") == 0.97
    assert table.lookup("hs_code", tenant) == 0.99
    assert table.lookup("hs_code", uuid.uuid4()) == 0.97
    assert table.auto_accept("hs_code", 0.98)
    assert not table.auto_accept("hs_code", 0.98, tenant)


def test_no_threshold_means_never_auto_accept() -> None:
    assert not ThresholdTable().auto_accept("consignee", 1.0)


def test_threshold_must_be_a_probability() -> None:
    with pytest.raises(ValueError, match="within"):
        ThresholdTable().set("x", 1.5)
