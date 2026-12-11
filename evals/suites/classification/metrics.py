"""Golden set and grading of the HS suggestion eval (#696). Pure code: no database, no model.

A suggestion counts only after the code checks of #97 (`AIDraftService._hs_codes`): its quote,
when it gives one, is in the product text; the country pack accepts the code's shape for export;
a code repeated is kept once; its 4-digit heading is in our nomenclature (the seeded
`hs_headings.csv`, the same rows the database holds). Accuracy is graded at HS-6, the
international root, because national digits differ by country. The bar comes from
`evals/gates.yaml` job `hs_suggestions` (a hermetic test keeps them equal).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Literal

from app.ai.drafts.checks import quote_found
from app.core.constants import TradeDirection
from app.packs.registry import get_pack
from app.seed.reference import DATASETS, read_rows
from app.validators.hs import hs6, normalize_hs_code

SUITE = "classification"
GOLDEN = Path(__file__).resolve().parents[2] / "data" / "classification" / "hs_golden.jsonl"
MIN_TOP3_ACCURACY = 0.9
TOP_N = 3
Source = Literal["cbp_cross", "eu_ebti"]
# The tariff a ruling's codes belong to: the country the suggestions are asked for.
COUNTRY: Mapping[str, str] = {"cbp_cross": "US", "eu_ebti": "EU"}
# What a product text may never hold: a code (4+ digits, or a dotted code) or the words a ruling
# uses to name its answer.
CODE_LEAK = re.compile(r"\d{4,}|\b\d{2}\.\d{2}\.\d{2}\b")
WORD_LEAK = re.compile(r"heading|subheading|classified", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class GoldenItem:
    id: str
    source: Source
    ruling_ref: str
    url: str
    accessed: str
    product_text: str
    expected_hs6: str
    chapter: int

    @property
    def country(self) -> str:
        return COUNTRY[self.source]

    @property
    def facts(self) -> dict[str, str]:
        """The product facts #97 sends to `hs_suggest` (a ruling gives a description)."""
        return {"description": self.product_text}


def parse_item(raw: Mapping[str, Any]) -> GoldenItem:
    return GoldenItem(
        id=str(raw["id"]),
        source=raw["source"],
        ruling_ref=str(raw["ruling_ref"]),
        url=str(raw["url"]),
        accessed=str(raw["accessed"]),
        product_text=str(raw["product_text"]),
        expected_hs6=str(raw["expected_hs6"]),
        chapter=int(raw["chapter"]),
    )


def load_golden(path: Path = GOLDEN, limit: int | None = None) -> tuple[GoldenItem, ...]:
    """The golden set in its fixed order (the first `limit` items when given)."""
    lines = [ln for ln in path.read_text("utf-8").splitlines() if ln.strip()]
    items = tuple(parse_item(json.loads(ln)) for ln in lines)
    return items[:limit] if limit is not None else items


def leaks(text: str) -> list[str]:
    """Codes or answer words found in a product text (empty when clean)."""
    return [m.group(0) for m in (*CODE_LEAK.finditer(text), *WORD_LEAK.finditer(text))]


@cache
def known_headings() -> frozenset[str]:
    """The 4-digit headings of our nomenclature (`app/seed/reference/hs_headings.csv`)."""
    dataset = next(d for d in DATASETS if d.filename == "hs_headings.csv")
    return frozenset(str(row.model_dump()["code"]) for row in read_rows(dataset))


@dataclass(frozen=True, slots=True)
class Suggested:
    """One suggestion as the model gave it (`HsSuggestion` fields)."""

    code: str
    confidence: float
    quote: str | None = None


def checked_codes(
    suggestions: Iterable[Suggested],
    *,
    country: str,
    product_text: str,
    headings: frozenset[str] | None = None,
) -> tuple[str, ...]:
    """The codes #97 would keep, in the model's order (normalised, digits only)."""
    allowed = known_headings() if headings is None else headings
    pack = get_pack(country)
    kept: list[str] = []
    for s in suggestions:
        if s.quote is not None and not quote_found(s.quote, product_text):
            continue  # a quote not in the source drops the suggestion (`_hs_run`)
        code = normalize_hs_code(s.code)
        if not pack.validate_tariff_code(code, TradeDirection.EXPORT).ok or code in kept:
            continue
        if code[:4] in allowed:
            kept.append(code)
    return tuple(kept)


