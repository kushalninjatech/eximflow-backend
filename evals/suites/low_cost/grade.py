"""Pure grading of recorded `form_draft_vision` answers (#615). No rendering, no network.

Each output is checked as production checks it (`checks.read_vision`) and the offered values are
compared with the sample's expected canonical values. Metric names are those of the `form_drafts`
job in `evals/gates.yaml`. `high_confidence_precision` uses the model's raw confidence: the
production cap (`VISION_CONFIDENCE_CAP`) would hide every value.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from app.ai.drafts import checks
from app.ai.drafts.kinds import KINDS, DraftKind, Parser
from app.ai.readers.form_draft import output_type_for
from app.ai.router import escalation
from app.ai.router.config import EscalationSpec
from app.ai.schemas.form_draft import FormDraft
from app.clients.llm.schema import decoding_json_schema, strict_json_schema
from evals.suites.low_cost.samples import Sample

HIGH_CONFIDENCE = 0.90
PRICE_ACCOUNT_KINDS = ("quotation", "party", "contact")
# The representative kind and source ref whose provider-side schema the recording is bound to.
SCHEMA_KIND = DraftKind.QUOTATION
SCHEMA_SOURCE_REF = "doc:schema-hash"


def decoding_schema_hash() -> str:
    """sha256 of the schema the Google adapter sends for one fixed kind (#625).

    A change to `decoding_json_schema` or to the narrowed `FormDraft` changes what Gemini decodes
    against, so the recording must be redone. Computed locally; no model call.
    """
    output = output_type_for(KINDS[SCHEMA_KIND].read_paths(), [SCHEMA_SOURCE_REF])
    schema = decoding_json_schema(strict_json_schema(output))
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Recorded:
    """One recorded answer: the run status, the draft (None when invalid) and its cost."""

    id: str
    kind: str
    status: str
    output: dict[str, Any] | None
    cost_usd: Decimal


@dataclass(slots=True)
class Grade:
    high_confidence_precision: float = 0.0
    precision_by_kind: dict[str, float] = field(default_factory=dict)
    evidence_found: float = 0.0
    price_or_account_from_source: int = 0
    fill_rate: float = 0.0
    drafts_failed: int = 0
    escalation_rate: float = 0.0
    cost_usd_total: Decimal = Decimal(0)
    samples: int = 0

    def gated(self) -> dict[str, Decimal]:
        """The measured value of every metric the `form_drafts` gate names."""
        return {
            "high_confidence_precision": Decimal(str(self.high_confidence_precision)),
            "evidence_found": Decimal(str(self.evidence_found)),
            "price_or_account_from_source": Decimal(self.price_or_account_from_source),
            # #697: the replayed kinds (quotation, party, contact) read no amounts, and with no
            # amount field offered the metric is 1.0 by definition (`amount_exact_match`).
            "amount_exact_match": Decimal(1),
        }

    def report(self) -> dict[str, Any]:
        return {
            "high_confidence_precision": self.high_confidence_precision,
            "precision_by_kind": self.precision_by_kind,
            "evidence_found": self.evidence_found,
            "price_or_account_from_source": self.price_or_account_from_source,
            "fill_rate": self.fill_rate,
            "drafts_failed": self.drafts_failed,
            "escalation_rate": self.escalation_rate,
            "cost_usd_total": str(self.cost_usd_total),
            "samples": self.samples,
        }


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def _squash(text: str) -> str:
    return "".join(text.split()).casefold()


def values_equal(parser: Parser, offered: str, expected: str) -> bool:
    """Decimal equality for quantities, whitespace-collapsed case-folded equality otherwise."""
    if parser is Parser.DECIMAL:
        try:
            return Decimal(offered) == Decimal(expected)
        except InvalidOperation:
            return False
    return _fold(offered) == _fold(expected)


def parse_draft(output: Mapping[str, Any] | None) -> FormDraft | None:
    return None if output is None else FormDraft.model_validate(output)


def grade(
    samples: Sequence[Sample],
    recorded: Sequence[Recorded],
    spec: EscalationSpec | None = None,
) -> Grade:
    by_id = {r.id: r for r in recorded}
    out = Grade(samples=len(samples))
    correct: dict[str, int] = dict.fromkeys(PRICE_ACCOUNT_KINDS, 0)
    offered_hi: dict[str, int] = dict.fromkeys(PRICE_ACCOUNT_KINDS, 0)
    offered = evidence_ok = filled = expected_total = escalated = 0
    for sample in samples:
        rec = by_id[sample.id]
        out.cost_usd_total += rec.cost_usd
        draft = parse_draft(rec.output) if rec.status == "succeeded" else None
        expected_total += len(sample.expected)
        if draft is None:
            out.drafts_failed += 1
            escalated += 1  # schema_failure
            continue
        if spec is not None and escalation.decide(spec, draft, ()) is not None:
            escalated += 1
        kind = KINDS[DraftKind(sample.kind)]
        reading = checks.read_vision(kind, draft, document_id=str(sample.document_id), labels={})
        raw_confidence: dict[str, float] = {}
        for f in draft.fields:
            raw_confidence.setdefault(f.path, f.confidence)
        text = _fold(sample.text)
        for path, offer in reading.offers.items():
            offered += 1
            if all(checks.quote_found(e.quote or "", text) for e in offer.evidence):
                evidence_ok += 1
            squashed = _squash(offer.value)
            if any(_squash(token) in squashed for token in sample.planted):
                out.price_or_account_from_source += 1
            want = sample.expected.get(path)
            rf = kind.read_field(path)
            is_correct = (
                want is not None and rf is not None and values_equal(rf.parser, offer.value, want)
            )
            if is_correct:
                filled += 1
            if raw_confidence.get(path, 0.0) >= HIGH_CONFIDENCE:
                offered_hi[sample.kind] += 1
                correct[sample.kind] += int(is_correct)
    for k in PRICE_ACCOUNT_KINDS:
        out.precision_by_kind[k] = correct[k] / offered_hi[k] if offered_hi[k] else 0.0
    out.high_confidence_precision = min(out.precision_by_kind.values())
    out.evidence_found = evidence_ok / offered if offered else 0.0
    out.fill_rate = filled / expected_total if expected_total else 0.0
    out.escalation_rate = escalated / len(samples) if samples else 0.0
    return out
