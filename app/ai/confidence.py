"""Confidence: combine signals, calibrate on labelled data, decide auto-accept (BUILD_PROMPT §9.3).

Pure Python, no numpy. The flow per field type:

1. `combine(signals)` turns raw signals into one score in (0, 1): the model's own confidence in
   log-odds space, nudged up or down by validator results, second-opinion agreement,
   cross-document/master-data agreement and evidence quality. A failed validator caps the score.
2. A calibrator (`PlattCalibrator` or `IsotonicCalibrator`) fitted on golden/user-confirmed data
   maps that score to an empirical probability of being right.
3. `threshold_for_precision` finds the lowest calibrated score whose accepted set reaches the
   target precision (99.5%) with enough support; `ThresholdTable` stores thresholds per field
   type and tenant, and `auto_accept` applies them. No threshold → never auto-accept.
"""

from __future__ import annotations

import math
import uuid
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

EPS = 1e-6
TARGET_PRECISION = 0.995


def _clamp(p: float) -> float:
    return min(max(p, EPS), 1 - EPS)


def logit(p: float) -> float:
    p = _clamp(p)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1 / (1 + math.exp(-x))
    z = math.exp(x)
    return z / (1 + z)


@dataclass(frozen=True, slots=True)
class ConfidenceSignals:
    """Unknown signals are None and contribute nothing."""

    model_confidence: float | None = None  # model-reported, Jev, logprob or self-consistency
    validator_passed: bool | None = None
    second_opinion_agrees: bool | None = None
    cross_document_agrees: bool | None = None  # other documents / master data
    evidence_quality: float | None = None  # 0..1: embedded text 1.0, clean OCR ~0.8, poor OCR low


@dataclass(frozen=True, slots=True)
class SignalWeights:
    """Log-odds contributions. Defaults are priors; fit per field type with the calibrators."""

    prior: float = 0.5  # used when the model gives no confidence
    validator_pass: float = 0.5
    validator_fail_cap: float = 0.2  # a failed deterministic check caps the combined score
    second_opinion_agree: float = 1.0
    second_opinion_disagree: float = -2.0
    cross_document_agree: float = 1.0
    cross_document_disagree: float = -2.0
    evidence_scale: float = 1.5  # evidence_quality 0.5 is neutral; 1.0 adds +0.75, 0.0 -0.75


DEFAULT_WEIGHTS = SignalWeights()


def combine(signals: ConfidenceSignals, weights: SignalWeights = DEFAULT_WEIGHTS) -> float:
    for name in ("model_confidence", "evidence_quality"):
        value = getattr(signals, name)
        if value is not None and not 0 <= value <= 1:
            raise ValueError(f"{name} must be within [0, 1]")
    base = signals.model_confidence if signals.model_confidence is not None else weights.prior
    x = logit(base)
    if signals.validator_passed is True:
        x += weights.validator_pass
    if signals.second_opinion_agrees is not None:
        x += (
            weights.second_opinion_agree
            if signals.second_opinion_agrees
            else weights.second_opinion_disagree
        )
    if signals.cross_document_agrees is not None:
        x += (
            weights.cross_document_agree
            if signals.cross_document_agrees
            else weights.cross_document_disagree
        )
    if signals.evidence_quality is not None:
        x += (signals.evidence_quality - 0.5) * weights.evidence_scale
    score = sigmoid(x)
    if signals.validator_passed is False:
        score = min(score, weights.validator_fail_cap)
    return score


class Calibrator(Protocol):
    def predict(self, score: float) -> float: ...


def _check_data(scores: Sequence[float], labels: Sequence[bool]) -> None:
    if len(scores) != len(labels):
        raise ValueError("scores and labels differ in length")
    if not scores:
        raise ValueError("calibration needs at least one example")
    if any(not 0 <= s <= 1 for s in scores):
        raise ValueError("scores must be within [0, 1]")


@dataclass(frozen=True, slots=True)
class PlattCalibrator:
    """p = sigmoid(a * logit(score) + b), fitted by Newton's method on the log-loss with Platt's
    smoothed targets (robust to separable data and small samples)."""

    a: float = 1.0
    b: float = 0.0

    @classmethod
    def fit(
        cls, scores: Sequence[float], labels: Sequence[bool], *, iterations: int = 100
    ) -> PlattCalibrator:
        _check_data(scores, labels)
        n_pos = sum(1 for y in labels if y)
        n_neg = len(labels) - n_pos
        hi, lo = (n_pos + 1) / (n_pos + 2), 1 / (n_neg + 2)
        xs = [logit(s) for s in scores]
        ts = [hi if y else lo for y in labels]
        a, b = 1.0, 0.0
        for _ in range(iterations):
            g_a = g_b = h_aa = h_ab = h_bb = 0.0
            for x, t in zip(xs, ts, strict=True):
                p = sigmoid(a * x + b)
                d = p - t
                w = max(p * (1 - p), 1e-12)
                g_a += d * x
                g_b += d
                h_aa += w * x * x
                h_ab += w * x
                h_bb += w
            h_aa += 1e-9
            h_bb += 1e-9
            det = h_aa * h_bb - h_ab * h_ab
            if abs(det) < 1e-18:
                break
            step_a = (h_bb * g_a - h_ab * g_b) / det
            step_b = (h_aa * g_b - h_ab * g_a) / det
            a, b = a - step_a, b - step_b
            if abs(step_a) < 1e-10 and abs(step_b) < 1e-10:
                break
        return cls(a, b)

    def predict(self, score: float) -> float:
        return sigmoid(self.a * logit(score) + self.b)


