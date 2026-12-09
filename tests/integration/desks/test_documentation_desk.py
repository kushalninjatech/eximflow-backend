"""The Documentation desk on the real database (#80, ADR 0456 "Documentation desk (#80)"): a BL
draft correction to the forwarder, the LC presentation window, the handoff to Collections, AI off,
tenant isolation and permissions."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.desks.base import CaseRef
from app.ai.desks.documentation import DocumentationDesk
from app.ai.desks.documentation.snapshot import read_snapshot
from app.ai.desks.registry import desks
from app.ai.desks.runtime import DeskRuntime
from app.ai.desks.selection import ModelDeskSelector
from app.ai.prompts.registry import PromptRegistry
from app.ai.router.budget import BudgetGuard
from app.ai.router.health import ProviderHealth
from app.ai.router.router import ModelRouter
from app.api.deps import get_object_storage, get_pdf, get_queue, get_upload_scanner
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMRequest
from app.clients.llm.fake import FakeLLMProvider, FakeReply
from app.clients.llmtrace.fake import RecordingTracer
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.storage.fake import FakeStorage
from app.core.ai_features import AIFeature
from app.core.constants import ModelTier
from app.core.desk_constants import DeskKey, TurnTrigger
from app.core.tenancy import TenantContext
from app.db.session import DbSession, tenant_session
from app.models.approval import Approval
from app.models.audit import DomainEvent
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.desk import DeskRepositories
from app.services.ai_run_service import AIRunService
from app.services.desk_events import install
from tests.ai.conftest import config, task
from tests.desk_support import offered
from tests.integration.conftest import Workspace
from tests.integration.desks.support import case_of, system
from tests.integration.payments.support import customer, invoice, sales_order
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.rules.helpers import create_lc
from tests.integration.shipments.conftest import T0, URL, add_booking, add_line, make_shipment

API = "/api/v1"
TASK = "desk_plan_documentation"
TD = "transport-documents"
CUTOFF = T0 + timedelta(days=6)


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    app.dependency_overrides[get_object_storage] = lambda: FakeStorage()
    app.dependency_overrides[get_queue] = lambda: FakeTaskQueue()
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: HtmlOnlyRenderer()
    return app


@pytest.fixture
def documentation() -> Iterator[DocumentationDesk]:
    """The documentation desk is this deployment's desk; the event hook follows its events."""
    desk = DocumentationDesk()
    with desks.override(desk):
        install(desks)
        yield desk
    install(desks)


@pytest.fixture
def doc_router(
    fake_llm: FakeLLMProvider, api_sessions: async_sessionmaker[AsyncSession]
) -> ModelRouter:
    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, api_sessions)

    recorder = AIRunService(scope)
    cfg = config(
        **{
            TASK: task(
                tier=ModelTier.FAST,
                feature=AIFeature.DOCUMENTATION_DESK.value,
                output_schema="desk_selection.v1",
                temperature=None,
                cost_ceiling_usd=Decimal("0.05"),
            )
        }
    )
    return ModelRouter(
        cfg,
        {fake_llm.name: fake_llm},
        prompts=PromptRegistry(),
        recorder=recorder,
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal("10"), requests_per_minute=1000
        ),
        tracer=RecordingTracer(),
        health=ProviderHealth(failure_threshold=3, open_s=30),
        features=recorder,
    )


@pytest.fixture
def doc_runtime(
    ws: Workspace, documentation: DocumentationDesk, doc_router: ModelRouter
) -> DeskRuntime:
    return DeskRuntime(
        ws.sessions, registry=desks, selector=ModelDeskSelector(doc_router), queue=FakeTaskQueue()
    )


def prefer(text: str) -> Callable[[LLMRequest], FakeReply]:
    """A scripted selector: per item, the candidate whose label has `text`, else the first."""

    def reply(request: LLMRequest) -> FakeReply:
        chosen: dict[str, str] = {}
        for c in offered(request):
            if c["item"] not in chosen or text in c["does"]:
                chosen[c["item"]] = c["id"]
        return FakeReply(
            output={
                "selected": [
                    {"candidate_id": i, "reason_code": "most_urgent"} for i in chosen.values()
                ],
                "note": "Scripted selector.",
            }
        )

    return reply


async def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json() if r.content else None


