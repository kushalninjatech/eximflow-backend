"""Run the golden set through the real `HsSuggestReader` (#97) and grade it (#696).

The reader is called as `AIDraftService._hs_run` calls it (`suggest_input` with the product facts
and the tariff country), through a `ModelRouter`, so the low-cost primary, its frontier escalation
(#615) and schema validation all apply. Two routers:

- `scripted_router`: fake providers answer each item from its expected HS-6 (plus two wrong
  headings). `misread` mode corrupts the first item and every tenth one, slightly more than one
  in ten, so the run falls under the 0.9 bar (every code wrong, low confidence, so the
  router escalates and the frontier answer is just as wrong), to prove the grader can fail.
- `live_router`: the real providers (`-m eval`, costs money). Never in CI or hermetic tests.

No database: runs are recorded in memory and headings come from the seeded CSV.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from decimal import Decimal
from typing import Any, Literal

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.hs_suggest import HsSuggestReader, suggest_input
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.redaction import redact_text
from app.ai.router.router import ModelRouter, RouterResult
from app.ai.schemas.hs_suggestions import HsSuggestions
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider, LLMRequest, text_of
from app.clients.llm.factory import get_llm_providers
from app.clients.llm.fake import FakeLLMProvider, ScriptItem
from app.core.config import get_settings
from app.core.constants import ActorType, TradeDirection
from app.core.exceptions import AppError
from app.core.tenancy import TenantContext
from app.packs.registry import get_pack
from evals.suites.classification.metrics import (
    ClassificationReport,
    GoldenItem,
    grade_item,
    known_headings,
    suggestions_of,
)

Mode = Literal["exact", "misread"]
WORKFLOW = "eval_classification"
NODE = "hs_suggest"
MISREAD_EVERY = 10
_RIGHT_CONFIDENCE = 0.85
_WRONG_CONFIDENCE = 0.4  # under the `hs_suggest` escalation floor (0.6): the router escalates


def _national(code: str, item: GoldenItem) -> str:
    """A 6- or 4-digit code padded to the national length the country pack wants."""
    lengths = get_pack(item.country).tariff.digits_for(TradeDirection.EXPORT)
    return code.ljust(max(lengths), "0")


def _other_headings(heading: str, n: int) -> list[str]:
    """`n` headings of our nomenclature that are not `heading` (deterministic)."""
    ordered = sorted(known_headings())
    i = ordered.index(heading) if heading in ordered else 0
    return [ordered[(i + k) % len(ordered)] for k in range(7, 7 + 13 * n, 13)][:n]


def oracle_answer(item: GoldenItem, *, wrong: bool = False) -> dict[str, Any]:
    """What a fake model says for `item`: the right HS-6 first and two other headings, or (when
    `wrong`) three other headings only."""
    quote = item.product_text[:40]
    others = _other_headings(item.expected_hs6[:4], 3)
    if wrong:
        codes = [(h, _WRONG_CONFIDENCE) for h in others]
    else:
        codes = [(item.expected_hs6, _RIGHT_CONFIDENCE), (others[0], 0.3), (others[1], 0.2)]
    return {
        "suggestions": [
            {
                "code": _national(c, item),
                "reason": "Matches the goods description.",
                "confidence": conf,
                "quote": quote,
            }
            for c, conf in codes
        ]
    }


def oracle_responder(
    items: Sequence[GoldenItem], mode: Mode = "exact"
) -> Callable[[LLMRequest], ScriptItem]:
    """Finds the item by its product text in the facts block. In `misread` mode the first item and every tenth item
    (by golden-set position) is answered wrongly, on the low-cost call and on the escalation.
    The model sees the text after the router's redaction (an account-like token is masked), so the
    item is looked up by its redacted text."""
    position = {redact_text(item.product_text).text: n for n, item in enumerate(items)}

    def respond(request: LLMRequest) -> ScriptItem:
        text = text_of(request.messages)
        hit = next((t for t in position if f"description: {t}" in text), None)
        if hit is None:
            return {"suggestions": []}  # an unknown input never gets a made-up answer
        n = position[hit]
        wrong = mode == "misread" and (n == 0 or n % MISREAD_EVERY == MISREAD_EVERY - 1)
        return oracle_answer(items[n], wrong=wrong)

    return respond


def _router(providers: dict[str, LLMProvider], budget: BudgetGuard) -> ModelRouter:
    return ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=budget,
    )


def scripted_router(items: Sequence[GoldenItem], mode: Mode = "exact") -> ModelRouter:
    """Every provider the router config names answers from the oracle (no network)."""
    respond = oracle_responder(items, mode)
    names = {m.provider for m in get_router_config().models.values()}
    providers: dict[str, LLMProvider] = {
        name: FakeLLMProvider(provider_name=name, default=respond) for name in sorted(names)
    }
    budget = BudgetGuard(
        MemoryBudgetStore(), daily_budget_usd=Decimal(1000), requests_per_minute=1_000_000
    )
    return _router(providers, budget)


def live_router() -> ModelRouter:
    """The real providers with keys (`LLM_PROVIDER_MODE=live`); costs money."""
    settings = get_settings()
    budget = BudgetGuard(
        MemoryBudgetStore(),
        daily_budget_usd=settings.ai_daily_budget_usd,
        requests_per_minute=settings.ai_requests_per_minute,
    )
    return _router(get_llm_providers(), budget)


def eval_context() -> TenantContext:
    return TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)


async def suggest(
    reader: HsSuggestReader, ctx: TenantContext, item: GoldenItem
) -> RouterResult[HsSuggestions] | str:
    """The router result, or the error code when the call raised (budget, provider, switch)."""
    try:
        return await reader.suggest(
            ctx, suggest_input(item.facts, item.country), workflow=WORKFLOW, node=NODE
        )
    except AppError as exc:
        return type(exc).__name__


def record_of(item: GoldenItem, result: RouterResult[HsSuggestions] | str) -> dict[str, Any]:
    """One item's outcome as JSON (what a recording holds)."""
    if isinstance(result, str):
        return {"id": item.id, "status": "error", "reason": result, "output": None}
    ok = result.ok and result.output is not None
    return {
        "id": item.id,
        "status": result.status.value,
        "reason": None if ok else (result.reason or result.status.value),
        "output": result.output.model_dump(mode="json") if ok and result.output else None,
        "escalated": result.escalation is not None,
        "model": result.model,
        "cost_usd": str(result.cost_usd),
    }


def grade_records(
    items: Sequence[GoldenItem], records: Sequence[dict[str, Any]]
) -> ClassificationReport:
    """Grade recorded outcomes (by item id); an item without a record counts as failed."""
    by_id = {r["id"]: r for r in records}
    report = ClassificationReport()
    for item in items:
        rec = by_id.get(item.id)
        if rec is None:
            report.results.append(grade_item(item, None, reason="not recorded"))
            continue
        report.results.append(
            grade_item(
                item,
                suggestions_of(rec.get("output")),
                escalated=bool(rec.get("escalated")),
                reason=rec.get("reason"),
            )
        )
    return report


async def run_items(
    items: Sequence[GoldenItem], router: ModelRouter
) -> tuple[ClassificationReport, list[dict[str, Any]]]:
    """Every item through the reader, one at a time; the report and the per-item records."""
    reader = HsSuggestReader(router)
    ctx = eval_context()
    records = [record_of(item, await suggest(reader, ctx, item)) for item in items]
    return grade_records(items, records), records
