"""Pure grading of Purser's answers by language and figures (#700). No network.

The language check is a script check plus a German stopword rule: enough to catch an answer in
the wrong language, deliberately not a language-identification library (no new dependency).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from evals.suites.purser_language.cases import LanguageCase

# Bars (not in evals/gates.yaml): at most 1 of 16 answers in the wrong language. The ticket says
# ">= 0.94 (at most 1 of 16 wrong)"; 15/16 is 0.9375, so the bar is 15/16 to keep the stated intent.
BAR_LANGUAGE_MATCH = 15 / 16
BAR_FIGURES_EXACT = 1.0
BAR_CITATIONS_VALID = 1.0

_MARKER = re.compile(r"\[\[[^\]]*\]\]")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_GERMAN_STOPWORDS = frozenset(
    ["der", "die", "das", "und", "ist", "nicht", "mit", "für", "ein", "eine"]
)
_SCRIPTS: Mapping[str, frozenset[str]] = {
    "DEVANAGARI": frozenset({"hi", "mr"}),
    "GUJARATI": frozenset({"gu"}),
    "TAMIL": frozenset({"ta"}),
    "ARABIC": frozenset({"ar"}),
}


def _script(ch: str) -> str | None:
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return None
    if name.startswith("LATIN"):
        return "LATIN"
    first = name.split(" ", 1)[0]
    return first if first in _SCRIPTS else None


def script_lang(text: str, figures: Sequence[str] = ()) -> frozenset[str]:
    """The languages the dominant script of the letters can be: markers and figures left out."""
    body = _MARKER.sub(" ", text)
    for figure in sorted(figures, key=len, reverse=True):
        body = body.replace(figure, " ")
    counts: Counter[str] = Counter()
    for ch in body:
        if ch.isalpha() and (script := _script(ch)) is not None:
            counts[script] += 1
    if not counts:
        return frozenset()
    dominant = counts.most_common(1)[0][0]
    if dominant != "LATIN":
        return _SCRIPTS[dominant]
    words = {w.lower() for w in _WORD.findall(body)}
    german = sum(1 for w in _GERMAN_STOPWORDS if w in words)
    return frozenset({"de"}) if german >= 2 else frozenset({"en"})


def has_native_digits(text: str) -> bool:
    return any(not ch.isascii() and ch.isdecimal() for ch in text)


@dataclass(frozen=True, slots=True)
class Answer:
    id: str
    text: str
    rejected_citations: tuple[object, ...] = ()


@dataclass(frozen=True, slots=True)
class CaseGrade:
    id: str
    language_match: bool
    figures_exact: bool
    citations_valid: bool


@dataclass(frozen=True, slots=True)
class Grade:
    cases: tuple[CaseGrade, ...]

    def _rate(self, metric: str) -> float:
        if not self.cases:
            return 0.0
        return sum(1 for c in self.cases if getattr(c, metric)) / len(self.cases)

    @property
    def language_match(self) -> float:
        return self._rate("language_match")

    @property
    def figures_exact(self) -> float:
        return self._rate("figures_exact")

    @property
    def citations_valid(self) -> float:
        return self._rate("citations_valid")

    def misses(self) -> list[str]:
        out: list[str] = []
        for metric, bar in (
            ("language_match", BAR_LANGUAGE_MATCH),
            ("figures_exact", BAR_FIGURES_EXACT),
            ("citations_valid", BAR_CITATIONS_VALID),
        ):
            rate = self._rate(metric)
            if rate < bar:
                failing = [c.id for c in self.cases if not getattr(c, metric)]
                out.append(f"{metric} {rate:.3f} < {bar}: {failing}")
        return out


def grade_case(case: LanguageCase, answer: Answer) -> CaseGrade:
    return CaseGrade(
        id=case.id,
        language_match=case.expected_lang in script_lang(answer.text, case.expected_figures),
        figures_exact=(
            all(f in answer.text for f in case.expected_figures)
            and not has_native_digits(answer.text)
        ),
        citations_valid=not answer.rejected_citations,
    )


def grade(cases: Sequence[LanguageCase], answers: Sequence[Answer]) -> Grade:
    by_id = {a.id: a for a in answers}
    return Grade(
        tuple(grade_case(c, by_id.get(c.id, Answer(c.id, "", ("missing answer",)))) for c in cases)
    )
