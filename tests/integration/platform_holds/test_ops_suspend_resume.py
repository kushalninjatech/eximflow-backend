"""Suspend and resume from the operator console (#715, ADR 0704): the hold, the `ops_audit` row,
members' access, conflicts and isolation between workspaces."""

from __future__ import annotations

import httpx
import pytest

from app.core.platform_ops_constants import OperatorRole, PlatformHold
from app.db.session import DbSession
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import PersonFactory
from tests.integration.platform_holds.ops_workspaces_support import (
    code_of,
    detail_url,
    hold,
    one,
    ops_rows,
)

SHIPMENTS = "/api/v1/shipments"
REASON = "Bulk sign-ups from a disposable domain"


async def test_suspend_blocks_members_and_audits(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    headers = operator.headers(staff_org)
    assert (await client.get(SHIPMENTS, headers=ws.headers())).status_code == 200
    d = await one(
        await client.post(f"{detail_url(ws)}/suspend", headers=headers, json={"reason": REASON})
    )
    assert (d["hold"], d["hold_reason"]) == ("suspended", REASON)
    assert d["hold_since"] is not None
    code_of(await client.get(SHIPMENTS, headers=ws.headers()), 403, "workspace_suspended")
    access = await one(await client.get("/api/v1/workspace/access", headers=ws.headers()))
    assert REASON not in str(access)
    [row] = await ops_rows(ws)
    assert row.action == "workspace.suspended"
    assert row.actor_user_id == operator.user_id
    assert row.details["reason"] == REASON


async def test_resume_restores_access(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    headers = (await make_person(OperatorRole.OPERATOR)).headers(staff_org)
    await hold(ws, PlatformHold.SUSPENDED)
    d = await one(
        await client.post(f"{detail_url(ws)}/resume", headers=headers, json={"note": "Cleared"})
    )
    assert (d["hold"], d["hold_reason"], d["hold_since"]) == (None, None, None)
    assert (await client.get(SHIPMENTS, headers=ws.headers())).status_code == 200
    [row] = await ops_rows(ws)
    assert (row.action, row.details["note"]) == ("workspace.resumed", "Cleared")


async def test_conflicts(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    headers = (await make_person(OperatorRole.OPERATOR)).headers(staff_org)
    suspend = {"reason": REASON}
    # Not held: resume is 409; held by anything: suspend is 409.
    code_of(
        await client.post(f"{detail_url(ws)}/resume", headers=headers, json={}),
        409,
        "workspace_not_held",
    )
    await one(await client.post(f"{detail_url(ws)}/suspend", headers=headers, json=suspend))
    code_of(
        await client.post(f"{detail_url(ws)}/suspend", headers=headers, json=suspend),
        409,
        "workspace_already_held",
    )
    await hold(other_ws, PlatformHold.PENDING_APPROVAL)
    code_of(
        await client.post(f"{detail_url(other_ws)}/suspend", headers=headers, json=suspend),
        409,
        "workspace_already_held",
    )
    code_of(
        await client.post(f"{detail_url(other_ws)}/resume", headers=headers, json={}),
        409,
        "workspace_not_held",
    )
    assert len(await ops_rows(ws)) == 1
    assert await ops_rows(other_ws) == []
    bad = await client.post(f"{detail_url(ws)}/suspend", headers=headers, json={"reason": ""})
    assert bad.status_code == 422
    blank = await client.post(
        f"{detail_url(ws)}/suspend", headers=headers, json={"reason": "  \t "}
    )
    assert blank.status_code == 422


async def test_audit_failure_rolls_back_the_hold(ws: Workspace) -> None:
    holds = WorkspaceHoldService(ws.sessions)

    async def boom(_db: DbSession) -> None:
        raise RuntimeError("ops_audit write failed")

    with pytest.raises(RuntimeError):
        await holds.hold(
            ws.tenant_id, PlatformHold.SUSPENDED, reason="x", actor_label="t", in_txn=boom
        )
    assert (await holds.state(ws.tenant_id)).hold is None
    await hold(ws, PlatformHold.SUSPENDED)
    with pytest.raises(RuntimeError):
        await holds.release(
            ws.tenant_id,
            expected=PlatformHold.SUSPENDED,
            note=None,
            actor_label="t",
            in_txn=boom,
        )
    assert (await holds.state(ws.tenant_id)).hold is PlatformHold.SUSPENDED


async def test_suspend_a_leaves_b(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    headers = (await make_person(OperatorRole.OPERATOR)).headers(staff_org)
    await one(
        await client.post(f"{detail_url(ws)}/suspend", headers=headers, json={"reason": REASON})
    )
    assert (await client.get(SHIPMENTS, headers=other_ws.headers())).status_code == 200
    other = await one(await client.get(detail_url(other_ws), headers=headers))
    assert other["hold"] is None
    assert await ops_rows(other_ws) == []