async def forwarder_with_contact(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    h = ws.headers()
    party = await ok(
        await client.post(
            f"{API}/parties",
            json={
                "legal_name": "BlueWave Logistics",
                "roles": ["freight_forwarder"],
                "country": "IN",
            },
            headers=h,
        ),
        201,
    )
    tag = uuid.uuid4().hex[:6]
    contact = await ok(
        await client.post(
            f"{API}/parties/{party['id']}/contacts",
            json={"name": "Ravi", "email": f"docs.{tag}@example.test", "is_primary": True},
            headers=h,
        ),
        201,
    )
    return str(party["id"]), str(contact["id"])


async def upload(
    client: httpx.AsyncClient, ws: Workspace, sid: str, code: str, replaces: str | None = None
) -> str:
    """Upload a document (`replaces`: as the next version of that one)."""
    tag = f"{code} {uuid.uuid4().hex}".encode()
    data = {"shipment_id": sid, "document_type_code": code}
    if replaces:
        data["replaces_document_id"] = replaces
    r = await client.post(
        f"{API}/documents",
        data=data,
        # Distinct bytes per upload: the same file again is the same document (200, not 201).
        files={"file": (f"{code}.pdf", b"%PDF-1.4\n% synthetic " + tag + b"\n%%EOF")},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def booked(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> str:
    s = await make_shipment(client, ws, **kw)
    sid = str(s["id"])
    await add_line(client, ws, sid)
    await add_booking(client, ws, sid, status="confirmed", doc_cutoff=CUTOFF.isoformat())
    return sid


async def record_bl(
    client: httpx.AsyncClient, ws: Workspace, sid: str, draft: str | None = None
) -> str:
    body: dict[str, Any] = {"number": f"SYNL{uuid.uuid4().hex[:7].upper()}", "originals_count": 3}
    if draft:
        body["draft_document_id"] = draft
    td = await ok(await client.post(f"{URL}/{sid}/{TD}", json=body, headers=ws.headers()), 201)
    return str(td["id"])


async def issue_bl(
    client: httpx.AsyncClient, ws: Workspace, sid: str, td: str, shipped: date
) -> None:
    one = f"{URL}/{sid}/{TD}/{td}"
    await ok(await client.post(f"{one}/approve-draft", headers=ws.headers()))
    await ok(
        await client.post(
            f"{one}/issue",
            json={"issue_date": str(shipped), "on_board_date": str(shipped)},
            headers=ws.headers(),
        )
    )


async def steps(
    client: httpx.AsyncClient, ws: Workspace, sid: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    r = await client.get(
        f"{URL}/{sid}/next-steps", params={"desk": "documentation"}, headers=headers or ws.headers()
    )
    body: dict[str, Any] = await ok(r)
    return body


async def open_case(ws: Workspace, sid: str) -> uuid.UUID:
    case = await case_of(ws, uuid.UUID(sid))
    assert case is not None
    assert case.desk == "documentation"
    return case.id


async def test_ac3_bl_correction_flow(
    client: httpx.AsyncClient,
    ws: Workspace,
    doc_runtime: DeskRuntime,
    fake_llm: FakeLLMProvider,
) -> None:
    fake_llm.push(TASK, prefer("correction"))
    fwd, contact = await forwarder_with_contact(client, ws)
    lc = await create_lc(client, ws)
    sid = await booked(client, ws, forwarder_id=fwd, lc_id=lc["id"])
    case_id = await open_case(ws, sid)
    v1 = await upload(client, ws, sid, "BL_DRAFT")
    td = await record_bl(client, ws, sid, v1)
    # The document check: the draft's HS code differs from our records.
    run = await ok(
        await client.post(
            f"{API}/check-runs",
            json={
                "shipment_id": sid,
                "fields": {
                    "goods.hs_code": {
                        "MASTER": "3907.40",
                        "BL_DRAFT": {"value": "3907.30", "document_id": v1},
                    }
                },
                "documents": ["MASTER", "BL_DRAFT"],
            },
            headers=ws.headers(),
        )
    )
    [finding] = [d for d in run["discrepancies"] if d["subject_source"] == "BL_DRAFT"]
    assert finding["subject_document_id"] == v1

    items = {i["key"]: i for i in (await steps(client, ws, sid))["items"]}
    correction = items["bl_correction_pending:v1"]
    assert correction["deadline"] is not None
    assert correction["waiting_on"] == "forwarder"
    assert "HS code differs" in correction["title"]

    await doc_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    async with tenant_session(system(ws), ws.sessions) as s:
        approvals = list(
            (
                await s.execute(
                    select(Approval).where(
                        Approval.desk_case_id == case_id,
                        Approval.action_type == "request_amendment",
                    )
                )
            ).scalars()
        )
    [approval] = approvals
    assert approval.status == "pending"
    assert approval.automation == "documentation_desk"
    assert approval.recipient_party_id == uuid.UUID(fwd)
    assert [str(c) for c in approval.recipient_contact_ids] == [contact]
    assert "3907.40" in str(approval.payload["body"])
    # The value it corrects was read off the forwarder's draft: a person always approves it.
    assert "untrusted_context" in approval.risk_flags
    shown = {i["key"]: i for i in (await steps(client, ws, sid))["items"]}
    assert shown["bl_correction_pending:v1"]["approval_id"] == str(approval.id)

    # BL v2 recorded as a draft: v1's finding no longer applies; v2 is to check.
    v2 = await upload(client, ws, sid, "BL_DRAFT", replaces=v1)
    await ok(
        await client.patch(
            f"{URL}/{sid}/{TD}/{td}", json={"draft_document_id": v2}, headers=ws.headers()
        )
    )
    drafted = {i["key"] for i in (await steps(client, ws, sid))["items"]}
    assert "bl_draft_to_check:v2" in drafted
    assert not any(k.startswith("bl_correction_pending") for k in drafted)
    assert f"consistency_finding_open:{finding['id']}" not in drafted
    # Approved and issued: the presentation window opens.
    shipped = (T0 - timedelta(days=1)).date()
    await issue_bl(client, ws, sid, td, shipped)
    keys = {i["key"]: i for i in (await steps(client, ws, sid))["items"]}
    assert not any(k.startswith("bl_correction_pending") for k in keys)
    assert not any(k.startswith("bl_draft") for k in keys)
    expiry = date.fromisoformat(lc["expiry_date"])
    last = min(shipped + timedelta(days=int(lc["presentation_days"])), expiry)
    window = keys["lc_presentation_window"]
    assert datetime.fromisoformat(window["deadline"]) == datetime.combine(last, time(0), UTC)
    outcome = await doc_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert outcome.status is not None


async def test_ac4_handoff_oldest_invoices_first(
    client: httpx.AsyncClient,
    ws: Workspace,
    doc_runtime: DeskRuntime,
    fake_llm: FakeLLMProvider,
) -> None:
    """Six invoices: the five oldest are handed over first, the sixth on the next turn."""
    fake_llm.push(TASK, *(prefer("Hand invoice") for _ in range(3)))
    cust = await customer(client, ws)
    sid = await booked(client, ws, customer_id=cust)
    invoices = []
    for _ in range(6):
        so = await sales_order(client, ws, cust)
        invoices.append(str((await invoice(client, ws, so["id"], shipment_id=sid))["id"]))
    case_id = await open_case(ws, sid)
    td = await record_bl(client, ws, sid)
    await issue_bl(client, ws, sid, td, T0.date())

    async def handed() -> list[str]:
        async with tenant_session(system(ws), ws.sessions) as s:
            stmt = select(DomainEvent.subject_id).where(DomainEvent.type == "desk.handoff")
            return [str(i) for i in (await s.execute(stmt)).scalars()]

    await doc_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert sorted(await handed()) == sorted(invoices[:5])
    await doc_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert sorted(await handed()) == sorted(invoices)
    await doc_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert len(await handed()) == 6
    async with tenant_session(system(ws), ws.sessions) as s:
        links = await DeskRepositories.on(s).links.for_case(case_id)
    assert {str(link.subject_id) for link in links} >= set(invoices)


async def test_ac4_handoff_to_collections(
    client: httpx.AsyncClient,
    ws: Workspace,
    doc_runtime: DeskRuntime,
    fake_llm: FakeLLMProvider,
) -> None:
    fake_llm.push(TASK, prefer("Hand invoice"), prefer("Hand invoice"))
    cust = await customer(client, ws)
    sid = await booked(client, ws, customer_id=cust)
    invoices = []
    for _ in range(2):
        so = await sales_order(client, ws, cust)
        invoices.append(str((await invoice(client, ws, so["id"], shipment_id=sid))["id"]))
    case_id = await open_case(ws, sid)
    td = await record_bl(client, ws, sid)
    await issue_bl(client, ws, sid, td, T0.date())

    async def handoffs() -> list[DomainEvent]:
        async with tenant_session(system(ws), ws.sessions) as s:
            stmt = select(DomainEvent).where(DomainEvent.type == "desk.handoff")
            return list((await s.execute(stmt)).scalars())

    first = await doc_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    done = [r for r in first.results if str(r["item_key"]).startswith("collections_handoff:")]
    assert sorted(str(r["outcome"]) for r in done) == ["done", "done"]
    events = await handoffs()
    assert sorted(str(e.subject_id) for e in events) == sorted(invoices)
    for e in events:
        assert e.subject_type == "invoice"
        assert e.payload["to_desk"] == "collections"
        assert e.payload["from_desk"] == "documentation"
        assert e.payload["reason"] == "bl_issued"
    # The invoices are linked to the case now, and a second turn hands nothing over again.
    async with tenant_session(system(ws), ws.sessions) as s:
        links = await DeskRepositories.on(s).links.for_case(case_id)
    assert {str(link.subject_id) for link in links} >= set(invoices)
    second = await doc_runtime.run_turn(system(ws), case_id, trigger=TurnTrigger.TIMER)
    assert not any(str(r["item_key"]).startswith("collections_handoff:") for r in second.results)
    assert len(await handoffs()) == 2


async def test_ac5_ai_off(
    client: httpx.AsyncClient,
    ws: Workspace,
    documentation: DocumentationDesk,
    fake_llm: FakeLLMProvider,
) -> None:
    sid = await booked(client, ws)
    case_id = await open_case(ws, sid)
    on = await steps(client, ws, sid)
    assert on["ai_planning"] is True
    assert {i["desk"] for i in on["items"]} == {"documentation"}
    assert any(i["key"] == "bl_draft_awaited" for i in on["items"])

    await ok(
        await client.put(
            f"{API}/ai/features/documentation_desk", json={"enabled": False}, headers=ws.headers()
        )
    )
    other = await booked(client, ws)
    assert await case_of(ws, uuid.UUID(other)) is None
    r = await client.post(f"{API}/desk-cases/{case_id}/wake", headers=ws.headers())
    assert r.status_code == 409, r.text
    details = r.json()["details"]
    assert (details["code"], details["feature"]) == ("ai_feature_disabled", "documentation_desk")
    off = await steps(client, ws, sid)
    assert off["ai_planning"] is False
    assert [(i["key"], i["deadline"]) for i in off["items"]] == [
        (i["key"], i["deadline"]) for i in on["items"]
    ]
    # The checklist is there for a shipment that never had a case.
    assert any(i["key"] == "bl_draft_awaited" for i in (await steps(client, ws, other))["items"])
    assert fake_llm.calls == []
    async with tenant_session(system(ws), ws.sessions) as s:
        assert (await s.execute(select(func.count()).select_from(Approval))).scalar_one() == 0


class _Scope:
    def __init__(self, ctx: TenantContext, session: DbSession) -> None:
        self._ctx = ctx
        self._repos = DeskRepositories.on(session)

    @property
    def ctx(self) -> TenantContext:
        return self._ctx

    def repo[R](self, factory: Callable[[DbSession], R]) -> R:
        return self._repos.repo(factory)


async def test_ac6_other_tenant_404(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    documentation: DocumentationDesk,
) -> None:
    sid = await booked(client, ws)
    r = await client.get(f"{URL}/{sid}/next-steps", headers=other_ws.headers())
    assert r.status_code == 404, r.text
    assert r.json()["details"]["code"] == "not_found"
    # The snapshot on tenant B's transaction sees none of tenant A's rows.
    ref = CaseRef(
        id=uuid.uuid4(),
        tenant_id=other_ws.tenant_id,
        desk=DeskKey.DOCUMENTATION,
        subject_type="shipment",
        subject_id=uuid.UUID(sid),
    )
    async with tenant_session(system(other_ws), other_ws.sessions) as s:
        snapshot = await read_snapshot(_Scope(system(other_ws), s), ref, now=T0)
    assert snapshot.facts == {}
    assert snapshot.versions == ()
    assert documentation.open_items(snapshot, now=T0) == []


async def test_ac7_no_trade_read_403(
    client: httpx.AsyncClient, ws: Workspace, documentation: DocumentationDesk
) -> None:
    sid = await booked(client, ws)
    role = await create_role(client, ws, {"name": "Settings only", "permissions": ["tenant:read"]})
    nobody = await member_with_role(client, ws, role)
    r = await client.get(f"{URL}/{sid}/next-steps", headers=nobody)
    assert r.status_code == 403, r.text
    assert (await steps(client, ws, sid))["items"]
