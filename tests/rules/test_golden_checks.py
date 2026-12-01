"""M6 acceptance on the synthetic golden set: 100% recall on blocking injected discrepancies and
fewer than 5% false positives among all findings."""

from __future__ import annotations

from collections import Counter
from functools import cache

import pytest

from app.core.rules_constants import Severity
from app.rules.checks.engine import run_checks
from app.rules.checks.model import Finding
from app.rules.starter import starter_check_rules
from tests.rules.golden import AS_OF, GoldenCase, cases

RULES = starter_check_rules()
BLOCKING = {r.rule_key for r in RULES if r.severity is Severity.BLOCKING}
CASES = cases()
BY_NAME = {c.name: c for c in CASES}


@cache
def _findings(name: str) -> list[Finding]:
    case = BY_NAME[name]
    return run_checks(case.check_input, RULES, lc=case.lc, as_of=AS_OF)


def _found(case: GoldenCase) -> set[tuple[str, str]]:
    return {(f.rule_key, f.subject_source or "") for f in _findings(case.name)}


def test_golden_set_is_big_and_varied() -> None:
    assert len(CASES) >= 200
    clean = [c for c in CASES if not c.expected]
    assert len(clean) == 36
    kinds = Counter(c.name.rsplit("-", 1)[-1] for c in CASES if c.expected)
    assert len(kinds) >= 18


def test_recall_on_blocking_injected_discrepancies_is_100_percent() -> None:
    missed = []
    expected_total = 0
    for case in CASES:
        expected = {label for label in case.expected if label[0] in BLOCKING}
        expected_total += len(expected)
        missed.extend((case.name, label) for label in expected - _found(case))
    assert expected_total >= 300
    assert missed == []


def test_false_positive_rate_is_below_5_percent() -> None:
    findings = 0
    false_positives = []
    for case in CASES:
        found = _found(case)
        findings += len(found)
        false_positives.extend((case.name, f) for f in found - case.expected)
    assert findings > 0
    rate = len(false_positives) / findings
    assert rate < 0.05, false_positives[:20]


@pytest.mark.parametrize("case", [c for c in CASES if not c.expected], ids=lambda c: c.name)
def test_clean_controls_produce_no_findings(case: GoldenCase) -> None:
    assert _findings(case.name) == []


def test_every_blocking_finding_names_both_sources_and_a_fix() -> None:
    for case in CASES:
        for f in _findings(case.name):
            assert f.explanation
            assert f.suggested_fix
            if f.severity is Severity.BLOCKING and f.operator.value not in {
                "presence",
                "lc_term",
                "consistency",
            }:
                roles = [s.role for s in f.sources]
                assert roles == ["reference", "subject"], (case.name, f)


def test_hs_example_from_the_brief() -> None:
    case = next(c for c in CASES if c.name == "textiles-s0-nolc-wrong_hs")
    [finding] = _findings(case.name)
    assert finding.suggested_fix is not None
    assert finding.suggested_fix.startswith("BL draft: HS code 5205.24 should be")
    assert finding.suggested_fix.endswith("as per master data.")
