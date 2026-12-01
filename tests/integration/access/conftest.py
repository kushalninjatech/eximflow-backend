"""Shared helpers for the access and company setup tests (ADR 0077-0079)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from app.clients.auth.fake import FakeOrganizationDirectory
from app.clients.auth.sender import OrganizationActionSender
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.config import get_settings
from app.core.constants import Role
from app.services.clerk_sync_service import ClerkSyncService
from app.services.outbox_dispatcher import DispatchReport, OutboxDispatcher
from tests.integration.conftest import Workspace

API = "/api/v1"


@dataclass(frozen=True)
class Member:
    headers: dict[str, str]
    membership_id: str
    user_id: str
    subject: str


async def add_member(client: httpx.AsyncClient, ws: Workspace, role: Role) -> Member:
    headers = await ws.add_member(role)
    me = (await client.get(f"{API}/me", headers=headers)).json()
    rows = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    row = next(m for m in rows if m["user_id"] == me["user_id"])
    subject = headers["Authorization"].split(":")[-1]
    return Member(headers, row["membership_id"], me["user_id"], subject)


def if_match(headers: dict[str, str], version: int | str) -> dict[str, str]:
    tag = version if isinstance(version, str) else f'W/"{version}"'
    return {**headers, "If-Match": tag}


@dataclass
class Directory:
    fake: FakeOrganizationDirectory
    ws: Workspace

    async def dispatch(self) -> DispatchReport:
        sender = OrganizationActionSender(self.fake)
        dispatcher = OutboxDispatcher.on_sessions(
            self.ws.sessions,
            FakeMessagingSender(),
            MemoryRateLimiter(),
            actions={kind: sender for kind in sender.kinds},
        )
        return await dispatcher.dispatch_tenant(self.ws.tenant_id)


@pytest.fixture
def directory(ws: Workspace) -> Directory:
    return Directory(FakeOrganizationDirectory(), ws)


async def clerk_joins(ws: Workspace, *, email: str, subject: str | None = None) -> str:
    """The provider's webhook: someone accepted an invitation and joined the organization."""
    subject = subject or f"user_{uuid.uuid4().hex[:12]}"
    data: dict[str, Any] = {
        "organization": {"id": ws.org, "name": "Synthetic Exports", "created_by": "user_other"},
        "public_user_data": {
            "user_id": subject,
            "identifier": email,
            "first_name": "Synth",
            "last_name": "Joiner",
        },
    }
    assert await ClerkSyncService(ws.sessions, get_settings()).handle(
        "organizationMembership.created", data
    )
    return subject
