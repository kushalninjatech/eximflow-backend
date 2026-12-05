"""`POST /ai/read-swift` (#56): an LC or amendment read from a PDF or scan into SWIFT text, on the
fake model, with `ai_runs` in the database. Nothing but the run, its calls and the meter event is
written; the paste-MT700 create still works with the feature off."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.lc_swift import LcSwiftReader
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.router import ModelRouter
from app.api.deps import get_document_renderer as renderer_dep
from app.api.deps import (
    get_lc_read_ocr,
    get_lc_swift_reader,
    get_upload_scanner,
)
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.fake import FakeLLMProvider
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.ocr.fake import FakeOcr
from app.clients.rendering.pdfium import PdfiumRenderer
from app.clients.scanning.fake import MARKER, FakeScanner
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.ai_run import AIRun, LLMCall
from app.models.ai_usage import AIUsageEvent
from app.models.document import Document
from app.models.letter_of_credit import LetterOfCredit
from app.repositories.ai_run import ai_run_repositories
from app.rules.lc.mt700 import parse_mt700
from app.services.ai_run_service import AIRunService
from evals.suites.extraction.lc_swift_cases import HANSA
from tests.ai.conftest import config, task
from tests.integration.conftest import Workspace
from tests.rules.samples import MT700_MINIMAL
from tests.synthetic_documents import image, pdf

pytestmark = pytest.mark.asyncio

API = "/api/v1"
URL = f"{API}/ai/read-swift"
FEATURE = f"{API}/ai/features/document_reading"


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
        config(lc_swift_read=task(output_schema="swift_text.v1", feature="document_reading")),
        {"anthropic": fake_llm},
        prompts=get_prompt_registry(),
        recorder=AIRunService(scope),
        budget=BudgetGuard(
            MemoryBudgetStore(),
            daily_budget_usd=Decimal("10"),
            requests_per_minute=1000,
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
    )
    app.dependency_overrides[get_lc_swift_reader] = lambda: LcSwiftReader(router)
    app.dependency_overrides[renderer_dep] = lambda: PdfiumRenderer()
    app.dependency_overrides[get_lc_read_ocr] = lambda: FakeOcr()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    return app


def upload(data: bytes, kind: str = "mt700", name: str = "lc_hansa.pdf") -> dict[str, Any]:
    return {"files": {"file": (name, data, "application/pdf")}, "data": {"kind": kind}}


async def counts(ws: Workspace) -> dict[str, int]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    out: dict[str, int] = {}
    async with tenant_session(ctx, ws.sessions) as session:
        for model in (Document, LetterOfCredit, AIRun, LLMCall, AIUsageEvent):
            n = await session.scalar(select(func.count()).select_from(model))
            out[model.__tablename__] = int(n or 0)
    return out


async def test_ac1_ac4_reads_and_persists_nothing_else(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    fake_llm.push("lc_swift_read", HANSA.reading())
    before = await counts(ws)
    r = await client.post(URL, headers=ws.headers(), **upload(HANSA.pdf()))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["parsed_ok"] is True
    assert body["message_type"] == "MT700"
    assert body["unsure"] == []
    assert parse_mt700(body["text"]).lc_number == HANSA.lc_number
    assert {e["tag"] for e in body["evidence"]} >= {"20", "31D", "32B"}
    after = await counts(ws)
    assert after["documents"] == before["documents"] == 0
    assert after["letters_of_credit"] == before["letters_of_credit"] == 0
    assert after["ai_runs"] == before["ai_runs"] + 1
    assert after["llm_calls"] >= before["llm_calls"] + 1
    assert after["ai_usage_events"] == before["ai_usage_events"] + 1  # pages read, once
    # Tenant isolation: the run belongs to this workspace only.
    assert await counts(other_ws) == {k: 0 for k in after}


async def test_ac5_off_and_shadow_make_no_model_call_and_paste_still_works(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    fake_llm.push("lc_swift_read", HANSA.reading())
    for body in ({"enabled": False}, {"mode": "shadow"}):
        r = await client.put(FEATURE, json=body, headers=ws.headers())
        assert r.status_code == 200, r.text
        denied = await client.post(URL, headers=ws.headers(), **upload(HANSA.pdf()))
        assert denied.status_code == 409
        assert denied.json()["details"]["code"] == "ai_feature_disabled"
    assert fake_llm.calls == []
    created = await client.post(
        f"{API}/letters-of-credit", json={"mt700": MT700_MINIMAL}, headers=ws.headers()
    )
    assert created.status_code == 201, created.text


async def test_ac7_errors_permission_tenant(
    client: httpx.AsyncClient, ws: Workspace, fake_llm: FakeLLMProvider
) -> None:
    h = ws.headers()
    too_big = await client.post(URL, headers=h, **upload(b"%PDF-" + b"0" * (10 * 2**20)))
    assert too_big.status_code == 413
    not_a_pdf = await client.post(URL, headers=h, **upload(b"PK\x03\x04 zip", name="lc.zip"))
    assert not_a_pdf.status_code == 415
    no_text = await client.post(URL, headers=h, **upload(pdf([[]])))
    assert no_text.status_code == 422
    scan = await client.post(URL, headers=h, **upload(image()))
    assert scan.status_code == 422  # OCR finds nothing
    blocked = await client.post(URL, headers=h, **upload(b"%PDF-1.7 " + MARKER))
    assert blocked.status_code == 422
    bad_kind = await client.post(URL, headers=h, **upload(HANSA.pdf(), kind="mt103"))
    assert bad_kind.status_code == 422
    assert fake_llm.calls == []
    for role in (Role.VIEWER, Role.FINANCE):
        member = await ws.add_member(role)
        denied = await client.post(URL, headers=member, **upload(HANSA.pdf()))
        assert denied.status_code == 403
    assert (await client.post(URL, **upload(HANSA.pdf()))).status_code in (401, 403)
    assert fake_llm.calls == []
