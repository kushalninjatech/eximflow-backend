"""`POST /letters-of-credit/{id}/clause-review` (#200) on the real database with a fake model:
findings with verbatim quotes become open `ai_suggestions` on the LC, a paraphrased quote is
dropped, a re-run supersedes, the scrutiny checklist is unchanged, AI off answers 409 without a
model call, permissions and tenant isolation. Synthetic data only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.prompts.registry import get_prompt_registry
from app.ai.router.budget import BudgetGuard
from app.ai.router.router import ModelRouter
from app.api.deps import get_model_router
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.core.config import get_settings
from app.core.constants import ActorType, ModelTier, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_suggestion import AISuggestion
from app.repositories.ai_run import ai_run_repositories
from app.services.ai_run_service import AIRunService
from tests.ai.conftest import config, task
from tests.integration.buying.support import import_po, masters
from tests.integration.conftest import Workspace
from tests.integration.rules.helpers import create_lc

URL = "/api/v1/letters-of-credit"
FEATURE = "/api/v1/ai/features/document_check"
SUGGESTIONS = "/api/v1/ai/suggestions"
TASK = "lc_clause_review"


@pytest.fixture
def fake_llm() -> FakeLLMProvider:
    return FakeLLMProvider(provider_name="anthropic")


@pytest.fixture
def app(
    app: FastAPI, fake_llm: FakeLLMProvider, api_sessions: async_sessionmaker[AsyncSession]
) -> FastAPI:
    def scope(ctx: TenantContext) -> Any:
        return ai_run_repositories(ctx, api_sessions)

    router = ModelRouter(
        config(
            lc_clause_review=task(
                tier=ModelTier.FRONTIER,
                output_schema="lc_clause_review.v1",
                feature="document_check",
            )
        ),
        {"anthropic": fake_llm},
        prompts=get_prompt_registry(),
        recorder=AIRunService(scope),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
    )
    app.dependency_overrides[get_model_router] = lambda: router
    return app


@pytest.fixture
def deployment(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def set_env(**env: str) -> None:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()

    yield set_env
    monkeypatch.undo()
    get_settings.cache_clear()


def finding(clause_id: str, quote: str, severity: str = "high") -> dict[str, Any]:
    return {
        "clause_id": clause_id,
        "quote": quote,
        "finding": "Only the applicant can issue this; ask for an amendment.",
        "severity": severity,
        "related_fields": [],
    }


def clause_id_of(lc: dict[str, Any], words: str) -> str:
    for d in lc["documents"]:
        if words in d["raw_clause"]:
            return f"46A.{d['position']}"
    for c in lc["conditions"]:
        if words in c["raw_clause"]:
            return f"47A.{c['position']}"
    raise AssertionError(words)


async def suggestion_rows(ws: Workspace) -> list[AISuggestion]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        return list(
            (await s.execute(select(AISuggestion).order_by(AISuggestion.created_at))).scalars()
        )


async def review(client: httpx.AsyncClient, lc_id: str, headers: dict[str, str]) -> httpx.Response:
    return await client.post(f"{URL}/{lc_id}/clause-review", headers=headers)


async def test_ac2_ac3_findings_are_open_suggestions_and_scrutiny_is_unchanged(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    lc = await create_lc(client, ws)
    scrutiny_before = (await client.get(f"{URL}/{lc['id']}/scrutiny", headers=ws.headers())).json()
    inspection = clause_id_of(lc, "INSPECTION CERTIFICATE ISSUED BY APPLICANT")
    fee = clause_id_of(lc, "DISCREPANCY FEE")
    fake_llm.push(
        TASK,
        {
            "findings": [
                finding(inspection, "INSPECTION CERTIFICATE ISSUED BY APPLICANT"),
                finding(fee, "a fee is taken from the proceeds", "low"),  # not verbatim
            ]
        },
    )
    r = await review(client, lc["id"], ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dropped"] == 1
    assert body["superseded"] == 0
    [kept] = body["findings"]
    assert kept["status"] == "open"
    assert kept["field"] == f"clause:{inspection}"
    assert kept["subject_type"] == "letter_of_credit"
    assert kept["subject_id"] == lc["id"]
    assert kept["evidence"][0]["quote"] == "INSPECTION CERTIFICATE ISSUED BY APPLICANT"
    assert kept["suggested_value"]["severity"] == "high"
    # The scrutiny checklist (the deterministic source of truth) is exactly as before.
    scrutiny_after = (await client.get(f"{URL}/{lc['id']}/scrutiny", headers=ws.headers())).json()
    assert scrutiny_after == scrutiny_before
    # The suggestion is in the person's queue.
    listed = (
        await client.get(
            SUGGESTIONS,
            params={"subject_type": "letter_of_credit", "subject_id": lc["id"]},
            headers=ws.headers(),
        )
    ).json()
    assert [i["id"] for i in listed["items"]] == [kept["id"]]

    # A re-run supersedes the open finding of the first run.
    fake_llm.push(TASK, {"findings": []})
    again = (await review(client, lc["id"], ws.headers())).json()
    assert again["superseded"] == 1
    assert again["findings"] == []
    rows = await suggestion_rows(ws)
    assert [r.status for r in rows] == ["superseded"]


async def test_ac6_ai_off_is_409_without_a_model_call(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider, deployment: Any
) -> None:
    lc = await create_lc(client, ws)

    async def refused() -> None:
        r = await review(client, lc["id"], ws.headers())
        assert r.status_code == 409, r.text
        assert r.json()["details"]["code"] == "ai_feature_disabled"
        assert fake_llm.calls == []
        assert await suggestion_rows(ws) == []

    r = await client.put(FEATURE, json={"enabled": False}, headers=ws.headers())
    assert r.status_code == 200, r.text
    await refused()
    r = await client.put(FEATURE, json={"enabled": True}, headers=ws.headers())
    assert r.status_code == 200, r.text
    deployment(AI_ENABLED="false")
    await refused()
    deployment(AI_ENABLED="true", AI_DOCUMENT_CHECK_ENABLED="false")
    await refused()
    # The manual twin keeps working: the scrutiny checklist.
    deployment(AI_DOCUMENT_CHECK_ENABLED="true", AI_ENABLED="false")
    scrutiny = await client.get(f"{URL}/{lc['id']}/scrutiny", headers=ws.headers())
    assert scrutiny.status_code == 200, scrutiny.text


async def test_permissions_and_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    lc = await create_lc(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await review(client, lc["id"], viewer)
    assert r.status_code == 403, r.text
    r = await review(client, lc["id"], other_ws.headers())
    assert r.status_code == 404, r.text
    r = await review(client, str(uuid.uuid4()), ws.headers())
    assert r.status_code == 404, r.text
    assert fake_llm.calls == []
    async with tenant_session(
        TenantContext(tenant_id=other_ws.tenant_id, actor_type=ActorType.SYSTEM), other_ws.sessions
    ) as s:
        assert (await s.scalar(select(func.count()).select_from(AISuggestion))) == 0


# ---------------------------------------------------------------- import LCs are finance's (ADR 0397 §6)


IMPORT_46A = (
    "+COMMERCIAL INVOICE IN 3 ORIGINALS\n"
    "+INSPECTION CERTIFICATE ISSUED BY APPLICANT'S NOMINATED SURVEYOR ONLY"
)


async def import_lc(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    m = await masters(client, ws)
    po = await import_po(client, ws, m)
    body = {
        "role": "applicant",
        "purchase_order_id": po["id"],
        "expiry_date": "2027-03-31",
        "currency": "USD",
        "amount": "2500",
        "documents_required_text": IMPORT_46A,
    }
    r = await client.post(URL, json=body, headers=ws.headers())
    assert r.status_code == 201, r.text
    lc: dict[str, Any] = r.json()
    return lc


async def test_trade_only_member_cannot_see_or_decide_import_lc_findings(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    lc = await import_lc(client, ws)
    trade_only = await ws.add_member(Role.OPERATIONS)
    # The review of an import LC needs finance (refused before any model call).
    r = await review(client, lc["id"], trade_only)
    assert r.status_code == 403, r.text
    assert fake_llm.calls == []

    fake_llm.push(TASK, {"findings": [finding("46A.2", "APPLICANT'S NOMINATED SURVEYOR ONLY")]})
    r = await review(client, lc["id"], ws.headers())
    assert r.status_code == 200, r.text
    [kept] = r.json()["findings"]

    params = {"subject_type": "letter_of_credit", "subject_id": lc["id"]}
    seen = (await client.get(SUGGESTIONS, params=params, headers=trade_only)).json()
    assert seen["items"] == []
    for verb in ("dismiss", "accept"):
        r = await client.post(f"{SUGGESTIONS}/{kept['id']}/{verb}", json={}, headers=trade_only)
        assert r.status_code == 404, r.text

    finance = await ws.add_member(Role.FINANCE)
    listed = (await client.get(SUGGESTIONS, params=params, headers=finance)).json()
    assert [i["id"] for i in listed["items"]] == [kept["id"]]
    r = await client.post(
        f"{SUGGESTIONS}/{kept['id']}/dismiss", json={"reason": "surveyor agreed"}, headers=finance
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "dismissed"


async def test_export_lc_findings_stay_trade_and_accept_has_no_applier(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    lc = await create_lc(client, ws)
    inspection = clause_id_of(lc, "INSPECTION CERTIFICATE ISSUED BY APPLICANT")
    fake_llm.push(TASK, {"findings": [finding(inspection, "ISSUED BY APPLICANT")]})
    trade_only = await ws.add_member(Role.OPERATIONS)
    r = await review(client, lc["id"], trade_only)
    assert r.status_code == 200, r.text
    [kept] = r.json()["findings"]
    params = {"subject_type": "letter_of_credit", "subject_id": lc["id"]}
    seen = (await client.get(SUGGESTIONS, params=params, headers=trade_only)).json()
    assert [i["id"] for i in seen["items"]] == [kept["id"]]
    # A finding has nothing to write to the LC: accepting it is refused, it stays open.
    r = await client.post(f"{SUGGESTIONS}/{kept['id']}/accept", json={}, headers=trade_only)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "ai_suggestion_no_applier"
    rows = await suggestion_rows(ws)
    assert [row.status for row in rows] == ["open"]
