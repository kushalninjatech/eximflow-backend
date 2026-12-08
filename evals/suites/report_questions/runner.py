"""Run the report questions through `ReportQueryPlanner` and score the checked answers.

No database: the planner needs a router, a tenant context and the offered reports. The live run
builds the real router from the providers with keys; the hermetic run (L0) scripts a fake
provider under every provider name with an oracle that answers from the golden set.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal

from app.ai.prompts.registry import get_prompt_registry
from app.ai.reports.planner import TASK, CheckedQuery, ReportQueryPlanner, convert
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider, LLMRequest, text_of
from app.clients.llm.fake import FakeLLMProvider, ScriptItem
from app.core.ai_assist_constants import ReportQuestionStatus
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from evals.suites.report_questions.metrics import (
    QuestionResult,
    ReportQuestionsReport,
    describe,
    is_exact,
)
from evals.synth.report_questions import (
    ReportQuestion,
    context_for,
    offered_for,
)

TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000601")
CTX = TenantContext(tenant_id=TENANT_ID, actor_type=ActorType.SYSTEM)


def build_router(providers: Mapping[str, LLMProvider]) -> ModelRouter:
    return ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("1000"), requests_per_minute=1_000_000
        ),
        features=None,  # the AI switch is not consulted
    )


def oracle_responder(
    questions: Sequence[ReportQuestion], *, overrides: Mapping[str, ScriptItem] | None = None
) -> Callable[[LLMRequest], ScriptItem]:
    """Answers each question from the golden set; `overrides` (question id -> answer) replace one.
    An unknown prompt gets `"{}"`, invalid on purpose."""
    by_text = sorted(questions, key=lambda q: len(q.text), reverse=True)

    def respond(request: LLMRequest) -> ScriptItem:
        prompt = text_of(request.messages)
        question = next((q for q in by_text if q.text in prompt), None)
        if question is None:
            return "{}"
        if overrides and question.id in overrides:
            return overrides[question.id]
        if question.expected:
            return question.expected[0].model_dump(mode="json")
        return {
            "report_key": None,
            "filters": [],
            "group_by": None,
            "sort": None,
            "explanation": "No report in the catalogue answers this question.",
            "alternatives": (
                [
                    {
                        "report_key": question.closest.value,
                        "explanation": "The closest report.",
                    }
                ]
                if question.closest is not None
                else []
            ),
        }

    return respond


def scripted_providers(
    questions: Sequence[ReportQuestion], *, overrides: Mapping[str, ScriptItem] | None = None
) -> dict[str, FakeLLMProvider]:
    respond = oracle_responder(questions, overrides=overrides)
    names = {spec.provider for spec in get_router_config().models.values()}
    return {p: FakeLLMProvider(provider_name=p, default=respond) for p in names}


def score(question: ReportQuestion, checked: CheckedQuery) -> QuestionResult:
    offered = offered_for(question.world)
    refused = checked.status is ReportQuestionStatus.UNSUPPORTED
    named: bool | None = None
    if question.unsupported and question.closest is not None:
        named = any(a.report_key == question.closest for a in checked.alternatives)
    exact = False
    if not question.unsupported:
        exact = is_exact(checked, [convert(e, offered) for e in question.expected], offered)
    return QuestionResult(
        id=question.id,
        text=question.text,
        world=question.world,
        unsupported=question.unsupported,
        status=checked.status,
        exact=exact,
        refused=refused,
        dropped=bool(checked.dropped),
        named_closest=named,
        got=describe(checked),
    )


async def run_questions(
    questions: Sequence[ReportQuestion], router: ModelRouter, *, concurrency: int = 8
) -> ReportQuestionsReport:
    planner = ReportQueryPlanner(router)
    gate = asyncio.Semaphore(concurrency)

    async def one(question: ReportQuestion) -> QuestionResult:
        ctx = context_for(question.world)
        async with gate:
            outcome = await planner.plan(
                CTX,
                question.text,
                reports=offered_for(question.world),
                today=ctx.today,
                time_zone=ctx.time_zone,
                base_currency=ctx.base_currency,
                fiscal_year_start_month=ctx.fiscal_year_start_month,
            )
        return score(question, outcome.checked)

    results = await asyncio.gather(*(one(q) for q in questions))
    return ReportQuestionsReport(results=list(results))


__all__ = ["TASK", "build_router", "oracle_responder", "run_questions", "scripted_providers"]
