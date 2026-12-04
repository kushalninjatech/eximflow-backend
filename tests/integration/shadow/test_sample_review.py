"""Reviewing a shadow-mode sample (BM-203): a note on a compared sample that never changes the
verdict, the critical flag or the accuracy numbers (ADR 0212)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select

from app.core.constants import Role
from app.core.shadow import ShadowJob
from app.db.session import tenant_session
from app.models.audit import AuditLog
from tests.integration.conftest import Workspace
from tests.integration.shadow.support import ACCURACY, sys_ctx
from tests.integration.shadow.test_shadow_api import rollup, seed

JOB = ShadowJob.FOLLOW_UPS
SAMPLES = f"{ACCURACY}/{JOB.value}/samples"
NOTE = "Person used the amended LC; AI read v1."


def review_url(sample_id: uuid.UUID | str) -> str:
    return f"{ACCURACY}/samples/{sample_id}/review"


async def _job_numbers(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    r = await client.get(f"{ACCURACY}?job={JOB.value}", headers=ws.headers())
    assert r.status_code == 200, r.text
    [job] = r.json()["jobs"]
    return dict(job)


async def test_ac1_review_stored_audited(client: httpx.AsyncClient, ws: Workspace) -> None:
    run = await seed(ws, verdict="miss")
    r = await client.post(review_url(run.id), json={"note": NOTE}, headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == str(run.id)
    assert body["reviewed"] is True
    assert body["review_note"] == NOTE
    assert body["reviewed_at"] is not None
    assert body["reviewed_by"] is not None
    assert body["match"]["verdict"] == "miss"

    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        rows = list(
            (await s.execute(select(AuditLog).where(AuditLog.subject_id == run.id))).scalars()
        )
    [entry] = rows
    assert entry.action == "shadow.sample_reviewed"
    assert entry.actor_id is not None
    assert entry.changes["review_note"] == {"from": None, "to": NOTE}

    again = await client.post(
        review_url(run.id), json={"note": "Second look: still right."}, headers=ws.headers()
    )
    assert again.status_code == 200
    assert again.json()["review_note"] == "Second look: still right."
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        trail = list(
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.subject_id == run.id)
                    .order_by(AuditLog.created_at)
                )
            ).scalars()
        )
    assert len(trail) == 2
    assert trail[1].changes["review_note"]["from"] == NOTE


async def test_ac1_review_by_approver_and_the_note_is_trimmed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    run = await seed(ws, verdict="partial")
    ops = await ws.add_member(Role.OPS)
    r = await client.post(review_url(run.id), json={"note": "  fine  "}, headers=ops)
    assert r.status_code == 200, r.text
    assert r.json()["review_note"] == "fine"


async def test_ac1_approver_without_automations_manage_can_review_not_list(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Known mismatch, kept as the ticket asks: approvals:decide may review a sample, but the
    list route needs automations:manage, so such a role cannot list samples."""
    run = await seed(ws, verdict="miss")
    sales = await ws.add_member(Role.SALES)
    assert (await client.get(SAMPLES, headers=sales)).status_code == 403
    r = await client.post(review_url(run.id), json={"note": "ok"}, headers=sales)
    assert r.status_code == 200, r.text


async def test_ac2_metrics_unchanged(client: httpx.AsyncClient, ws: Workspace) -> None:
    run = await seed(ws, verdict="miss", critical=True)
    await seed(ws, verdict="match")
    await rollup(ws)
    before = await _job_numbers(client, ws)
    sample_before = (await client.get(SAMPLES, headers=ws.headers())).json()["items"]
    [target] = [i for i in sample_before if i["id"] == str(run.id)]

    r = await client.post(review_url(run.id), json={"note": NOTE}, headers=ws.headers())
    assert r.status_code == 200, r.text
    await rollup(ws)

    assert await _job_numbers(client, ws) == before
    after = (await client.get(SAMPLES, headers=ws.headers())).json()["items"]
    [reviewed] = [i for i in after if i["id"] == str(run.id)]
    assert reviewed["match"] == target["match"]
    assert reviewed["match"]["verdict"] == "miss"
    assert reviewed["match"]["critical_error"] is True


async def test_ac3_reviewed_filter(client: httpx.AsyncClient, ws: Workspace) -> None:
    done = await seed(ws, verdict="miss")
    open_ = await seed(ws, verdict="partial")
    pending = await seed(ws, verdict=None)
    assert (
        await client.post(review_url(done.id), json={"note": NOTE}, headers=ws.headers())
    ).status_code == 200

    async def ids(query: str) -> set[str]:
        r = await client.get(f"{SAMPLES}{query}", headers=ws.headers())
        assert r.status_code == 200, r.text
        return {i["id"] for i in r.json()["items"]}

    assert await ids("?reviewed=true") == {str(done.id)}
    assert await ids("?reviewed=false") == {str(open_.id), str(pending.id)}
    assert await ids("") == {str(done.id), str(open_.id), str(pending.id)}
    items = (await client.get(SAMPLES, headers=ws.headers())).json()["items"]
    flags = {i["id"]: (i["reviewed"], i["review_note"]) for i in items}
    assert flags[str(done.id)] == (True, NOTE)
    assert flags[str(open_.id)] == (False, None)


async def test_ac4_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    run = await seed(ws, verdict="miss")
    pending = await seed(ws, verdict=None)
    h = ws.headers()

    missing = await client.post(review_url(uuid.uuid4()), json={"note": NOTE}, headers=h)
    assert missing.status_code == 404
    assert missing.json()["details"]["code"] == "accuracy_sample_not_found"

    not_compared = await client.post(review_url(pending.id), json={"note": NOTE}, headers=h)
    assert not_compared.status_code == 409
    assert not_compared.json()["details"]["code"] == "accuracy_sample_not_compared"

    for bad in ("", "   ", "x" * 2001):
        r = await client.post(review_url(run.id), json={"note": bad}, headers=h)
        assert r.status_code == 422, bad[:5]
    assert (await client.post(review_url(run.id), json={}, headers=h)).status_code == 422
    assert (
        await client.post(review_url(run.id), json={"note": "x" * 2000}, headers=h)
    ).status_code == 200

    for role in (Role.VIEWER,):
        denied = await client.post(
            review_url(run.id), json={"note": NOTE}, headers=await ws.add_member(role)
        )
        assert denied.status_code == 403, role


async def test_ac5_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    run = await seed(ws, verdict="miss")
    cross = await client.post(review_url(run.id), json={"note": NOTE}, headers=other_ws.headers())
    assert cross.status_code == 404
    listed = await client.get(SAMPLES, headers=other_ws.headers())
    assert listed.json()["items"] == []
    mine = (await client.get(SAMPLES, headers=ws.headers())).json()["items"]
    assert mine[0]["reviewed"] is False
