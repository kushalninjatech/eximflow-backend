"""Purser entity scope (#613, ADR 0130 §3): the member's context carries their legal entities, and
the toolbox opens every tool session and module-source call with the acting member's entities,
whatever context the caller built. No database."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

import pytest

from app.ai.purser.tools import (
    TOOLS_BY_NAME,
    DraftMessageInput,
    GetShipmentInput,
    GetTrackingInput,
    SearchDocumentsInput,
    ToolInput,
)
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.purser_constants import ToolStatus
from app.core.tenancy import TenantContext
from app.schemas.auth import CurrentUser
from app.services.purser.sources import SourceResult
from app.services.purser.toolbox import PurserToolbox, ToolContext
from app.services.purser_service import human_ctx


def _user(entities: frozenset[uuid.UUID] | None, home: uuid.UUID | None = None) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(), tenant_id=uuid.uuid4(), membership_id=uuid.uuid4(),
        role=Role.ADMIN, email="x@example.test", permissions=frozenset(permissions_for(Role.ADMIN)),
        entity_ids=entities, entity_id=home,
    )  # fmt: skip


def test_human_ctx_carries_the_members_entities() -> None:
    a = uuid.uuid4()
    restricted = _user(frozenset({a}), a)
    ctx = human_ctx(restricted)
    assert ctx.entity_scope == frozenset({a})
    assert ctx.entity_id == a
    assert ctx.tenant_id == restricted.tenant_id
    assert ctx.actor_type is ActorType.HUMAN
    assert ctx.actor_id == restricted.user_id

    unrestricted = human_ctx(_user(None))
    assert unrestricted.entity_scope is None
    assert unrestricted.entity_id is None


class _StopError(Exception):
    pass


class _RecordingSources:
    def __init__(self, seen: list[TenantContext]) -> None:
        self.seen = seen

    async def receivables(
        self, ctx: TenantContext, *, party_id: uuid.UUID | None, overdue_only: bool
    ) -> SourceResult:
        self.seen.append(ctx)
        return SourceResult({})

    async def incentives_pending(
        self, ctx: TenantContext, *, period_from: date | None, period_to: date | None
    ) -> SourceResult:
        self.seen.append(ctx)
        return SourceResult({})

    async def tracking(self, ctx: TenantContext, shipment_id: uuid.UUID) -> SourceResult:
        self.seen.append(ctx)
        return SourceResult({})

    async def freight_comparison(
        self, ctx: TenantContext, *, shipment_id: uuid.UUID | None = None
    ) -> SourceResult:
        self.seen.append(ctx)
        return SourceResult({})


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("get_shipment", GetShipmentInput(shipment_id=uuid.uuid4())),
        ("search_documents", SearchDocumentsInput()),
        (
            "draft_message",
            DraftMessageInput(
                party_id=uuid.uuid4(), body="hello", shipment_id=uuid.uuid4(), reason="asked"
            ),
        ),
        ("get_tracking", GetTrackingInput(shipment_id=uuid.uuid4())),
    ],
)
async def test_every_session_and_source_gets_the_actors_entities(
    tool: str, args: ToolInput
) -> None:
    a = uuid.uuid4()
    user = _user(frozenset({a}), a)
    seen: list[TenantContext] = []

    @asynccontextmanager
    async def scope(ctx: TenantContext) -> Any:
        seen.append(ctx)
        raise _StopError
        yield  # pragma: no cover

    # A hand-built context without any entity scope (e.g. a future MCP caller).
    tc = ToolContext(
        ctx=TenantContext(tenant_id=user.tenant_id, actor_type=ActorType.HUMAN),
        actor=user,
        conversation_id=uuid.uuid4(),
        question="q",
    )
    box = PurserToolbox(tc, scope, sources=_RecordingSources(seen))
    assert box.tc.ctx.entity_scope is None
    if tool == "get_tracking":
        out = await box.execute(TOOLS_BY_NAME[tool], args)
        assert out.status is ToolStatus.OK
    else:
        with pytest.raises(_StopError):
            await box.execute(TOOLS_BY_NAME[tool], args)
    assert seen
    for ctx in seen:
        assert ctx.entity_scope == frozenset({a})
        assert ctx.entity_id == a
        assert ctx.tenant_id == user.tenant_id
