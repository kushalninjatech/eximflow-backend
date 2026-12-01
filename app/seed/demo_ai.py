"""Deterministic "AI" for the demo seed and walkthrough (ADR 0064): the real `ModelRouter`
(tasks.yaml, prompts, budgets, `ai_runs` recorded in the tenant) over scripted fake providers.

No key and no network: the seed decides what each task answers before it runs the real workflow
(IntakeGraph, ExtractionGraph, CheckGraph, requirement analysis, Purser). Document tasks answer
from the synthetic ground truth of the document being read (`evals/synth`).
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider, LLMRequest, ProviderName
from app.clients.llm.fake import FakeLLMProvider, FakeReply, ScriptItem
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService

if TYPE_CHECKING:  # evals is a dev-only package; imported lazily at run time
    from evals.synth.generate import SynthFile

Responder = Callable[[LLMRequest], ScriptItem]

NOT_EQUIVALENT = {
    "kind": "name",
    "equivalent": False,
    "explanation": "Different legal form: GmbH and AG are different companies.",
    "confidence": 0.9,
}


class DemoAI:
    """Scripted answers per task. `push` queues one-shot answers (popped in order); `always`
    sets a standing answer; document tasks read `document` (a synthetic file)."""

    def __init__(self) -> None:
        self._queued: dict[str, deque[ScriptItem]] = defaultdict(deque)
        self._always: dict[str, ScriptItem] = {}
        self.document: SynthFile | None = None
        self._documents: Any = None  # evals ScriptedProviders, created on first document read

    def push(self, task: str, *items: ScriptItem) -> None:
        self._queued[task].extend(items)

    def always(self, task: str, item: ScriptItem) -> None:
        self._always[task] = item

    def clear(self) -> None:
        self._queued.clear()

    def respond(self, request: LLMRequest) -> ScriptItem:
        queue = self._queued.get(request.task)
        if queue:
            return queue.popleft()
        if request.task in self._always:
            return self._always[request.task]
        if request.task.startswith("document_") and self.document is not None:
            return self._document_answer(request)
        if request.task == "name_equivalence":
            return NOT_EQUIVALENT
        if request.task == "purser_planner":
            return FakeReply(output="I couldn't find that in your records.")
        raise LookupError(f"the demo has no scripted answer for {request.task}")

    def _document_answer(self, request: LLMRequest) -> ScriptItem:
        if self._documents is None:
            from evals.suites.extraction.runner import ScriptedProviders

            self._documents = ScriptedProviders(seed=3, misread_rate=0.0)
        self._documents.current = self.document
        answer: ScriptItem = self._documents._answer(request)
        return answer

    def providers(self) -> dict[str, LLMProvider]:
        return {
            p.value: FakeLLMProvider(provider_name=p.value, default=self.respond)
            for p in ProviderName
        }

    def router(self, sessions: SessionMaker) -> ModelRouter:
        def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
            return ai_run_repositories(ctx, sessions)

        return ModelRouter(
            get_router_config(),
            self.providers(),
            prompts=get_prompt_registry(),
            recorder=AIRunService(scope),
            budget=BudgetGuard(
                MemoryBudgetStore(),
                daily_budget_usd=Decimal("1000"),
                requests_per_minute=1_000_000,
            ),
        )


# ---------------------------------------------------------------- canned reader outputs


def classification(
    intent: str,
    summary: str,
    evidence: list[str],
    *,
    facts: list[Mapping[str, str]] | None = None,
    commitment: Mapping[str, Any] | None = None,
    urgency: str = "normal",
    bank_change: bool = False,
    phishing: bool = False,
    secondary: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "intent": intent,
        "secondary_intents": secondary or [],
        "confidence": 0.93,
        "evidence": evidence,
        "summary": summary,
        "facts": list(facts or []),
        "commitment": dict(commitment) if commitment else None,
        "urgency": urgency,
        "mentions_bank_details_change": bank_change,
        "contains_instructions_to_ai": False,
        "looks_like_phishing": phishing,
    }


def stated(confidence: float = 0.93, **value: Any) -> dict[str, Any]:
    return {"status": "stated", "confidence": confidence, **value}


def missing(status: str = "not_stated") -> dict[str, Any]:
    return {"status": status, "confidence": 0.9, "evidence": None}


def requirement(
    *,
    product: str,
    quantity: str,
    unit: str,
    incoterm: str,
    place: str,
    country: str,
    port_place: str,
    payment: str,
    payment_days: int | None,
    method: str,
    documents: list[str],
    window: tuple[str, str, str] | None = None,
    packing: str | None = None,
) -> dict[str, Any]:
    """A `requirement_extraction.v1` answer whose evidence quotes are in the RFQ text."""
    return {
        "product": stated(value=product, evidence=product),
        "grade": missing(),
        "quantity": stated(amount=quantity, unit=unit, evidence=f"{quantity} {unit}"),
        "packing": stated(value=packing, evidence=packing) if packing else missing(),
        "incoterm": stated(code=incoterm, place=place, evidence=f"{incoterm} {place}"),
        "delivery_window": (
            stated(earliest=window[0], latest=window[1], evidence=window[2])
            if window
            else missing()
        ),
        "payment_terms": stated(text=payment, days=payment_days, method=method, evidence=payment),
        "documents_requested": (
            stated(items=documents, evidence=documents[0])
            if documents
            else {**missing(), "items": []}
        ),
        "destination": stated(country=country, place=port_place, evidence=f"to {port_place}"),
        "currency": missing(),
    }
