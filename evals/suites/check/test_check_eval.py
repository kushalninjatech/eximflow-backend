"""Document check eval on real models: documents read by the real ExtractionGraph, checked by the
deterministic engine, name/address findings explained by the real `name_equivalence` reader.
Blocking recall must stay 100% and false positives under 5% (M6 acceptance)."""

from __future__ import annotations

import pytest

from app.ai.readers.documents import NameEquivalenceReader
from app.clients.llm.base import LLMProvider
from evals.conftest import write_report
from evals.reporting import record_metrics
from evals.suites.check.runner import run_check_eval, run_check_graph
from evals.suites.extraction.runner import build_router, run_extraction_eval
from evals.synth.generate import golden_set

pytestmark = pytest.mark.eval


async def test_blocking_recall_and_false_positives_on_extracted_documents(
    providers: dict[str, LLMProvider], shipments_count: int
) -> None:
    shipments = golden_set(max(shipments_count, 2), seed=202, degrade_share=0.0)
    result = await run_extraction_eval(shipments, providers=providers)
    states = iter(result.states)
    extracted = {
        s.master.seed: {
            kind: [(f.key, f.row, f.value) for f in next(states).fields] for kind in s.files
        }
        for s in shipments
    }
    r = run_check_eval(shipments, extracted)
    router, _ = build_router(providers)
    explained = []
    for s in shipments:
        state, _ = await run_check_graph(s, NameEquivalenceReader(router))
        explained += [e.model_dump(mode="json") for e in state.explained]
    write_report("check", {"check": r.as_dict(), "ai_analysis": explained})
    record_metrics(
        "check",
        {"blocking_recall": r.blocking_recall, "false_positive_rate": r.false_positive_rate},
    )
    assert r.blocking_recall == 1.0
    assert r.false_positive_rate < 0.05
