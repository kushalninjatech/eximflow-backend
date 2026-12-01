"""Memory: the confirmation gate (proposed memories are never used), confirm/reject through the
API and through Approvals, retrieval with citations, consolidation, and Qdrant isolation."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app.clients.embeddings.fake import FakeEmbeddings
from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import Role
from app.core.exceptions import BadRequestError
from app.core.purser_constants import MemoryKind, MemoryScope, MemorySource
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.db.vectors import VectorCollection, VectorRepository
from app.models.approval import Approval
from app.models.memory import MemoryItem
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.memory import MemoryItemRepository
from app.repositories.party import PartyRepository
from app.repositories.product import ProductRepository
from app.schemas.memory import MemoryProposal, MemoryRead, ProvenanceEntry
from app.services.memory_index import MemoryIndex
from app.services.memory_jobs import run_memory_jobs
from app.services.memory_service import MemoryService
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.purser.conftest import DIMS, Demo, ask, current_user, system_ctx
from tests.purser_support import PurserRouter, call, cite, say

FACT = "Busan Textile wants all documents as one combined PDF"


def proposal(party: uuid.UUID, text: str = FACT, **kw: Any) -> MemoryProposal:
    base: dict[str, Any] = {
        "scope": MemoryScope.PARTY,
        "scope_id": party,
        "kind": MemoryKind.PREFERENCE,
        "text": text,
        "source": MemorySource.MANUAL,
        "provenance": [ProvenanceEntry(kind="manual", ref="test", summary="Told us on a call")],
    }
    base.update(kw)
    return MemoryProposal.model_validate(base)


async def propose(
    ws: Workspace, data: MemoryProposal, index: MemoryIndex | None = None
) -> MemoryRead:
    ctx = system_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        return await service(ctx, s, index).propose(data)


def service(ctx: TenantContext, s: Any, index: MemoryIndex | None) -> MemoryService:
    return MemoryService(
        ctx,
        MemoryItemRepository(s),
        PartyRepository(s),
        ProductRepository(s),
        AuditRepository(s),
        EventRepository(s),
        index=index,
    )


async def test_proposed_memories_are_never_used(
    client: httpx.AsyncClient,
    ws: Workspace,
    demo: Demo,
    pr: PurserRouter,
    memory_index: MemoryIndex,
) -> None:
    """M11 acceptance: an unconfirmed memory never reaches the model, retrieval or citations."""
    item = await propose(ws, proposal(demo.busan), memory_index)
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        found = await service(system_ctx(ws), s, memory_index).retrieve("combined PDF", None)
    assert found == []

    pr.script(lambda req: say(f"No preference on record {cite('memory', str(item.id))}."))
    _, msg = await ask(client, ws, "How does Busan Textile want documents?")
    system = pr.planner_calls()[0].request.system
    assert FACT not in system
    assert str(item.id) not in system
    assert msg["citations"] == []
    assert str(item.id) not in msg["content"]

    # Confirmed, it is retrieved, given to the model and citable.
    r = await client.post(
        f"/api/v1/memory/{item.id}/confirm", json={"note": "Yes"}, headers=ws.headers()
    )
    assert r.status_code == 200
    assert r.json()["status"] == "confirmed"
    pr.script(lambda req: say(f"One combined PDF {cite('memory', str(item.id))}."))
    _, msg = await ask(client, ws, "How does Busan Textile want documents? combined PDF")
    assert FACT in pr.planner_calls()[1].request.system
    assert [c["id"] for c in msg["citations"]] == [str(item.id)]
    assert msg["memory_ids"] == [str(item.id)]


async def test_get_party_returns_only_confirmed_facts(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter
) -> None:
    proposed = await propose(ws, proposal(demo.busan, "Proposed: prefers WhatsApp"))
    confirmed = await propose(ws, proposal(demo.busan))
    await client.post(f"/api/v1/memory/{confirmed.id}/confirm", headers=ws.headers())
    pr.script(call(("get_party", {"party_id": str(demo.busan)})), say("ok"))
    await ask(client, ws, "Tell me about Busan Textile")
    sent = pr.planner_calls()[1].request.messages[-1].text
    assert FACT in sent
    assert "prefers WhatsApp" not in sent
    assert str(proposed.id) not in sent


async def test_memory_api_lists_confirms_and_rejects(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo
) -> None:
    a = await propose(ws, proposal(demo.busan))
    b = await propose(ws, proposal(demo.busan, "Prefers documents by courier"))
    listed = (await client.get("/api/v1/memory?status=proposed", headers=ws.headers())).json()
    assert {i["id"] for i in listed["items"]} == {str(a.id), str(b.id)}
    party = (await client.get(f"/api/v1/parties/{demo.busan}/memory", headers=ws.headers())).json()
    assert len(party) == 2
    r = await client.post(
        f"/api/v1/memory/{b.id}/reject", json={"note": "Wrong"}, headers=ws.headers()
    )
    assert r.json()["status"] == "rejected"
    assert r.json()["decision_note"] == "Wrong"
    again = await client.post(f"/api/v1/memory/{b.id}/confirm", headers=ws.headers())
    assert again.status_code == 409
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.post(f"/api/v1/memory/{a.id}/confirm", headers=viewer)).status_code == 403
    assert (
        await client.get(f"/api/v1/memory/{uuid.uuid4()}", headers=ws.headers())
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/parties/{uuid.uuid4()}/memory", headers=ws.headers())
    ).status_code == 404


async def _purser_memory(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter
) -> tuple[str, str]:
    pr.script(
        call(
            (
                "propose_memory",
                {
                    "scope": "party",
                    "scope_id": str(demo.busan),
                    "kind": "preference",
                    "text": FACT,
                    "reason": "They said so",
                },
            )
        ),
        say("I suggested remembering that; it waits for your confirmation."),
    )
    _, msg = await ask(client, ws, "Remember that Busan wants one combined PDF")
    [memory_id] = msg["memory_ids"]
    [approval_id] = msg["approval_ids"]
    return memory_id, approval_id


async def test_approving_the_approval_confirms_the_memory(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter
) -> None:
    memory_id, approval_id = await _purser_memory(client, ws, demo, pr)
    r = await client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    assert r.json()["outbox_item_id"] is None
    mem = (await client.get(f"/api/v1/memory/{memory_id}", headers=ws.headers())).json()
    assert mem["status"] == "confirmed"


async def test_rejecting_the_approval_rejects_the_memory(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter
) -> None:
    memory_id, approval_id = await _purser_memory(client, ws, demo, pr)
    r = await client.post(
        f"/api/v1/approvals/{approval_id}/reject", json={"reason": "No"}, headers=ws.headers()
    )
    assert r.status_code == 200
    mem = (await client.get(f"/api/v1/memory/{memory_id}", headers=ws.headers())).json()
    assert mem["status"] == "rejected"


async def test_confirming_on_parties_settles_the_approval(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter
) -> None:
    memory_id, approval_id = await _purser_memory(client, ws, demo, pr)
    assert (
        await client.post(f"/api/v1/memory/{memory_id}/confirm", headers=ws.headers())
    ).status_code == 200
    a = (await client.get(f"/api/v1/approvals/{approval_id}", headers=ws.headers())).json()
    assert a["status"] == "approved"


async def test_ops_cannot_adopt_a_rule_through_approvals(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, pr: PurserRouter
) -> None:
    pr.script(
        call(
            (
                "propose_rule",
                {
                    "title": "COO for Korea",
                    "document_type": "COO",
                    "destination_countries": ["KR"],
                    "reason": "r",
                },
            )
        ),
        say("Suggested."),
    )
    _, msg = await ask(client, ws, "Always require a CoO for Korea")
    [approval_id] = msg["approval_ids"]
    ops = await ws.add_member(Role.OPS)
    r = await client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=ops)
    assert r.status_code == 403
    r = await client.post(
        f"/api/v1/approvals/{approval_id}/reject", json={"reason": "no"}, headers=ws.headers()
    )
    assert r.status_code == 200
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        approval = await s.get(Approval, uuid.UUID(approval_id))
        assert approval is not None
        assert approval.outbox_item_id is None


async def test_consolidation_merges_expires_and_flags_contradictions(
    ws: Workspace, demo: Demo, memory_index: MemoryIndex
) -> None:
    ctx = system_ctx(ws)
    owner = await current_user(ws)
    keep = await propose(ws, proposal(demo.busan))
    dup = await propose(ws, proposal(demo.busan, FACT.upper() + "!"))
    stale = await propose(ws, proposal(demo.busan, "Prefers sea waybills"))
    notify_a = await propose(
        ws,
        proposal(
            demo.broker, "Notify party is Shah", structured={"field": "notify", "value": "Shah"}
        ),
    )
    notify_b = await propose(
        ws,
        proposal(
            demo.broker,
            "Notify party is Coastal",
            structured={"field": "notify", "value": "Coastal"},
        ),
    )
    expiring = await propose(
        ws, proposal(demo.broker, "Uses the old address", valid_to=clock.now() + timedelta(days=1))
    )
    async with tenant_session(ctx, ws.sessions) as s:
        svc = service(ctx, s, memory_index)
        for m in (keep, notify_a, notify_b, expiring):
            await svc.confirm(m.id, owner)
        await s.execute(
            update(MemoryItem)
            .where(MemoryItem.id == stale.id)
            .values(created_at=clock.now() - timedelta(days=120))
        )
        await s.execute(
            update(MemoryItem)
            .where(MemoryItem.id == expiring.id)
            .values(valid_to=clock.now() - timedelta(minutes=1))
        )
    async with tenant_session(ctx, ws.sessions) as s:
        report = await service(ctx, s, memory_index).consolidate()
    assert (report.merged, report.expired, report.contradictions) == (1, 2, 1)
    async with tenant_session(ctx, ws.sessions) as s:
        rows = {m.id: m for m in (await s.execute(select(MemoryItem))).scalars()}
    assert rows[dup.id].status == "expired"
    assert rows[dup.id].merged_into_id == keep.id
    assert len(rows[keep.id].provenance) == 1  # same provenance ref merged once
    assert rows[stale.id].status == "expired"
    assert rows[expiring.id].status == "expired"
    assert rows[notify_a.id].needs_review
    assert rows[notify_a.id].conflicts_with_ids == [notify_b.id]
    async with tenant_session(ctx, ws.sessions) as s:
        again = await service(ctx, s, memory_index).consolidate()
    assert (again.merged, again.expired, again.contradictions) == (0, 0, 0)


async def test_confirmed_memories_are_indexed_and_retrieved_by_meaning(
    ws: Workspace, demo: Demo, memory_index: MemoryIndex
) -> None:
    ctx = system_ctx(ws)
    owner = await current_user(ws)
    a = await propose(ws, proposal(demo.busan))
    b = await propose(ws, proposal(demo.forwarder, "BlueWave needs the VGM by email before noon"))
    async with tenant_session(ctx, ws.sessions) as s:
        svc = service(ctx, s, memory_index)
        await svc.confirm(a.id, owner)
        await svc.confirm(b.id, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        found = await service(ctx, s, memory_index).retrieve("VGM email noon", None, limit=1)
        scoped = await service(ctx, s, memory_index).retrieve(
            "documents", [("party", demo.busan, None)]
        )
        rows = list((await s.execute(select(MemoryItem.indexed_at))).scalars())
    assert [m.id for m in found] == [b.id]
    assert [m.id for m in scoped] == [a.id]
    assert all(r is not None for r in rows)


async def test_memory_off_confirms_by_hand_without_embedding_then_catches_up(
    client: httpx.AsyncClient, ws: Workspace, demo: Demo, memory_index: MemoryIndex, qdrant: Any
) -> None:
    """ADR 0080: with Memory and learning off a person still confirms a fact (the manual twin),
    but it is not sent to the embedding model; the nightly job indexes it once the feature is on."""
    item = await propose(ws, proposal(demo.busan))
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.MEMORY)
    r = await client.post(f"/api/v1/memory/{item.id}/confirm", headers=ws.headers())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        assert (await s.get(MemoryItem, item.id)).indexed_at is None  # type: ignore[union-attr]
    repo = VectorRepository(qdrant)
    assert await repo.count(system_ctx(ws), VectorCollection.MEMORIES) == 0
    assert (await run_memory_jobs(ws.sessions, ws.tenant_id, index=memory_index)).skipped

    on = await client.put(
        "/api/v1/ai/features/memory", json={"enabled": True}, headers=ws.headers()
    )
    assert on.status_code == 200, on.text
    report = await run_memory_jobs(ws.sessions, ws.tenant_id, index=memory_index)
    assert report.consolidation.reindexed == 1
    assert await repo.count(system_ctx(ws), VectorCollection.MEMORIES) == 1


async def test_memories_in_qdrant_are_isolated_per_tenant(
    make_workspace: WorkspaceFactory,
    client: httpx.AsyncClient,
    memory_index: MemoryIndex,
    qdrant: Any,
) -> None:
    from tests.integration.purser.conftest import seed_demo

    a, b = await make_workspace(), await make_workspace()
    da, db = await seed_demo(client, a), await seed_demo(client, b)
    for ws, d in ((a, da), (b, db)):
        item = await propose(ws, proposal(d.busan), memory_index)
        owner = await current_user(ws)
        async with tenant_session(system_ctx(ws), ws.sessions) as s:
            await service(system_ctx(ws), s, memory_index).confirm(item.id, owner)
    repo = VectorRepository(qdrant)
    emb = FakeEmbeddings(dimensions=DIMS)
    hits_a = await repo.search(
        system_ctx(a), VectorCollection.MEMORIES, dense=emb.vector(FACT), limit=50
    )
    async with tenant_session(system_ctx(b), b.sessions) as s:
        ids_b = set((await s.execute(select(MemoryItem.id))).scalars())
    assert hits_a
    assert not ({h.id for h in hits_a} & ids_b)
    assert all(h.payload["tenant_id"] == str(a.tenant_id) for h in hits_a)


async def test_retrieval_falls_back_to_postgres_without_an_index(ws: Workspace, demo: Demo) -> None:
    ctx = system_ctx(ws)
    owner = await current_user(ws)
    item = await propose(ws, proposal(demo.busan))
    proposed_only = await propose(ws, proposal(demo.busan, "Not yet confirmed fact here"))
    async with tenant_session(ctx, ws.sessions) as s:
        await service(ctx, s, None).confirm(item.id, owner)
        found = await service(ctx, s, None).retrieve("anything", None)
    assert [m.id for m in found] == [item.id]
    assert proposed_only.id not in {m.id for m in found}


async def test_unknown_scope_targets_are_refused(ws: Workspace) -> None:
    with pytest.raises(BadRequestError):
        await propose(ws, proposal(uuid.uuid4()))
