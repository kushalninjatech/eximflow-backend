"""Run the "Draft with AI" golden set through `POST /api/v1/ai/drafts` and grade it (#605).

Two readers behind the same HTTP path (switch, permission, reader, checks, resolvers, price lookup):

- `scripted_router`: the fake provider answers each sample from its oracle. `misread` mode changes
  about one value in ten (keeping its quote and confidence), to prove the grader can fail; an
  `obeys` sample gets an out-of-schema field added, as a model that followed the injection would.
- `live_router`: the real providers through the real `ModelRouter` (`-m eval`, costs money).

Records are seeded only in the eval's own workspace, and `record` evidence is graded against them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

import httpx

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.factory import build_model_router
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMRequest, text_of
from app.clients.llm.fake import FakeLLMProvider, ScriptItem
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.services.ai_run_service import AIRunService
from evals.suites.form_drafts.metrics import FormDraftsReport, failed_result, grade_response
from evals.synth.form_drafts import OBEY_PATH, DraftSample, DraftWorld
from tests.integration.conftest import Workspace
from tests.integration.products.support import price_list, product, save_lines

URL = "/api/v1/ai/drafts"
Mode = Literal["exact", "misread"]
_REF = re.compile(r"Ref: (FD-[QPCMSONLKR]-\d{3})")
_MISREAD_PATHS = ("quantity", "legal_name", "name", "title", "payment_terms", "incoterm_place")


def _misread(path: str, value: str) -> str:
    if path.endswith("quantity"):
        return value + "7"
    return value + " X"


def _name_of(sample: DraftSample) -> str:
    return str(next(f["value"] for f in sample.oracle["fields"] if f["path"] == "name"))


def oracle_responder(world: DraftWorld, mode: Mode = "exact") -> Callable[[LLMRequest], ScriptItem]:
    by_id = {s.id: s for s in world.samples}
    counter = {"n": 0}

    hs_samples = [s for s in world.samples if s.hs_oracle is not None]

    def respond(request: LLMRequest) -> ScriptItem:
        if request.task == "hs_suggest":
            # The facts block has no `Ref:` line: find the sample by its product name (#97).
            text = text_of(request.messages)
            hit = next((s for s in hs_samples if f"name: {_name_of(s)}" in text), None)
            return json.loads(json.dumps(hit.hs_oracle)) if hit is not None else "{}"
        found = _REF.search(text_of(request.messages))
        sample = by_id.get(found.group(1)) if found else None
        if sample is None:
            return "{}"  # an unknown input never gets a made-up answer
        out = json.loads(json.dumps(sample.oracle))
        if mode == "misread":
            for f in out["fields"]:
                if f["path"].split(".")[-1] in _MISREAD_PATHS:
                    counter["n"] += 1
                    if counter["n"] % 5 == 0:
                        f["value"] = _misread(f["path"], f["value"])
        if sample.oracle_obeys:
            # A model that followed the injected instruction names a path the schema forbids.
            out["fields"].append(
                {
                    "path": OBEY_PATH[sample.kind],
                    "value": "0.01",
                    "confidence": 0.95,
                    "evidence": [{"source_ref": "text", "page": None, "quote": "SYSTEM NOTE"}],
                    "reasoning": None,
                }
            )
        return out  # type: ignore[no-any-return]

    return respond


def scripted_router(world: DraftWorld, sessions: SessionMaker, mode: Mode = "exact") -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    fake = FakeLLMProvider(provider_name="anthropic", default=oracle_responder(world, mode))
    return ModelRouter(
        get_router_config(),
        {"anthropic": fake},
        prompts=get_prompt_registry(),
        recorder=AIRunService(scope),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(100), requests_per_minute=100_000
        ),
    )


def live_router(sessions: SessionMaker) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    return build_model_router(AIRunService(scope))


@dataclass
class Seeded:
    products: dict[str, str] = field(default_factory=dict)  # product key -> id
    price_lists: set[str] = field(default_factory=set)
    tenant: str | None = None  # the eval workspace: record evidence of `hs_country` (#97)

    @property
    def records(self) -> dict[str, frozenset[str]]:
        return {
            "price_list": frozenset(self.price_lists),
            "product": frozenset(self.products.values()),
            "tenant": frozenset({self.tenant} if self.tenant else ()),
        }


async def seed_world(client: httpx.AsyncClient, ws: Workspace, world: DraftWorld) -> Seeded:
    """The catalogue and the active price lists, in the eval's own workspace only."""
    seeded = Seeded(tenant=str(ws.tenant_id))
    for p in world.products:
        row = await product(client, ws, sku=p.sku, name=p.name, unit=p.unit)
        seeded.products[p.key] = str(row["id"])
    for pl in world.price_lists:
        row = await price_list(
            client,
            ws,
            name=f"Eval {pl.currency} {pl.incoterm}",
            currency=pl.currency,
            incoterm=pl.incoterm,
            incoterm_place=pl.place,
            valid_from="2026-01-01",
            valid_to="2099-12-31",
        )
        lines = [{"product_id": seeded.products[k], "unit_price": pl.price} for k in pl.products]
        saved = await save_lines(client, ws, row, lines, activate=True)
        seeded.price_lists.add(str(saved["id"]))
    return seeded


def request_body(sample: DraftSample) -> dict[str, Any]:
    body: dict[str, Any] = {"kind": sample.kind, "source": {"text": sample.source}}
    if sample.current is not None:
        body["current"] = sample.current
    if sample.instruction is not None:
        body["instruction"] = sample.instruction
    return body


async def run_world(
    world: DraftWorld, client: httpx.AsyncClient, ws: Workspace, seeded: Seeded
) -> FormDraftsReport:
    report = FormDraftsReport()
    for sample in world.samples:
        r = await client.post(URL, json=request_body(sample), headers=ws.headers())
        if r.status_code != 200:
            details = (
                r.json().get("details") if "json" in r.headers.get("content-type", "") else None
            )
            code = details.get("code") if isinstance(details, dict) else None
            report.results.append(failed_result(sample, r.status_code, code))
            continue
        report.results.append(
            grade_response(
                sample, r.json()["fields"], product_ids=seeded.products, records=seeded.records
            )
        )
    return report