@dataclass(frozen=True, slots=True)
class ItemResult:
    id: str
    chapter: int
    expected_hs6: str
    kept: tuple[str, ...] = ()  # codes after the checks, best first
    escalated: bool = False  # the router retried the low-cost answer on the frontier tier
    failed: bool = False  # no usable answer (provider error, budget, schema refusal)
    reason: str | None = None

    @property
    def top(self) -> tuple[str, ...]:
        return self.kept[:TOP_N]

    @property
    def top3_hit(self) -> bool:
        return self.expected_hs6 in {hs6(c) for c in self.top}

    @property
    def top1_hit(self) -> bool:
        return bool(self.kept) and hs6(self.kept[0]) == self.expected_hs6

    @property
    def heading_top3_hit(self) -> bool:
        return self.expected_hs6[:4] in {c[:4] for c in self.top}


def grade_item(
    item: GoldenItem,
    suggestions: Sequence[Suggested] | None,
    *,
    escalated: bool = False,
    reason: str | None = None,
    headings: frozenset[str] | None = None,
) -> ItemResult:
    """`suggestions` None: the run gave no output."""
    if suggestions is None:
        return ItemResult(
            item.id,
            item.chapter,
            item.expected_hs6,
            escalated=escalated,
            failed=True,
            reason=reason,
        )
    kept = checked_codes(
        suggestions, country=item.country, product_text=item.product_text, headings=headings
    )
    return ItemResult(item.id, item.chapter, item.expected_hs6, kept, escalated=escalated)


def suggestions_of(output: Mapping[str, Any] | None) -> list[Suggested] | None:
    """`HsSuggestions` as JSON (a recording, a model dump) -> `Suggested` list."""
    if output is None:
        return None
    return [
        Suggested(str(s["code"]), float(s["confidence"]), s.get("quote"))
        for s in output.get("suggestions", [])
    ]


def _ratio(num: int, den: int) -> float:
    return num / den if den else 0.0


@dataclass
class ClassificationReport:
    results: list[ItemResult] = field(default_factory=list)

    def _share(self, hit: str) -> float:
        return _ratio(sum(1 for r in self.results if getattr(r, hit)), len(self.results))

    @property
    def top3_accuracy(self) -> float:
        return self._share("top3_hit")

    @property
    def top1_accuracy(self) -> float:
        return self._share("top1_hit")

    @property
    def heading_top3_accuracy(self) -> float:
        return self._share("heading_top3_hit")

    @property
    def empty_rate(self) -> float:
        """Items with no code left after the checks (failed runs included)."""
        return _ratio(sum(1 for r in self.results if not r.kept), len(self.results))

    @property
    def escalation_rate(self) -> float:
        return self._share("escalated")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.failed)

    def passes(self) -> bool:
        return self.top3_accuracy >= MIN_TOP3_ACCURACY

    def as_metrics(self) -> dict[str, float]:
        return {
            "top3_accuracy": self.top3_accuracy,
            "top1_accuracy": self.top1_accuracy,
            "heading_top3_accuracy": self.heading_top3_accuracy,
            "empty_rate": self.empty_rate,
            "escalation_rate": self.escalation_rate,
            "failed": float(self.failed),
            "samples": float(len(self.results)),
        }

    def misses(self) -> list[str]:
        return [
            f"{r.id}: want {r.expected_hs6}, kept {', '.join(r.top) or 'none'}"
            + (f" ({r.reason})" if r.reason else "")
            for r in self.results
            if not r.top3_hit
        ]

    def summary(self) -> str:
        line = " ".join(f"{k}={v:.4f}" for k, v in self.as_metrics().items())
        return "\n".join([f"classification {line}", *self.misses()[:20]])
