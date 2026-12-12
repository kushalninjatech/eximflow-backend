"""Helpers for approval/outbox integration tests: synthetic parties, contacts, proposals."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.clients.auth.fake import FakeAuthProvider
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.approval_constants import (
    ActionType,
    AutomationKey,
    AutonomyLevel,
    RecipientClass,
)
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.party import Contact, Party
from app.repositories.approval import ApprovalRepositories
from app.repositories.membership import MembershipRepository
from app.schemas.approval import ProposalCreate, ProposalOutcome
from app.schemas.auth import CurrentUser
from app.schemas.automation import PolicyConditions, PolicyWrite
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.auth_service import AuthService
from app.services.automation_service import AutomationService
from app.services.outbox_dispatcher import DispatchSettings, OutboxDispatcher
from tests.integration.autonomy.evidence import MetEvidence
from tests.integration.conftest import Workspace

# A weekday morning in Europe and India: outside quiet hours for both.
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen_clock() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def ai_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.AI)


async def actor(ws: Workspace, headers: dict[str, str] | None = None) -> CurrentUser:
    token = (headers or ws.headers())["Authorization"].removeprefix("Bearer ")
    return await AuthService(ws.sessions).resolve(await FakeAuthProvider().verify(token))


def human_ctx(ws: Workspace, user: CurrentUser) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.HUMAN, actor_id=user.user_id)


@dataclass
class Recipient:
    party_id: uuid.UUID
    contact_id: uuid.UUID
    email: str


async def make_recipient(
    ws: Workspace,
    *,
    roles: tuple[str, ...] = ("freight_forwarder",),
    country: str = "DE",
    email: str | None = None,
    whatsapp: str | None = "+4915100000001",
    name: str = "BlueWave Logistics Synthetic",
    email_domains: tuple[str, ...] = ("bluewave.example",),
) -> Recipient:
    tag = uuid.uuid4().hex[:6]
    address = email or f"ops-{tag}@bluewave.example"
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        repos = ApprovalRepositories.on(s)
        party = await repos.parties.add(
            Party(
                tenant_id=ws.tenant_id,
                legal_name=f"{name} {tag}",
                roles=list(roles),
                country=country,
                email_domains=list(email_domains),
                website="https://www.bluewave.example",
            )
        )
        contact = await repos.contacts.add(
            Contact(
                tenant_id=ws.tenant_id,
                party_id=party.id,
                name=f"Ravi {tag}",
                email=address,
                whatsapp=whatsapp,
            )
        )
        return Recipient(party.id, contact.id, address)


def proposal(r: Recipient | None, **overrides: Any) -> ProposalCreate:
    body: dict[str, Any] = {
        "automation": AutomationKey.FOLLOW_UPS,
        "action_type": ActionType.SEND_REMINDER,
        "summary": "SI reminder for EXP-0418",
        # Typed subjects (shipment, document...) must exist (ADR 0040); these tests don't need one.
        "subject_type": None,
        "subject_id": None,
        "channel": "email",
        "recipient_party_id": r.party_id if r else None,
        "recipient_contact_ids": [r.contact_id] if r else [],
        "payload": {
            "subject": "SI for EXP-0418",
            "body": "Hi Ravi, could you send the SI draft for EXP-0418 by 18:00? Thanks.",
            "attachments": [],
        },
        "reasoning": {
            "trigger": "SI cut-off in 30 hours",
            "reasoning": "No SI draft received yet",
            "if_approved": "Email goes to Ravi now",
        },
        "confidence": Decimal("0.95"),
        # Where it came from (ADR 0213): a deterministic trigger and our own template, so routing
        # tests keep testing routing. Unstated provenance fails closed (tests/integration/autonomy).
        "trigger_provenance": "deterministic",
        "content_provenance": "template",
    }
    body.update(overrides)
    return ProposalCreate.model_validate(body)


def settings() -> ApprovalSettings:
    return ApprovalSettings(undo_window=timedelta(seconds=30), raise_after=3)


async def propose(ws: Workspace, data: ProposalCreate) -> ProposalOutcome:
    ctx = ai_ctx(ws)
    async with tenant_session(ctx, ws.sessions) as s:
        return await ApprovalService(ctx, ApprovalRepositories.on(s), settings=settings()).propose(
            data
        )


async def set_policy(
    ws: Workspace,
    *,
    automation: AutomationKey = AutomationKey.FOLLOW_UPS,
    action_type: ActionType = ActionType.SEND_REMINDER,
    recipient_class: RecipientClass = RecipientClass.REGULAR_FORWARDER,
    level: AutonomyLevel = AutonomyLevel.ACT_THEN_TELL,
    conditions: PolicyConditions | None = None,
    threshold: Decimal | None = None,
) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.HUMAN, actor_id=ws.owner_id)
    async with tenant_session(ctx, ws.sessions) as s:
        # Synthetic evidence that meets the gate (ADR 0213): raising a level needs it.
        await AutomationService(ctx, ApprovalRepositories.on(s), evidence=MetEvidence()).put_policy(
            automation,
            PolicyWrite(
                action_type=action_type,
                recipient_class=recipient_class,
                level=level,
                confidence_threshold=threshold,
                conditions=conditions or PolicyConditions(),
            ),
        )


async def mark_contacted(ws: Workspace, r: Recipient) -> None:
    """Pretend an earlier message reached this contact (so it isn't a first contact)."""
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        repos = ApprovalRepositories.on(s)
        item = await repos.outbox.enqueue(
            tenant_id=ws.tenant_id,
            kind="message.send",
            payload={
                "recipient": {"party_id": str(r.party_id), "contact_ids": [str(r.contact_id)]}
            },
            idempotency_key=f"history:{uuid.uuid4()}",
            now=NOW - timedelta(days=30),
        )
        item.status = "sent"
        await repos.outbox.flush()


async def set_limit(
    ws: Workspace, user: CurrentUser, amount: str | None, currency: str | None
) -> None:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        repo = MembershipRepository(s)
        membership = await repo.get(user.membership_id)
        assert membership is not None
        membership.approval_limit_amount = Decimal(amount) if amount else None
        membership.approval_limit_currency = currency
        await repo.flush()


@dataclass
class DispatchRig:
    ws: Workspace
    sender: FakeMessagingSender = field(default_factory=FakeMessagingSender)
    limiter: MemoryRateLimiter = field(default_factory=MemoryRateLimiter)
    settings: DispatchSettings = field(
        default_factory=lambda: DispatchSettings(max_attempts=3, rate_limit=100)
    )

    def dispatcher(self) -> OutboxDispatcher:
        return OutboxDispatcher.on_sessions(
            self.ws.sessions, self.sender, self.limiter, settings=self.settings, rand=lambda: 0.5
        )
