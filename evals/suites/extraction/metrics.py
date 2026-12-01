"""Extraction metrics (BUILD_PROMPT §9.1): per-field precision and recall, auto-accept precision,
coverage, calibration error (ECE) and cost per document. Pure.

Definitions, per field key (and overall):
- precision: correct predictions / predictions;
- recall: correct predictions / ground-truth values;
- auto-accept precision: correct auto-accepted / auto-accepted (None when nothing auto-accepted);
- coverage: auto-accepted / ground-truth values (the share no person had to look at);
- ECE: expected calibration error of the field scores against correctness (10 bins).
A prediction is correct when its normalised value equals the normalised ground truth.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from app.ai.confidence import expected_calibration_error


@dataclass(frozen=True)
class FieldOutcome:
    doc_type: str
    key: str
    row: int | None
    truth: str | None  # None: the reader returned a value that isn't on the document
    predicted: str | None  # None: the reader missed a value that is on the document
    correct: bool
    score: float | None = None
    auto_accepted: bool = False
    boxed: bool = False
    degraded: bool = False


@dataclass
class KeyMetrics:
    key: str
    truths: int = 0
    predictions: int = 0
    correct: int = 0
    auto_accepted: int = 0
    auto_correct: int = 0
    scores: list[float] = field(default_factory=list)
    labels: list[bool] = field(default_factory=list)

    @property
    def precision(self) -> float | None:
        return self.correct / self.predictions if self.predictions else None

    @property
    def recall(self) -> float | None:
        return self.correct / self.truths if self.truths else None

    @property
    def auto_accept_precision(self) -> float | None:
        return self.auto_correct / self.auto_accepted if self.auto_accepted else None

    @property
    def coverage(self) -> float | None:
        return self.auto_accepted / self.truths if self.truths else None

    @property
    def ece(self) -> float | None:
        return expected_calibration_error(self.scores, self.labels) if self.scores else None

    def as_dict(self) -> dict[str, float | int | str | None]:
        return {
            "key": self.key,
            "truths": self.truths,
            "predictions": self.predictions,
            "correct": self.correct,
            "precision": self.precision,
            "recall": self.recall,
            "auto_accepted": self.auto_accepted,
            "auto_accept_precision": self.auto_accept_precision,
            "coverage": self.coverage,
            "ece": self.ece,
        }


@dataclass
class ExtractionReport:
    overall: KeyMetrics
    per_key: dict[str, KeyMetrics]
    documents: int
    cost_usd: Decimal
    unboxed_auto_accepted: int  # must always be 0 (M3: every auto-accepted field has evidence)

    @property
    def cost_per_document(self) -> Decimal:
        return (self.cost_usd / self.documents) if self.documents else Decimal(0)

    def as_dict(self) -> dict[str, object]:
        return {
            "documents": self.documents,
            "cost_usd": str(self.cost_usd),
            "cost_per_document": str(self.cost_per_document),
            "unboxed_auto_accepted": self.unboxed_auto_accepted,
            "overall": self.overall.as_dict(),
            "per_key": {k: m.as_dict() for k, m in sorted(self.per_key.items())},
        }


def _add(m: KeyMetrics, o: FieldOutcome) -> None:
    if o.truth is not None:
        m.truths += 1
    if o.predicted is not None:
        m.predictions += 1
        m.correct += int(o.correct)
        if o.score is not None:
            m.scores.append(o.score)
            m.labels.append(o.correct)
        if o.auto_accepted:
            m.auto_accepted += 1
            m.auto_correct += int(o.correct)


def report(
    outcomes: Iterable[FieldOutcome], *, documents: int, cost_usd: Decimal = Decimal(0)
) -> ExtractionReport:
    overall = KeyMetrics("*")
    per_key: dict[str, KeyMetrics] = defaultdict(lambda: KeyMetrics(""))
    unboxed = 0
    for o in outcomes:
        if o.key not in per_key:
            per_key[o.key] = KeyMetrics(o.key)
        _add(per_key[o.key], o)
        _add(overall, o)
        if o.auto_accepted and not o.boxed:
            unboxed += 1
    return ExtractionReport(overall, dict(per_key), documents, cost_usd, unboxed)


def labelled_scores(outcomes: Sequence[FieldOutcome]) -> dict[str, list[tuple[float, bool]]]:
    """(score, correct) per field key: the input calibration needs."""
    out: dict[str, list[tuple[float, bool]]] = defaultdict(list)
    for o in outcomes:
        if o.predicted is not None and o.score is not None:
            out[o.key].append((o.score, o.correct))
    return dict(out)
