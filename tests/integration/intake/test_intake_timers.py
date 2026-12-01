"""Commitment checks and product indexing through the real timer dispatcher, frozen clock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.approval_constants import ActionType, ApprovalStatus, AutomationKey
from app.core.compose_constants import FollowUpKind, FollowUpStatus
from app.core.intake_constants import (
    COMMITMENT_CHECK_TIMER,
    PRODUCT_INDEX_TIMER,
    CommitmentStatus,
)
from app.db.session import tenant_session
from app.db.vectors import VectorCollection, VectorRepository
from app.models.follow_up import FollowUp
from app.models.message import MessageThread
from app.models.outbox import Timer
from app.services.approval_service import ApprovalSettings
from app.services.intake_timers import make_commitment_check, make_product_index
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import TimerHandlerRegistry
from tests.ai_switches import turn_off
from tests.intake_fixtures import classification
from tests.integration.conftest import Workspace
from tests.integration.intake.support import PDF, Env, make_env

PROMISE = "Noted. We will send the revised BL draft for booking 8812345 by 6 pm today."
SENT = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)  # 11:30 in Kolkata


def promise_reply() -> dict[str, object]:
    return classification(
        intent="commitment",
        evidence=["We will send the revised BL draft"],
        commitment={
            "promise": "send the revised BL draft",
            "due_text": "by 6 pm today",
            "due_local": None,
            "involves_document": True,
            "evidence": "We will send the revised BL draft",
        },
    )


def registry(env: Env) -> TimerHandlerRegistry:
    reg = TimerHandlerRegistry()
    reg.register(COMMITMENT_CHECK_TIMER, make_commitment_check(ApprovalSettings))
    reg.register(PRODUCT_INDEX_TIMER, make_product_index(env.products))
    return reg


async def promised(env: Env) -> datetime:
    env.harness.a.push("intake_classify", promise_reply())
    await env.run(PROMISE, sent_at=SENT)
    (commitment,) = await env.commitments()
    return commitment.check_at


async def test_nothing_fires_before_the_check_time(ws: Workspace) -> None:
    env = await make_env(ws)
    check_at = await promised(env)
    service = TimerDispatchService(ws.sessions, registry(env))
    with clock.frozen_at(check_at - timedelta(minutes=1)):
        report = await service.fire_due(env.ctx, now=clock.now())
    assert report.fired == 0
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.OPEN.value


async def test_missed_promise_drafts_a_follow_up_for_approval(ws: Workspace) -> None:
    env = await make_env(ws)
    check_at = await promised(env)
    service = TimerDispatchService(ws.sessions, registry(env))
    with clock.frozen_at(check_at):
        report = await service.fire_due(env.ctx, now=clock.now())
    assert report.fired == 1
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.FOLLOW_UP_PROPOSED.value
    (approval,) = await env.approvals()
    assert approval.id == commitment.approval_id
    assert approval.automation == AutomationKey.FOLLOW_UPS.value
    assert approval.action_type == ActionType.SEND_REMINDER.value
    assert approval.status == ApprovalStatus.PENDING.value
    assert approval.recipient_party_id == env.seeded.parties["bluewave"]
    assert "2026-11-30 18:00" in approval.payload["body"]  # rendered in the recipient's zone
    assert "revised BL draft" not in approval.payload["body"]  # nothing pasted from the message
    # Follow-ups owns the chase (ADR 0063): one commitment follow-up linked to the promise.
    async with tenant_session(env.ctx, ws.sessions) as s:
        (fu,) = (await s.execute(select(FollowUp))).scalars().all()
    assert fu.kind == FollowUpKind.COMMITMENT.value
    assert fu.subject_id == commitment.id
    assert fu.last_approval_id == approval.id
    assert fu.steps_taken == 1
    # Idempotent: firing again changes nothing.
    with clock.frozen_at(check_at + timedelta(hours=1)):
        again = await service.fire_due(env.ctx, now=clock.now())
    assert again.fired == 0
    assert len(await env.approvals()) == 1


async def test_promise_kept_before_the_check_is_fulfilled(ws: Workspace) -> None:
    env = await make_env(ws)
    check_at = await promised(env)
    async with tenant_session(env.ctx, ws.sessions) as s:
        thread = (await s.execute(select(MessageThread))).scalar_one()
    # The file arrives (not yet analysed by intake): the check itself sees it.
    await env.ingest(
        "Revised draft attached.",
        thread=thread.external_thread_id,
        attachments=(("BL.pdf", "application/pdf", PDF),),
        sent_at=SENT + timedelta(hours=2),
    )
    with clock.frozen_at(check_at):
        await TimerDispatchService(ws.sessions, registry(env)).fire_due(env.ctx, now=clock.now())
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.FULFILLED.value
    assert await env.approvals() == []


async def test_a_reply_without_the_file_does_not_fulfil_a_document_promise(
    ws: Workspace,
) -> None:
    env = await make_env(ws)
    check_at = await promised(env)
    async with tenant_session(env.ctx, ws.sessions) as s:
        thread = (await s.execute(select(MessageThread))).scalar_one()
    await env.ingest("Working on it.", thread=thread.external_thread_id, sent_at=SENT)
    with clock.frozen_at(check_at):
        await TimerDispatchService(ws.sessions, registry(env)).fire_due(env.ctx, now=clock.now())
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.FOLLOW_UP_PROPOSED.value


async def test_file_arriving_after_the_chase_started_ends_the_follow_up(ws: Workspace) -> None:
    env = await make_env(ws)
    check_at = await promised(env)
    with clock.frozen_at(check_at):
        await TimerDispatchService(ws.sessions, registry(env)).fire_due(env.ctx, now=clock.now())
    async with tenant_session(env.ctx, ws.sessions) as s:
        thread = (await s.execute(select(MessageThread))).scalar_one()
    env.harness.a.push("intake_classify", classification(intent="bl_draft"))
    await env.run(
        "Revised draft attached.",
        thread=thread.external_thread_id,
        attachments=(("BL.pdf", "application/pdf", PDF),),
        sent_at=SENT + timedelta(hours=14),
    )
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.FULFILLED.value
    async with tenant_session(env.ctx, ws.sessions) as s:
        (fu,) = (await s.execute(select(FollowUp))).scalars().all()
    assert fu.status == FollowUpStatus.RESOLVED.value


async def test_held_conversation_is_only_marked_overdue(ws: Workspace) -> None:
    env = await make_env(ws)
    check_at = await promised(env)
    async with tenant_session(env.ctx, ws.sessions) as s:
        thread = (await s.execute(select(MessageThread))).scalar_one()
        thread.held = True
        thread.hold_reason = "bank_detail_change"
    with clock.frozen_at(check_at):
        await TimerDispatchService(ws.sessions, registry(env)).fire_due(env.ctx, now=clock.now())
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.OVERDUE.value
    assert await env.approvals() == []


async def test_follow_ups_off_marks_a_missed_promise_overdue_without_a_chase(
    ws: Workspace,
) -> None:
    """ADR 0080: with Follow-ups off the commitment is only marked overdue for a person to see;
    nothing is drafted and no follow-up starts."""
    env = await make_env(ws)
    check_at = await promised(env)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.FOLLOW_UPS)
    with clock.frozen_at(check_at):
        report = await TimerDispatchService(ws.sessions, registry(env)).fire_due(
            env.ctx, now=clock.now()
        )
    assert report.fired == 1
    (commitment,) = await env.commitments()
    assert commitment.status == CommitmentStatus.OVERDUE.value
    assert await env.approvals() == []
    async with tenant_session(env.ctx, ws.sessions) as s:
        assert (await s.execute(select(FollowUp))).scalars().all() == []


async def test_smart_inbox_off_leaves_products_unindexed(
    ws: Workspace, client: httpx.AsyncClient
) -> None:
    """ADR 0080: the product index serves Smart inbox only; while it is off nothing is embedded
    (catch up later with scripts/rebuild_vectors.py)."""
    env = await make_env(ws)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.SMART_INBOX)
    r = await client.post(
        "/api/v1/products",
        json={
            "sku": "TOL-98",
            "name": "Toluene technical grade",
            "category": "chemicals",
            "unit": "KGM",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    report = await TimerDispatchService(ws.sessions, registry(env)).fire_due(
        env.ctx, now=clock.now()
    )
    assert report.fired == 1  # the timer is consumed, not left to retry
    assert await VectorRepository(env.vectors).count(env.ctx, VectorCollection.PRODUCTS) == 0


async def test_products_are_indexed_on_create_and_removed_on_delete(
    ws: Workspace, client: httpx.AsyncClient
) -> None:
    env = await make_env(ws)
    r = await client.post(
        "/api/v1/products",
        json={
            "sku": "TOL-99",
            "name": "Toluene industrial grade",
            "category": "chemicals",
            "unit": "KGM",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    product_id = r.json()["id"]
    async with tenant_session(env.ctx, ws.sessions) as s:
        timers = list(
            (await s.execute(select(Timer).where(Timer.kind == PRODUCT_INDEX_TIMER))).scalars()
        )
    assert [str(t.subject_id) for t in timers] == [product_id]
    service = TimerDispatchService(ws.sessions, registry(env))
    report = await service.fire_due(env.ctx, now=clock.now())
    assert report.fired == 1
    hits = await env.products().search(env.ctx, "Toluene industrial grade")
    assert [str(h.product_id) for h in hits] == [product_id]
    assert hits[0].score > 0.6

    r = await client.delete(
        f"/api/v1/products/{product_id}", headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert r.status_code == 204, r.text
    await service.fire_due(env.ctx, now=clock.now())
    assert await env.products().search(env.ctx, "Toluene industrial grade") == []
    assert await VectorRepository(env.vectors).count(env.ctx, VectorCollection.PRODUCTS) == 0
