"""`POST /outbox/{id}/report-wrong` (#30, ADR 0210 §5.3, ADR 0459): a person reports an item that
ran on its own as wrong. The code is stored on its approval; a critical code lowers exactly that
policy to `always_ask` once, with an event, an audit entry and a notice to owners and admins."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.core import clock, copy
from app.core.approval_constants import (
    ApprovalStatus,
    AutonomyLevel,
    RecipientClass,
)
from app.core.config import get_settings
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.approval import Approval, AutonomyPolicy, Feedback
from app.models.audit import AuditLog, DomainEvent
from app.models.notification import Notification
from app.repositories.approval import ApprovalRepositories
from app.schemas.approval import ApproveRequest, ProposalOutcome
from app.schemas.outbox import ReportWrongCreate, ReportWrongRead
from app.services.approval_service import ApprovalService
from tests.integration.approvals.conftest import (
    NOW,
    Recipient,
    actor,
    human_ctx,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
    set_policy,
)
from tests.integration.conftest import Workspace

pytestmark = pytest.mark.usefixtures("frozen")

OUTBOX = "/api/v1/outbox"


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def contacted(ws: Workspace, **kwargs: Any) -> Recipient:
    r = await make_recipient(ws, **kwargs)
    await mark_contacted(ws, r)
    return r


async def automatic(ws: Workspace, r: Recipient) -> ProposalOutcome:
    outcome = await propose(ws, proposal(r))
    assert outcome.outbox_item_id is not None, outcome.route_reason
    return outcome


async def policy(ws: Workspace, cls: RecipientClass) -> AutonomyPolicy:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = (
            await s.execute(select(AutonomyPolicy).where(AutonomyPolicy.recipient_class == cls))
        ).scalar_one()
        return row


async def approval(ws: Workspace, approval_id: uuid.UUID) -> Approval:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        row = await s.get(Approval, approval_id)
        assert row is not None
        return row


async def count(ws: Workspace, model: Any, *where: Any) -> int:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(func.count()).select_from(model).where(*where)
        return int((await s.execute(stmt)).scalar_one())


async def events(ws: Workspace, type_: str) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == type_)
        return list((await s.execute(stmt)).scalars())


async def report(
    client: httpx.AsyncClient,
    ws: Workspace,
    item_id: uuid.UUID | str,
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"{OUTBOX}/{item_id}/report-wrong", json=body, headers=headers or ws.headers()
    )


# ---------------------------------------------------------------- AC1


async def test_ac1_critical_report_demotes_exact_policy_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    admin = await ws.add_member(Role.ADMIN)
    viewer = await ws.add_member(Role.VIEWER)
    forwarder = await contacted(ws)
    supplier = await contacted(ws, roles=("supplier",))
    await set_policy(ws)
    await set_policy(ws, recipient_class=RecipientClass.SUPPLIER)
    outcome = await automatic(ws, forwarder)
    assert outcome.outbox_item_id is not None
    supplier_before = await policy(ws, RecipientClass.SUPPLIER)
    assert (await automatic(ws, supplier)).outbox_item_id is not None

    r = await report(
        client,
        ws,
        outcome.outbox_item_id,
        {"reason_code": "wrong_recipient", "note": "  Sent to the old forwarder  "},
    )
    assert r.status_code == 200, r.text
    forwarder_policy = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert r.json() == {
        "outbox_item_id": str(outcome.outbox_item_id),
        "approval_id": str(outcome.approval.id),
        "reason_code": "wrong_recipient",
        "demoted": True,
        "policy_id": str(forwarder_policy.id),
    }
    # The code is on the approval; its status and decision are unchanged.
    a = await approval(ws, outcome.approval.id)
    assert a.reject_reason_code == "wrong_recipient"
    assert (a.status, a.decided_by, a.reject_reason) == ("approved", None, None)
    # Exactly that policy is lowered.
    assert forwarder_policy.level == AutonomyLevel.ALWAYS_ASK.value
    assert forwarder_policy.demoted_at == NOW
    assert forwarder_policy.demoted_reason == "critical_error"
    supplier_after = await policy(ws, RecipientClass.SUPPLIER)
    assert supplier_after.level == AutonomyLevel.ACT_THEN_TELL.value
    assert supplier_after.version == supplier_before.version
    assert supplier_after.demoted_at is None

    [reported] = await events(ws, "approval.reported_wrong")
    assert reported.subject_id == outcome.approval.id
    assert reported.payload["reason_code"] == "wrong_recipient"
    assert reported.payload["critical"] is True
    assert reported.payload["outbox_item_id"] == str(outcome.outbox_item_id)
    assert reported.payload["line"].startswith("Reported wrong:")
    [demoted] = await events(ws, "automation.demoted")
    assert demoted.subject_type == "autonomy_policy"
    assert demoted.subject_id == forwarder_policy.id
    assert demoted.payload == {
        "policy_id": str(forwarder_policy.id),
        "automation": "follow_ups",
        "action_type": "send_reminder",
        "recipient_class": "regular_forwarder",
        "reason": "critical_error",
        "reason_code": "wrong_recipient",
        "approval_id": str(outcome.approval.id),
        "line": 'Follow-ups: "send a reminder" now always asks first (reported wrong)',
    }
    assert (
        await count(
            ws,
            AuditLog,
            AuditLog.subject_id == forwarder_policy.id,
            AuditLog.summary == demoted.payload["line"],
        )
        == 1
    )
    # One notice per other owner/admin: the admin, not the reporting owner, not the viewer.
    admin_user = await actor(ws, admin)
    viewer_user = await actor(ws, viewer)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        notes = list(
            (
                await s.execute(
                    select(Notification).where(Notification.kind == "automation_demoted")
                )
            ).scalars()
        )
    assert [n.recipient_id for n in notes] == [admin_user.user_id]
    assert notes[0].subject_id == forwarder_policy.id
    assert notes[0].title == "Follow-ups now always asks first"
    assert viewer_user.user_id not in {n.recipient_id for n in notes}
    # The feedback carries the person's note.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        [fb] = list(
            (
                await s.execute(select(Feedback).where(Feedback.subject_id == outcome.approval.id))
            ).scalars()
        )
    assert (fb.kind, fb.reason) == ("thumbs_down", "Sent to the old forwarder")


# ---------------------------------------------------------------- AC2


async def test_ac2_non_critical_and_already_lowered_do_not_demote(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    forwarder = await contacted(ws)
    await set_policy(ws)
    first = await automatic(ws, forwarder)
    second = await automatic(ws, forwarder)
    third = await automatic(ws, forwarder)
    assert first.outbox_item_id is not None
    assert second.outbox_item_id is not None
    assert third.outbox_item_id is not None
    before = await policy(ws, RecipientClass.REGULAR_FORWARDER)

    # Non-critical: stored with a thumbs-down and the note; the level stays.
    r = await report(client, ws, first.outbox_item_id, {"reason_code": "tone", "note": "Too curt"})
    assert r.status_code == 200, r.text
    assert r.json()["demoted"] is False
    assert r.json()["policy_id"] == str(before.id)
    assert (await approval(ws, first.approval.id)).reject_reason_code == "tone"
    after = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert (after.level, after.version, after.demoted_at) == (
        AutonomyLevel.ACT_THEN_TELL.value,
        before.version,
        None,
    )
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        [fb] = list(
            (
                await s.execute(select(Feedback).where(Feedback.subject_id == first.approval.id))
            ).scalars()
        )
    assert (fb.kind, fb.reason) == ("thumbs_down", "Too curt")
    [ev] = await events(ws, "approval.reported_wrong")
    assert ev.payload["critical"] is False
    assert await events(ws, "automation.demoted") == []

    # An undone (cancelled) automatic item can be reported; its reject_reason stays "undone".
    undo = await client.post(f"{OUTBOX}/{second.outbox_item_id}/undo", headers=ws.headers())
    assert undo.status_code == 200, undo.text
    r = await report(client, ws, second.outbox_item_id, {"reason_code": "wrong_fact"})
    assert r.status_code == 200, r.text
    assert r.json()["demoted"] is True
    undone = await approval(ws, second.approval.id)
    assert (undone.status, undone.reject_reason, undone.reject_reason_code) == (
        ApprovalStatus.CANCELLED.value,
        "undone",
        "wrong_fact",
    )

    # A second critical report under the already lowered policy: no second demotion.
    lowered = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    r = await report(client, ws, third.outbox_item_id, {"reason_code": "wrong_record"})
    assert r.status_code == 200, r.text
    assert r.json()["demoted"] is False
    assert len(await events(ws, "automation.demoted")) == 1
    still = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert (still.level, still.version, still.demoted_at) == (
        AutonomyLevel.ALWAYS_ASK.value,
        lowered.version,
        lowered.demoted_at,
    )


# ---------------------------------------------------------------- AC3


async def test_ac3_errors_and_idempotent_replay(client: httpx.AsyncClient, ws: Workspace) -> None:
    forwarder = await contacted(ws)
    # Decided by a person: no policy yet, so it waits; the owner approves it.
    pending = await propose(ws, proposal(forwarder))
    owner = await actor(ws)
    ctx = human_ctx(ws, owner)
    async with tenant_session(ctx, ws.sessions) as s:
        read = await ApprovalService(ctx, ApprovalRepositories.on(s)).approve(
            pending.approval.id, ApproveRequest(), owner
        )
    assert read.outbox_item_id is not None
    r = await report(client, ws, read.outbox_item_id, {"reason_code": "wrong_fact"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "not_automatic"
    assert r.json()["detail"] == copy.APPROVAL_ERRORS["not_automatic"]

    # An outbox item without an approval.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        bare = await ApprovalRepositories.on(s).outbox.enqueue(
            tenant_id=ws.tenant_id,
            kind="message.send",
            payload={"summary": "Synthetic"},
            idempotency_key=f"synthetic:{uuid.uuid4()}",
            now=clock.now(),
        )
        bare_id = bare.id
    r = await report(client, ws, bare_id, {"reason_code": "wrong_fact"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "not_automatic"

    # Unknown item.
    r = await report(client, ws, uuid.uuid4(), {"reason_code": "wrong_fact"})
    assert r.status_code == 404
    assert r.json()["detail"] == copy.APPROVAL_ERRORS["outbox_not_found"]

    # Validation.
    await set_policy(ws)
    outcome = await automatic(ws, forwarder)
    assert outcome.outbox_item_id is not None
    assert (
        await report(client, ws, outcome.outbox_item_id, {"reason_code": "nonsense"})
    ).status_code == 422
    too_long = {"reason_code": "tone", "note": "x" * 2001}
    assert (await report(client, ws, outcome.outbox_item_id, too_long)).status_code == 422
    blank = {"reason_code": "tone", "note": "   "}
    assert (await report(client, ws, outcome.outbox_item_id, blank)).status_code == 422
    extra = {"reason_code": "tone", "surprise": 1}
    assert (await report(client, ws, outcome.outbox_item_id, extra)).status_code == 422

    # Idempotent replay: the first 200 comes back and nothing new is written.
    keyed = {**ws.headers(), "Idempotency-Key": "4f1c-report-1"}
    body = {"reason_code": "wrong_recipient", "note": "Sent to the old forwarder"}
    first = await report(client, ws, outcome.outbox_item_id, body, keyed)
    assert first.status_code == 200, first.text
    assert first.json()["demoted"] is True
    written = (
        len(await events(ws, "approval.reported_wrong")),
        len(await events(ws, "automation.demoted")),
        await count(ws, Feedback, Feedback.subject_id == outcome.approval.id),
    )
    replay = await report(client, ws, outcome.outbox_item_id, body, keyed)
    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert (
        len(await events(ws, "approval.reported_wrong")),
        len(await events(ws, "automation.demoted")),
        await count(ws, Feedback, Feedback.subject_id == outcome.approval.id),
    ) == written

    # Again with a new key: already reported.
    again = await report(
        client, ws, outcome.outbox_item_id, body, {**ws.headers(), "Idempotency-Key": "other"}
    )
    assert again.status_code == 409
    assert again.json()["details"]["code"] == "already_reported"
    assert again.json()["detail"] == copy.APPROVAL_ERRORS["already_reported"]
    assert (await approval(ws, outcome.approval.id)).reject_reason_code == "wrong_recipient"


async def test_ac2_concurrent_critical_reports_demote_once(ws: Workspace) -> None:
    """Two critical reports on two items under one policy, at the same time, in separate
    transactions: the policy row lock lets exactly one of them lower it."""
    forwarder = await contacted(ws)
    await set_policy(ws)
    one = await automatic(ws, forwarder)
    two = await automatic(ws, forwarder)
    owner = await actor(ws)

    async def report_in_own_session(item_id: uuid.UUID | None) -> ReportWrongRead:
        assert item_id is not None
        ctx = human_ctx(ws, owner)
        async with tenant_session(ctx, ws.sessions) as s:
            return await ApprovalService(ctx, ApprovalRepositories.on(s)).report_wrong(
                item_id, ReportWrongCreate(reason_code="wrong_recipient"), owner
            )

    results = await asyncio.gather(
        report_in_own_session(one.outbox_item_id), report_in_own_session(two.outbox_item_id)
    )
    assert sorted(r.demoted for r in results) == [False, True]
    lowered = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert lowered.level == AutonomyLevel.ALWAYS_ASK.value
    [demoted] = await events(ws, "automation.demoted")
    assert demoted.subject_id == lowered.id
    assert (
        await count(
            ws,
            AuditLog,
            AuditLog.subject_id == lowered.id,
            AuditLog.summary == demoted.payload["line"],
        )
        == 1
    )
    assert len(await events(ws, "approval.reported_wrong")) == 2


# ---------------------------------------------------------------- AC4


async def test_ac4_tenant_isolation_and_permission(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    forwarder = await contacted(ws)
    await set_policy(ws)
    outcome = await automatic(ws, forwarder)
    assert outcome.outbox_item_id is not None
    before = await policy(ws, RecipientClass.REGULAR_FORWARDER)

    r = await report(
        client, ws, outcome.outbox_item_id, {"reason_code": "wrong_recipient"}, other_ws.headers()
    )
    assert r.status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    r = await report(client, ws, outcome.outbox_item_id, {"reason_code": "wrong_recipient"}, viewer)
    assert r.status_code == 403

    after = await policy(ws, RecipientClass.REGULAR_FORWARDER)
    assert (after.level, after.version) == (before.level, before.version)
    assert (await approval(ws, outcome.approval.id)).reject_reason_code is None
    assert await events(ws, "approval.reported_wrong") == []
    assert await events(ws, "automation.demoted") == []


# ---------------------------------------------------------------- AC8


async def test_ac8_report_wrong_works_with_ai_off(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    forwarder = await contacted(ws)
    customer = await contacted(ws, roles=("customer",))
    await set_policy(ws)
    reported = await automatic(ws, forwarder)
    undone = await automatic(ws, forwarder)
    to_approve = await propose(ws, proposal(customer))
    to_reject = await propose(ws, proposal(customer))
    assert reported.outbox_item_id is not None
    assert undone.outbox_item_id is not None

    # The workspace turns every AI switch off, and the deployment turns AI off.
    off = await client.put("/api/v1/ai/features/all", json={"enabled": False}, headers=ws.headers())
    assert off.status_code == 200, off.text
    monkeypatch.setenv("AI_ENABLED", "false")
    get_settings.cache_clear()
    try:
        assert get_settings().ai_enabled is False
        r = await report(client, ws, reported.outbox_item_id, {"reason_code": "wrong_language"})
        assert r.status_code == 200, r.text
        assert r.json()["demoted"] is True
        assert (await policy(ws, RecipientClass.REGULAR_FORWARDER)).demoted_reason == (
            "critical_error"
        )
        # A person's approve, reject and undo work as before.
        u = await client.post(f"{OUTBOX}/{undone.outbox_item_id}/undo", headers=ws.headers())
        assert u.status_code == 200, u.text
        assert u.json()["approval_status"] == "cancelled"
        a = await client.post(
            f"/api/v1/approvals/{to_approve.approval.id}/approve", json={}, headers=ws.headers()
        )
        assert a.status_code == 200, a.text
        assert a.json()["status"] == "approved"
        j = await client.post(
            f"/api/v1/approvals/{to_reject.approval.id}/reject",
            json={"reason": "Not now", "reason_code": "not_needed"},
            headers=ws.headers(),
        )
        assert j.status_code == 200, j.text
        assert j.json()["status"] == "rejected"
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
