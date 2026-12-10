"""The seat limit on every path that adds an active member (#809, ADR 0763): the Clerk-synced and
just-in-time join (`ensure_membership`), an owner re-enabling a member, and staff provisioning
(`ProvisioningService.add_member`, exempt in `pause` mode with a warning). The invite path is in
`test_usage_limits.py`. A workspace's own owner is its first seat."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.constants import ActorType, MembershipStatus, Role
from app.core.exceptions import ConflictError
from app.core.platform_ops_constants import OperatorRole
from app.core.tenancy import TenantContext
from app.core.usage_limits import LimitMode
from app.db.session import system_session, tenant_session
from app.models.audit import DomainEvent
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.repositories.membership import MembershipRepository
from app.services import usage_limit_gate
from app.services.clerk_sync_service import ClerkSyncService, ensure_membership, ensure_user
from app.services.provisioning_service import ProvisioningService
from tests.integration.ai_usage.support import sys_ctx
from tests.integration.conftest import PrivateStack, Workspace, provision_workspace
from tests.integration.ops.conftest import PersonFactory
from tests.integration.seat_cap_support import set_seat_cap

EVENT = "usage_limits.seat_limit_exceeded"


@pytest.fixture
def api_sessions(private_stack: PrivateStack) -> async_sessionmaker[AsyncSession]:
    return private_stack.api_sessions


@pytest.fixture(autouse=True)
async def _no_platform_default(private_stack: PrivateStack) -> AsyncIterator[None]:
    yield
    async with private_stack.owner_engine.begin() as conn:
        await conn.execute(text("DELETE FROM platform_settings WHERE key = 'usage_limits'"))


async def cap_seats(
    client: httpx.AsyncClient,
    ws: Workspace,
    operator_headers: dict[str, str],
    *,
    limit: str,
    mode: str,
) -> None:
    r = await client.put(
        f"/ops/v1/workspaces/{ws.tenant_id}/limits",
        headers=operator_headers,
        json={"limits": [{"key": "seats", "limit": limit, "mode": mode}], "reason": "seat test"},
    )
    assert r.status_code == 200, r.text


async def new_user(ws: Workspace) -> tuple[uuid.UUID, str]:
    tag = uuid.uuid4().hex[:10]
    email = f"seat-join-{tag}@example.test"
    user_id = await ensure_user(
        ws.sessions,
        provider="fake",
        subject=f"user_{tag}",
        email=email,
        name="Seat Joiner",
        update=False,
    )
    return user_id, email


async def new_user_in(sessions: async_sessionmaker[AsyncSession]) -> tuple[uuid.UUID, str]:
    tag = uuid.uuid4().hex[:10]
    email = f"seat-join-{tag}@example.test"
    user_id = await ensure_user(
        sessions,
        provider="fake",
        subject=f"user_{tag}",
        email=email,
        name="Seat Joiner",
        update=False,
    )
    return user_id, email


async def membership_of(ws: Workspace, user_id: uuid.UUID) -> Membership | None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return await MembershipRepository(s).get_by_user(user_id)


async def seat_events(ws: Workspace) -> list[DomainEvent]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        stmt = select(DomainEvent).where(DomainEvent.type == EVENT)
        return list((await s.execute(stmt)).scalars())


async def join(ws: Workspace, user_id: uuid.UUID, email: str) -> bool:
    return await ensure_membership(
        ws.sessions, ws.tenant_id, user_id, email=email, is_creator=False
    )


# ---------------------------------------------------------------- Clerk-synced / JIT join


async def test_synced_join_pause_refuses(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="1", mode="pause")
    user_id, email = await new_user(private_ws)
    with pytest.raises(ConflictError) as exc:
        await join(private_ws, user_id, email)
    assert exc.value.details is not None
    assert exc.value.details["code"] == "seat_limit_reached"
    assert await membership_of(private_ws, user_id) is None
    assert await seat_events(private_ws) == []


async def test_synced_join_alert_only_joins_and_appends_event(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="1", mode="alert_only")
    user_id, email = await new_user(private_ws)
    assert await join(private_ws, user_id, email) is True
    member = await membership_of(private_ws, user_id)
    assert member is not None
    assert member.status == MembershipStatus.ACTIVE.value
    (event,) = await seat_events(private_ws)
    assert event.payload["limit"] == "1"
    assert event.payload["members_and_invitations"] == 2


async def test_synced_join_within_cap_and_unlimited_is_silent(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    first, first_email = await new_user(private_ws)
    assert await join(private_ws, first, first_email) is True  # no cap: never blocks
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="3", mode="pause")
    second, second_email = await new_user(private_ws)
    assert await join(private_ws, second, second_email) is True  # owner + 2 = the cap
    assert await seat_events(private_ws) == []
    third, third_email = await new_user(private_ws)
    with pytest.raises(ConflictError):
        await join(private_ws, third, third_email)


async def test_accepting_an_invitation_uses_its_own_seat(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="2", mode="pause")
    user_id, email = await new_user(private_ws)
    r = await client.post(
        "/api/v1/workspace/invitations",
        json={"email": email, "role": "sales"},
        headers=private_ws.headers(),
    )
    assert r.status_code == 201, r.text
    # Owner + the open invitation = the cap; the invited person still joins, once.
    assert await join(private_ws, user_id, email) is True
    member = await membership_of(private_ws, user_id)
    assert member is not None
    assert member.role == "sales"
    assert await seat_events(private_ws) == []
    other, other_email = await new_user(private_ws)
    with pytest.raises(ConflictError):
        await join(private_ws, other, other_email)


# ---------------------------------------------------------------- an owner re-enables a member


async def disabled_member(client: httpx.AsyncClient, ws: Workspace) -> str:
    """A removed member's membership id (found by name: users are global)."""
    await ws.add_member(Role.VIEWER, name="Reenable Candidate")
    members = (await client.get("/api/v1/workspace/members", headers=ws.headers())).json()
    mine = next(m for m in members if m["full_name"] == "Reenable Candidate")
    r = await client.patch(
        f"/api/v1/workspace/members/{mine['membership_id']}",
        json={"status": "disabled"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    return str(mine["membership_id"])


async def test_reenabling_a_member_pause_refuses(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    membership_id = await disabled_member(client, private_ws)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="1", mode="pause")
    r = await client.patch(
        f"/api/v1/workspace/members/{membership_id}",
        json={"status": "active"},
        headers=private_ws.headers(),
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "seat_limit_reached"
    # Role edits on an active member and removals are never refused.
    r = await client.patch(
        f"/api/v1/workspace/members/{membership_id}",
        json={"status": "disabled"},
        headers=private_ws.headers(),
    )
    assert r.status_code == 200, r.text


async def test_reenabling_a_member_alert_only_appends_event(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    membership_id = await disabled_member(client, private_ws)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="1", mode="alert_only")
    r = await client.patch(
        f"/api/v1/workspace/members/{membership_id}",
        json={"status": "active"},
        headers=private_ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert len(await seat_events(private_ws)) == 1


# ---------------------------------------------------------------- staff provisioning


async def provision(ws: Workspace) -> uuid.UUID:
    tag = uuid.uuid4().hex[:10]
    return await ProvisioningService(ws.sessions).add_member(
        ws.tenant_id,
        email=f"seat-staff-{tag}@example.test",
        full_name="Provisioned Member",
        role=Role.VIEWER,
        auth_provider="fake",
        auth_subject=f"user_{tag}",
    )


class _Warnings:
    """Stands in for the gate's logger (structlog caches bound loggers, so `capture_logs` can miss)."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def warning(self, event: str, **_: object) -> None:
        self.events.append(event)


async def test_add_member_pause_is_exempt_and_warns(
    client: httpx.AsyncClient,
    private_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warnings = _Warnings()
    monkeypatch.setattr(usage_limit_gate, "log", warnings)
    operator = await make_person(OperatorRole.OPERATOR)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="1", mode="pause")
    user_id = await provision(private_ws)
    member = await membership_of(private_ws, user_id)
    assert member is not None
    assert member.status == MembershipStatus.ACTIVE.value
    assert warnings.events == ["seat_limit_exempt"]
    (event,) = await seat_events(private_ws)  # the signal is kept, only the refusal is exempt
    assert event.payload["members_and_invitations"] == 2


async def test_add_member_alert_only_appends_event(
    client: httpx.AsyncClient, private_ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="1", mode="alert_only")
    user_id = await provision(private_ws)
    assert await membership_of(private_ws, user_id) is not None
    (event,) = await seat_events(private_ws)
    assert event.payload["members_and_invitations"] == 2


async def test_add_member_without_a_cap_is_silent(private_ws: Workspace) -> None:
    await provision(private_ws)
    assert await seat_events(private_ws) == []


# ---------------------------------------------------------------- isolation, first owner


async def test_a_cap_on_one_workspace_does_not_refuse_a_join_to_another(
    client: httpx.AsyncClient,
    private_stack: PrivateStack,
    private_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    other = await provision_workspace(private_stack.api_sessions)
    operator = await make_person(OperatorRole.OPERATOR)
    await cap_seats(client, private_ws, operator.headers(staff_org), limit="1", mode="pause")
    user_id, email = await new_user(other)
    assert await join(other, user_id, email) is True
    assert await membership_of(other, user_id) is not None
    assert await seat_events(other) == []
    refused, refused_email = await new_user(private_ws)
    with pytest.raises(ConflictError):
        await join(private_ws, refused, refused_email)


async def test_the_creator_of_an_empty_organisation_joins_over_a_zero_cap(
    client: httpx.AsyncClient,
    private_stack: PrivateStack,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    tag = uuid.uuid4().hex[:10]
    org_id = f"org_{tag}"
    creator_subject = f"user_{tag}"
    data = {
        "id": org_id,
        "name": "Synthetic Traders",
        "created_by": creator_subject,
        "public_metadata": {"country": "IN", "base_currency": "INR"},
    }
    sessions = private_stack.api_sessions
    assert await ClerkSyncService(sessions, get_settings()).handle("organization.created", data)
    async with system_session(sessions) as s:
        tenant_id = (
            await s.execute(select(Tenant.id).where(Tenant.external_org_id == org_id))
        ).scalar_one()
    await set_seat_cap(sessions, tenant_id, 0, LimitMode.PAUSE)
    creator = await ensure_user(
        sessions,
        provider="fake",
        subject=creator_subject,
        email=f"{creator_subject}@example.test",
        name="Org Creator",
        update=False,
    )
    assert await ensure_membership(
        sessions, tenant_id, creator, email=f"{creator_subject}@example.test", is_creator=True
    )
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        member = await MembershipRepository(s).get_by_user(creator)
        assert member is not None
        assert member.role == "owner"
    # The next person is a second seat and is refused.
    other, other_email = await new_user_in(sessions)
    with pytest.raises(ConflictError):
        await ensure_membership(sessions, tenant_id, other, email=other_email, is_creator=False)