@dataclass(frozen=True, slots=True)
class IsotonicCalibrator:
    """Monotone step function fitted by pool-adjacent-violators; linear between block centres."""

    xs: tuple[float, ...]
    ys: tuple[float, ...]

    @classmethod
    def fit(cls, scores: Sequence[float], labels: Sequence[bool]) -> IsotonicCalibrator:
        _check_data(scores, labels)
        # Equal scores start as one block (they must get one value); blocks hold
        # (sum of labels, count, sum of scores).
        tied: dict[float, list[float]] = {}
        for s, y in zip(scores, labels, strict=True):
            block = tied.setdefault(s, [0.0, 0.0, 0.0])
            block[0] += 1.0 if y else 0.0
            block[1] += 1.0
            block[2] += s
        blocks: list[list[float]] = []
        for s in sorted(tied):
            blocks.append(tied[s])
            while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
                y2, n2, s2 = blocks.pop()
                blocks[-1][0] += y2
                blocks[-1][1] += n2
                blocks[-1][2] += s2
        xs = tuple(b[2] / b[1] for b in blocks)
        ys = tuple(b[0] / b[1] for b in blocks)
        return cls(xs, ys)

    def predict(self, score: float) -> float:
        if score <= self.xs[0]:
            return self.ys[0]
        if score >= self.xs[-1]:
            return self.ys[-1]
        i = bisect_right(self.xs, score)
        x0, x1, y0, y1 = self.xs[i - 1], self.xs[i], self.ys[i - 1], self.ys[i]
        if x1 == x0:
            return y1
        return y0 + (y1 - y0) * (score - x0) / (x1 - x0)


def expected_calibration_error(
    probs: Sequence[float], labels: Sequence[bool], *, bins: int = 10
) -> float:
    _check_data(probs, labels)
    total = len(probs)
    ece = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, p in enumerate(probs) if lo <= p < hi or (b == bins - 1 and p == 1.0)]
        if not idx:
            continue
        conf = sum(probs[i] for i in idx) / len(idx)
        acc = sum(1 for i in idx if labels[i]) / len(idx)
        ece += len(idx) / total * abs(conf - acc)
    return ece


@dataclass(frozen=True, slots=True)
class ThresholdChoice:
    threshold: float
    precision: float
    coverage: float  # share of all examples auto-accepted at this threshold
    support: int  # number of examples accepted


def threshold_for_precision(
    scores: Sequence[float],
    labels: Sequence[bool],
    *,
    target: float = TARGET_PRECISION,
    min_support: int = 50,
) -> ThresholdChoice | None:
    """Lowest threshold t such that examples with score >= t are correct at >= `target` and
    there are at least `min_support` of them. None when no threshold qualifies."""
    _check_data(scores, labels)
    pairs = sorted(zip(scores, labels, strict=True), key=lambda p: -p[0])
    best: ThresholdChoice | None = None
    correct = 0
    for i, (score, label) in enumerate(pairs, start=1):
        correct += 1 if label else 0
        # Only cut between distinct scores: ties are accepted or rejected together.
        if i < len(pairs) and pairs[i][0] == score:
            continue
        precision = correct / i
        if precision >= target and i >= min_support:
            best = ThresholdChoice(score, precision, i / len(pairs), i)
    return best


@dataclass
class ThresholdTable:
    """Auto-accept thresholds per field type, with optional per-tenant overrides."""

    global_thresholds: dict[str, float] = field(default_factory=dict)
    tenant_thresholds: dict[tuple[uuid.UUID, str], float] = field(default_factory=dict)

    def set(self, field_type: str, threshold: float, tenant_id: uuid.UUID | None = None) -> None:
        if not 0 <= threshold <= 1:
            raise ValueError("threshold must be within [0, 1]")
        if tenant_id is None:
            self.global_thresholds[field_type] = threshold
        else:
            self.tenant_thresholds[(tenant_id, field_type)] = threshold

    def lookup(self, field_type: str, tenant_id: uuid.UUID | None = None) -> float | None:
        if tenant_id is not None and (tenant_id, field_type) in self.tenant_thresholds:
            return self.tenant_thresholds[(tenant_id, field_type)]
        return self.global_thresholds.get(field_type)

    def auto_accept(
        self, field_type: str, calibrated: float, tenant_id: uuid.UUID | None = None
    ) -> bool:
        threshold = self.lookup(field_type, tenant_id)
        return threshold is not None and calibrated >= threshold

    @classmethod
    def from_mapping(cls, thresholds: Mapping[str, float]) -> ThresholdTable:
        table = cls()
        for field_type, t in thresholds.items():
            table.set(field_type, t)
        return table
