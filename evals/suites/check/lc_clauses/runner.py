"""Run `lc_clause_review` over the synthetic cases and score it: recall on the risky clauses
(target 100%), flags on clean clauses (target none), and every kept quote verbatim (by
construction: `verify` drops the others, counted as `dropped`)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.ai.lc.clause_review import (
    LcClauseReviewReader,
    clauses_of,
    output_type_for,
    review_input,
    verify,
)
from app.clients.llm.base import LLMProvider
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from evals.suites.check.lc_clauses.cases import CASES, ClauseCase
from evals.suites.extraction.runner import build_router


@dataclass
class ClauseReport:
    risky: int = 0
    flagged_risky: int = 0
    clean: int = 0
    flagged_clean: int = 0
    dropped: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def recall(self) -> float:
        return self.flagged_risky / self.risky if self.risky else 1.0

    @property
    def false_flag_rate(self) -> float:
        return self.flagged_clean / self.clean if self.clean else 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "recall": self.recall,
            "false_flag_rate": self.false_flag_rate,
            "dropped": self.dropped,
            "failures": self.failures,
        }


async def run_lc_clause_eval(
    providers: Mapping[str, LLMProvider], cases: Sequence[ClauseCase] = CASES
) -> ClauseReport:
    router, _ = build_router(providers)
    reader = LcClauseReviewReader(router)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.AI)
    report = ClauseReport()
    for case in cases:
        clauses = clauses_of([], [], case.documents_text, case.conditions_text)
        result = await reader.review(
            ctx,
            review_input(clauses, case.facts, case.name),
            output_type=output_type_for(clauses, list(case.facts)),
            workflow="eval",
            node="lc_clause_review",
        )
        if not result.ok or result.output is None:
            report.failures.append(f"{case.name}: {result.status.value}")
            continue
        checked = verify(
            result.output.findings,
            clauses,
            {"46A": case.documents_text, "47A": case.conditions_text},
            list(case.facts),
        )
        flagged = {k.clause_id for k in checked.kept}
        report.dropped += len(checked.dropped)
        report.risky += len(case.risky)
        report.flagged_risky += len(case.risky & flagged)
        report.clean += len(case.clean)
        report.flagged_clean += len(case.clean & flagged)
        for missed in sorted(case.risky - flagged):
            report.failures.append(f"{case.name}: missed {missed}")
    return report
