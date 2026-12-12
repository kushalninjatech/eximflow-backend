"""The LC clause review eval suite (#200) is wired: the live test records the metrics the gate reads,
the bars equal `evals/gates.yaml`, the nightly registers the built suite, and the `check` suite does
not also collect it."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from app.ai.evals.gates import load_gates
from evals import nightly
from evals.suites.check.lc_clauses import runner

ROOT = Path(__file__).resolve().parents[2]
GATES = ROOT / "evals" / "gates.yaml"
LIVE = ROOT / "evals" / "suites" / "check" / "lc_clauses" / "test_lc_clauses_eval.py"


def test_bars_equal_the_gates_file() -> None:
    gate = load_gates(GATES).jobs["lc_clause_review"].suites[0]
    assert gate.suite == "lc_clauses"
    assert {t.metric: t.value for t in gate.thresholds} == {
        "risky_clause_recall": Decimal(str(runner.MIN_RISKY_CLAUSE_RECALL)),
        "quotes_verbatim": Decimal(str(runner.MIN_QUOTES_VERBATIM)),
    }


def test_the_live_test_records_the_gated_metrics() -> None:
    text = LIVE.read_text("utf-8")
    for metric in ("risky_clause_recall", "quotes_verbatim"):
        assert f'"{metric}"' in text, metric


def test_nightly_registers_the_built_suite() -> None:
    spec = next(s for s in nightly.SUITES if s.name == "lc_clauses")
    assert spec.targets == ("evals/suites/check/lc_clauses",)
    assert spec.marker == "eval"
    assert spec.planned is None
    check = next(s for s in nightly.SUITES if s.name == "check")
    assert not any(t.endswith("evals/suites/check") for t in check.targets)
    assert all(not t.startswith("evals/suites/check/lc_clauses") for t in check.targets)


def test_live_suite_is_marked_eval() -> None:
    from evals.suites.check.lc_clauses import test_lc_clauses_eval as live

    marks = live.pytestmark if isinstance(live.pytestmark, list) else [live.pytestmark]
    assert "eval" in {mk.name for mk in marks}


def test_quotes_verbatim_is_the_kept_share() -> None:
    r = runner.ClauseReport(kept=3, dropped=1)
    assert r.quotes_verbatim == 0.75
    assert runner.ClauseReport().quotes_verbatim == 1.0
    assert set(r.as_dict()) >= {"risky_clause_recall", "quotes_verbatim", "false_flag_rate"}
