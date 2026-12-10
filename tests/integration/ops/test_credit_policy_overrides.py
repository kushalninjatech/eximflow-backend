"""One workspace's AI credit policy override in `/ops/v1` (#741, ADR 0760): create, replace and
clear under `If-Match`, the effective policy with per-field sources, the audit trail on both
sides, errors and tenant isolation. Only tenant rows are written: the platform default stays
the code default on this shared database."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole
from app.db.session import system_session, tenant_session
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.models.audit import AuditLog, DomainEvent
from app.models.platform_ops import OpsAudit
from app.models.tenant import Tenant
from app.services.ai_credit_policy_service import load_effective_policy
from tests.integration.ai_credits.support import sys_ctx
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import Person, PersonFactory

DEFAULTS = {
    "monthly_grant": "1500.0000",
    "rollover": False,
    "at_zero": "continue_and_alert",
    "runaway_multiple": "5.00",
    "low_ratio": "0.2000",
    "pauses_at_zero": False,
}
INHERIT: dict[str, Any] = {
    "monthly_grant": None,
    "rollover": None,
    "at_zero": None,
    "runaway_multiple": None,
    "low_ratio": None,
}
PILOT = {
    **INHERIT,
    "monthly_grant": "5000",
    "at_zero": "pause",
    "note": "Pilot customer importing a year of invoices",
}


def url(ws: Workspace | uuid.UUID) -> str:
    tenant = ws.tenant_id if isinstance(ws, Workspace) else ws
    return f"/ops/v1/workspaces/{tenant}/credits/policy"


def h(person: Person, org: str, version: int | None = None) -> dict[str, str]:
    headers = person.headers(org)
    if version is not None:
        headers["If-Match"] = f'W/"{version}"'
    return headers


async def _ops_audits(ws: Workspace) -> list[OpsAudit]:
    async with system_session(ws.sessions) as s:
        stmt = (
            select(OpsAudit)
            .where(OpsAudit.target_type == "workspace", OpsAudit.target_id == str(ws.tenant_id))
            .order_by(OpsAudit.at, OpsAudit.id)
        )
        return list((await s.execute(stmt)).scalars())


async def _tenant_trail(ws: Workspace) -> tuple[list[AuditLog], list[DomainEvent]]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        audits = (
            await s.execute(
                select(AuditLog)
                .where(AuditLog.subject_type == "ai_credit_policy_override")
                .order_by(AuditLog.id)
            )
        ).scalars()
        events = (
            await s.execute(
                select(DomainEvent)
                .where(DomainEvent.type == "ai_credits.policy_changed")
                .order_by(DomainEvent.id)
            )
        ).scalars()
        return list(audits), list(events)


async def _rows(ws: Workspace) -> list[AICreditPolicyOverride]:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        return list((await s.execute(select(AICreditPolicyOverride))).scalars())


async def test_create_replace_and_clear(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    r = await client.get(url(ws), headers=h(operator, staff_org))
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"0"'
    assert (r.json()["override"], r.json()["version"]) == (None, 0)

    r = await client.put(url(ws), headers=h(operator, staff_org, 0), json=PILOT)
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"1"'
    body = r.json()
    assert body["version"] == 1
    assert body["override"] == {
        "monthly_grant": "5000.0000",
        "rollover": None,
        "at_zero": "pause",
        "runaway_multiple": None,
        "low_ratio": None,
        "note": "Pilot customer importing a year of invoices",
    }
    assert body["updated_by_email"] == operator.email
    assert body["workspace"]["tenant_id"] == str(ws.tenant_id)

    # A full replace with the current version.
    r = await client.put(
        url(ws),
        headers=h(operator, staff_org, 1),
        json={**INHERIT, "runaway_multiple": "3", "low_ratio": "0.5"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"2"'
    body = r.json()
    assert body["override"] == {
        "monthly_grant": None,
        "rollover": None,
        "at_zero": None,
        "runaway_multiple": "3.00",
        "low_ratio": "0.5000",
        "note": None,
    }
    assert body["effective"]["monthly_grant"] == "1500.0000"
    (row,) = await _rows(ws)
    assert row.version == 2

    r = await client.delete(url(ws), headers=h(operator, staff_org, 2))
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"0"'
    body = r.json()
    assert (body["override"], body["version"], body["effective"]) == (None, 0, DEFAULTS)
    assert set(body["sources"].values()) == {"platform"}
    assert await _rows(ws) == []
    # Created again from W/"0" after a clear.
    r = await client.put(url(ws), headers=h(operator, staff_org, 0), json=PILOT)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1


async def test_effective_and_sources(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    reviewer = await make_person(OperatorRole.REVIEWER)
    await client.put(url(ws), headers=h(operator, staff_org, 0), json=PILOT)
    r = await client.get(url(ws), headers=h(reviewer, staff_org))
    assert r.status_code == 200, r.text
    assert r.headers["etag"] == 'W/"1"'
    body = r.json()
    assert body["effective"] == {
        **DEFAULTS,
        "monthly_grant": "5000.0000",
        "at_zero": "pause",
        "pauses_at_zero": True,
    }
    assert body["sources"] == {
        "monthly_grant": "workspace",
        "rollover": "platform",
        "at_zero": "workspace",
        "runaway_multiple": "platform",
        "low_ratio": "platform",
    }
    # The ledger and the grant read the same numbers in the workspace's own session.
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        policy = await load_effective_policy(s)
    assert (str(policy.monthly_grant), policy.pauses_at_zero) == ("5000.0000", True)
    # Every field null: effective = the defaults, every source the platform.
    r = await client.put(url(ws), headers=h(operator, staff_org, 1), json=INHERIT)
    assert r.status_code == 200, r.text
    assert r.json()["effective"] == DEFAULTS
    assert set(r.json()["sources"].values()) == {"platform"}
    assert r.json()["override"] is not None


async def test_override_writes_audit_and_event(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    await client.put(url(ws), headers=h(operator, staff_org, 0), json=PILOT)
    await client.put(
        url(ws), headers=h(operator, staff_org, 1), json={**PILOT, "at_zero": None, "note": None}
    )
    r = await client.delete(url(ws), headers=h(operator, staff_org, 2))
    assert r.status_code == 200, r.text

    ops = await _ops_audits(ws)
    assert [a.action for a in ops] == [
        "credit_policy.override_set",
        "credit_policy.override_set",
        "credit_policy.override_cleared",
    ]
    assert {(a.actor_user_id, a.actor_label) for a in ops} == {(operator.user_id, operator.email)}
    pilot = {**INHERIT, "monthly_grant": "5000", "at_zero": "pause"}
    assert ops[0].details == {
        "before": None,
        "after": pilot,
        "note": "Pilot customer importing a year of invoices",
    }
    assert ops[1].details == {
        "before": pilot,
        "after": {**pilot, "at_zero": None},
        "note": None,
    }
    assert ops[2].details == {"before": {**pilot, "at_zero": None}, "after": None, "note": None}

    audits, events = await _tenant_trail(ws)
    assert [a.action for a in audits] == ["create", "update", "delete"]
    assert {a.actor_type for a in audits} == {"system"}
    assert audits[0].changes["by"] == "operator"
    assert [e.payload for e in events] == [
        {"fields": ["monthly_grant", "at_zero"], "cleared": False},
        {"fields": ["at_zero"], "cleared": False},
        {"fields": ["monthly_grant"], "cleared": True},
    ]
    assert {e.actor_type for e in events} == {"system"}
    # No operator email reaches the workspace's trail.
    assert all(operator.email not in str(a.changes) for a in audits)
    assert all(operator.email not in str(e.payload) for e in events)


async def test_if_match_required_and_stale(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    r = await client.put(url(ws), headers=h(operator, staff_org), json=PILOT)
    assert r.status_code == 428, r.text
    r = await client.put(url(ws), headers=h(operator, staff_org, 3), json=PILOT)
    assert r.status_code == 412, r.text
    assert r.json()["details"] == {"current_version": 0}
    assert await _rows(ws) == []
    await client.put(url(ws), headers=h(operator, staff_org, 0), json=PILOT)
    # W/"0" when an override already exists is stale.
    r = await client.put(url(ws), headers=h(operator, staff_org, 0), json=INHERIT)
    assert r.status_code == 412, r.text
    assert r.json()["details"] == {"current_version": 1}
    r = await client.delete(url(ws), headers=h(operator, staff_org))
    assert r.status_code == 428, r.text
    r = await client.delete(url(ws), headers=h(operator, staff_org, 7))
    assert r.status_code == 412, r.text
    assert r.json()["details"] == {"current_version": 1}
    (row,) = await _rows(ws)
    assert (row.version, str(row.monthly_grant)) == (1, "5000.0000")
    assert [a.action for a in await _ops_audits(ws)] == ["credit_policy.override_set"]
    # Validation: a typo guard answers 422 and changes nothing.
    for bad in ({**PILOT, "low_ratio": "1"}, {"monthly_grant": "1"}, {**PILOT, "extra": 1}):
        r = await client.put(url(ws), headers=h(operator, staff_org, 1), json=bad)
        assert r.status_code == 422, r.text
    (row,) = await _rows(ws)
    assert row.version == 1


async def test_delete_without_override_404(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    r = await client.delete(url(ws), headers=h(operator, staff_org, 0))
    assert r.status_code == 404, r.text
    assert r.json()["details"] == {"code": "credit_policy_override_not_found"}
    assert r.json()["detail"] == (
        "This workspace uses the platform defaults; there is no override to remove."
    )
    assert await _ops_audits(ws) == []


async def test_unknown_or_platform_workspace_404(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    make_workspace: Any,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    deleted: Workspace = await make_workspace()
    async with system_session(api_sessions) as s:
        await s.execute(
            update(Tenant).where(Tenant.id == deleted.tenant_id).values(status="deleted")
        )
    for tenant in (uuid.uuid4(), PLATFORM_TENANT_ID, deleted.tenant_id):
        for method, version, body in (
            ("GET", None, None),
            ("PUT", 0, PILOT),
            ("DELETE", 1, None),
        ):
            r = await client.request(
                method, url(tenant), headers=h(operator, staff_org, version), json=body
            )
            assert r.status_code == 404, (tenant, method, r.text)
            assert r.json()["details"] == {"code": "workspace_not_found"}
    assert await _rows(deleted) == []


async def test_override_on_a_not_b(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    r = await client.put(url(ws), headers=h(operator, staff_org, 0), json=PILOT)
    assert r.status_code == 200, r.text
    theirs = (await client.get(url(other_ws), headers=h(operator, staff_org))).json()
    assert (theirs["override"], theirs["version"], theirs["effective"]) == (None, 0, DEFAULTS)
    assert await _rows(other_ws) == []
    assert await _ops_audits(other_ws) == []
    assert await _tenant_trail(other_ws) == ([], [])
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        assert (await load_effective_policy(s)).monthly_grant == 1500
    # B's members have no route to any override: /ops refuses tenant tokens.
    r = await client.get(url(ws), headers=other_ws.headers())
    assert r.status_code == 403
    assert r.json()["details"] == {"code": "operator_only"}
