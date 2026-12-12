"""LC clause review on real models (#200): every risky clause flagged with a verbatim quote, few
clean clauses flagged."""

from __future__ import annotations

import pytest

from app.clients.llm.base import LLMProvider
from evals.conftest import write_report
from evals.reporting import record_metrics
from evals.suites.check.lc_clauses.runner import (
    MIN_QUOTES_VERBATIM,
    MIN_RISKY_CLAUSE_RECALL,
    run_lc_clause_eval,
)

pytestmark = pytest.mark.eval


async def test_risky_clauses_are_flagged_with_verbatim_quotes(
    providers: dict[str, LLMProvider],
) -> None:
    r = await run_lc_clause_eval(providers)
    write_report("lc_clauses", r.as_dict())
    record_metrics(
        "lc_clauses",
        {
            "risky_clause_recall": r.recall,
            "quotes_verbatim": r.quotes_verbatim,
            "false_flag_rate": r.false_flag_rate,
        },
    )
    assert not [f for f in r.failures if "missed" not in f]
    assert r.recall >= MIN_RISKY_CLAUSE_RECALL, r.failures
    assert r.quotes_verbatim >= MIN_QUOTES_VERBATIM
