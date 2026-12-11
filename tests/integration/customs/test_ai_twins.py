"""AI twins for customs documents (#200, AC1) on the real database: the registry Document reading
loads (migration 0324's rows, with their packs) reads the broker's draft declaration, the bill of
entry and the bank's discrepancy notice with verbatim evidence, IN and EU/AE documents alike."""

from __future__ import annotations

import uuid

import pytest

from app.ai.graphs.extraction import ExtractionGraph, ExtractionState
from app.clients.llm.fake import FakeLLMProvider
from app.core.constants import ActorType
from app.core.extraction_constants import ExtractionStatus
from app.core.tenancy import TenantContext
from app.repositories.document import document_scope
from app.services.extraction_service import load_registry, readers_for
from evals.suites.extraction.runner import build_router
from tests.ai.extraction_support import FAMILIES, Page, Ports, reading
from tests.ai.test_ai_twins_customs_lc import CASES, TWIN_TYPES
from tests.integration.conftest import Workspace


async def test_the_registry_holds_the_twin_types_with_their_packs(ws: Workspace) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with document_scope(ws.sessions)(ctx) as repos:
        registry = await load_registry(repos)
        rows = {t.code: t for t in await repos.types.list_active()}
    for code in ("CUSTOMS_DRAFT_IN", "CUSTOMS_DRAFT_EU", "BOE_IN", "BOE_AE", "BANK_DISCREPANCY"):
        assert rows[code].pack_code == TWIN_TYPES[code][0]
        assert tuple(registry.types[code].expected_fields) == TWIN_TYPES[code][1]
        assert [f.key for f in registry.fields_for(code)] == list(TWIN_TYPES[code][1])


@pytest.mark.parametrize(("case", "code", "lines", "fields"), CASES, ids=[c[0] for c in CASES])
async def test_ac1_reads_with_the_database_registry(
    ws: Workspace,
    case: str,
    code: str,
    lines: list[str],
    fields: list[tuple[str, str, str]],
) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.AI)
    async with document_scope(ws.sessions)(ctx) as repos:
        registry = await load_registry(repos)
    providers = {f: FakeLLMProvider(provider_name=f) for f in FAMILIES}
    providers["anthropic"].push("document_fields", reading(fields))
    providers["openai"].push("document_fields_second_opinion", reading(fields))
    router, _ = build_router(providers)
    ports = Ports([Page(list(lines))], declared=code)
    graph = ExtractionGraph(ctx, ports, readers_for(router), registry, ocr=None)
    state = await graph.run(ExtractionState(run_id=uuid.uuid4(), document_id=uuid.uuid4()))
    assert state.status is ExtractionStatus.SUCCEEDED, (case, state.reason)
    assert {f.key for f in state.fields} == {k for k, _, _ in fields}
    assert all(f.evidence_found and f.evidence_aligned for f in state.fields), case
    assert all(i.auto_accept_threshold is None for i in ports.written)
