"""Run the money-at-risk golden set (#671) through the production readers and grade it.

- `live_router`: the `tasks.yaml` primary of both tasks alone (the low-cost model, no fallback),
  on the real provider adapter: what `test_record_money_at_risk` records.
- `replay_router`: a fake provider that answers each case with its recorded output, so the
  recorded mode grades offline (no network, no Docker) on every CI run.

Both go through `MoneyAtRiskRankReader` / `MoneyAtRiskDraftReader` with the inputs production
builds (`rank_input`, `draft_input`), so prompt, messages and schema are the real ones.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import RouterConfig, get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider
from app.clients.llm.fake import FakeLLMProvider
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.services.money_at_risk.ai import (
    DRAFT_TASK,
    RANK_TASK,
    WORKFLOW,
    MoneyAtRiskDraftReader,
    MoneyAtRiskRankReader,
    draft_input,
    draft_payload,
    rank_input,
    rank_payload,
)
from evals.suites.money_at_risk.cases import DRAFT_CASES, RANK_CASES, TODAY
from evals.suites.money_at_risk.metrics import Report, grade_draft, grade_rank

TASKS = (RANK_TASK, DRAFT_TASK)
CTX = TenantContext(tenant_id=uuid.UUID(int=671), actor_type=ActorType.SYSTEM)


def cases_hash() -> str:
    """SHA-256 of every case's facts as the model sees them: a changed case asks for a new
    recording."""
    digest = hashlib.sha256()
    for case in RANK_CASES:
        digest.update(
            f"{case.id}\n{rank_payload(case.base_currency, TODAY, case.facts)}\n".encode()
        )
    for dcase in DRAFT_CASES:
        digest.update(f"{dcase.id}\n{draft_payload(dcase.facts)}\n".encode())
    return digest.hexdigest()


def primary(cfg: RouterConfig | None = None) -> str:
    cfg = cfg or get_router_config()
    models = {cfg.candidates(t)[0] for t in TASKS}
    assert len(models) == 1, f"the two tasks have different primaries: {models}"
    return models.pop()


def _router(cfg: RouterConfig, providers: dict[str, LLMProvider]) -> ModelRouter:
    return ModelRouter(
        cfg,
        providers,
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("5"), requests_per_minute=600
        ),
    )


def solo_config() -> RouterConfig:
    """Both tasks on their primary alone: what is measured is the low-cost model."""
    cfg = get_router_config()
    model = primary(cfg)
    tasks = dict(cfg.tasks)
    for t in TASKS:
        tasks[t] = cfg.task(t).model_copy(update={"primary": model, "fallbacks": ()})
    return cfg.model_copy(update={"tasks": tasks})


def live_router(provider: LLMProvider) -> ModelRouter:
    return _router(solo_config(), {provider.name: provider})


def replay_router(recorded: dict[str, Any]) -> ModelRouter:
    cfg = solo_config()
    fake = FakeLLMProvider(provider_name=cfg.models[primary(cfg)].provider)
    for task, section in ((RANK_TASK, "rank"), (DRAFT_TASK, "draft")):
        for row in recorded[section]:
            # A recorded failure replays as an unparsable answer (no output).
            fake.push(task, row["output"] if row["output"] is not None else "not json")
    return _router(cfg, {fake.name: fake})


@dataclass(frozen=True)
class Answer:
    id: str
    output: dict[str, Any] | None
    cost_usd: Decimal


async def answer_all(router: ModelRouter) -> tuple[list[Answer], list[Answer]]:
    """Every case once, in order: the model's raw output (None when it failed or broke the
    schema) and the cost of the run."""
    rank_reader, draft_reader = MoneyAtRiskRankReader(router), MoneyAtRiskDraftReader(router)
    ranks: list[Answer] = []
    for case in RANK_CASES:
        r = await rank_reader.read(
            CTX, rank_input(case.base_currency, TODAY, case.facts), workflow=WORKFLOW, node="eval"
        )
        out = r.output.model_dump(mode="json") if r.ok and r.output is not None else None
        ranks.append(Answer(case.id, out, r.cost_usd))
    drafts: list[Answer] = []
    for dcase in DRAFT_CASES:
        d = await draft_reader.read(CTX, draft_input(dcase.facts), workflow=WORKFLOW, node="eval")
        out = d.output.model_dump(mode="json") if d.ok and d.output is not None else None
        drafts.append(Answer(dcase.id, out, d.cost_usd))
    return ranks, drafts


def grade(model: str, ranks: list[Answer], drafts: list[Answer]) -> Report:
    report = Report(model)
    for case, answer in zip(RANK_CASES, ranks, strict=True):
        report.ranks.append(grade_rank(case, answer.output))
    for dcase, answer in zip(DRAFT_CASES, drafts, strict=True):
        report.drafts.append(grade_draft(dcase, answer.output))
    report.cost_usd = sum((a.cost_usd for a in [*ranks, *drafts]), Decimal(0))
    return report
