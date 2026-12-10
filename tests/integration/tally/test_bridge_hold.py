"""The Tally bridge of a held workspace (#747, ADR 0761): it still authenticates, is handed no
work and its results are parked as a timer, applied on the first dispatch after release. All data
is synthetic."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import structlog
from structlog.testing import capture_logs

from app.core import clock, copy
from app.core.platform_ops_constants import PlatformHold
from app.services.tally import hooks
from app.services.timer_dispatch_service import TimerDispatchService
from app.services.timer_handlers import default_registry
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import Workspace
from tests.integration.payments.support import customer
from tests.integration.tally.support import (
    BRIDGE,
    bridge,
    created,
    ctx,
    execute,
    lease,
    new_key,
    ready,
    reconcile,
    register,
    scalar,
)

HOLD = PlatformHold.SUSPENDED
PARKED = "SELECT count(*) FROM timers WHERE kind = 'tally.parked_result'"
EVENTS = "SELECT count(*) FROM domain_events WHERE type = 'tally.job_reported'"
PENDING = PARKED + " AND status = 'pending'"


async def _hold(ws: Workspace) -> None:
    await WorkspaceHoldService(ws.sessions).hold(
        ws.tenant_id, HOLD, reason="synthetic", actor_label="ops:test"
    )


async def _release(ws: Workspace) -> None:
    await WorkspaceHoldService(ws.sessions).release(
        ws.tenant_id, expected=HOLD, note=None, actor_label="ops:test"
    )


async def _fire(ws: Workspace) -> int:
    service = TimerDispatchService(ws.sessions, default_registry())
    return (await service.fire_due(ctx(ws), now=clock.now())).fired


def _fresh_hook_log(monkeypatch: pytest.MonkeyPatch) -> None:
    """The hook's logger may be cached by an earlier test, which capture_logs cannot see."""
    monkeypatch.setattr(hooks, "log", structlog.get_logger("tally.hooks"))


async def _leased(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, dict[str, Any]]:
    """Sync on, one customer queued as a ledger and leased to the bridge."""
    token = await ready(client, ws)
    await customer(client, ws)
    await reconcile(ws)
    [job] = (await lease(client, token))["jobs"]
    return token, job


async def _writes(ws: Workspace) -> tuple[int, int, int]:
    return (
        await scalar(ws, "SELECT count(*) FROM audit_log"),
        await scalar(ws, "SELECT count(*) FROM domain_events"),
        await scalar(ws, "SELECT count(*) FROM tally_sync_items WHERE status <> 'leased'"),
    )


async def _post(
    client: httpx.AsyncClient, token: str, job_id: str, items: list[dict[str, Any]]
) -> httpx.Response:
    return await client.post(
        f"{BRIDGE}/jobs/{job_id}/result", json={"items": items}, headers=bridge(token)
    )


async def test_held_lease_hands_out_nothing(client: httpx.AsyncClient, ws: Workspace) -> None:
    token, job = await _leased(client, ws)
    await execute(
        ws,
        "UPDATE tally_jobs SET lease_expires_at = now() - interval '1 hour' WHERE id = :id",
        id=job["id"],
    )
    before = await scalar(
        ws, "SELECT lease_expires_at::text FROM tally_jobs WHERE id = :id", id=job["id"]
    )
    await customer(client, ws)
    await reconcile(ws)
    jobs_before = await scalar(ws, "SELECT count(*) FROM tally_jobs")
    await _hold(ws)
    r = await client.get(f"{BRIDGE}/jobs", headers=bridge(token))
    assert r.status_code == 200
    assert r.json() == {"jobs": [], "poll_after_s": 300}
    row = await scalar(
        ws,
        "SELECT status || '|' || lease_expires_at::text FROM tally_jobs WHERE id = :id",
        id=job["id"],
    )
    assert row == f"leased|{before}"
    assert await scalar(ws, "SELECT count(*) FROM tally_jobs") == jobs_before
    assert await scalar(ws, "SELECT count(*) FROM tally_sync_items WHERE job_id IS NULL") >= 1


async def test_held_result_is_parked(client: httpx.AsyncClient, ws: Workspace) -> None:
    token, job = await _leased(client, ws)
    [item] = job["items"]
    await _hold(ws)
    before = await _writes(ws)
    r = await _post(client, token, job["id"], [created(item["id"])])
    assert r.status_code == 200
    body = r.json()
    assert body["parked"] is True
    assert body["released"] == []
    assert body["items"] == [{"id": item["id"], "status": "leased"}]
    assert await scalar(ws, PARKED) == 1
    assert await scalar(ws, PENDING) == 1
    assert await _writes(ws) == before
    assert await scalar(ws, "SELECT status FROM tally_jobs WHERE id = :id", id=job["id"]) == (
        "leased"
    )
    again = await _post(client, token, job["id"], [created(item["id"])])
    assert again.status_code == 200
    assert again.json() == body
    assert await scalar(ws, PARKED) == 1
    other = await _post(client, token, job["id"], [created(item["id"], tally_id="999")])
    assert other.status_code == 409
    assert other.json()["details"]["code"] == "job_already_reported"
    assert await scalar(ws, PARKED) == 1


async def test_parked_result_applied_after_release(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _leased(client, ws)
    [item] = job["items"]
    reported = await scalar(ws, EVENTS)
    await _hold(ws)
    await _post(client, token, job["id"], [created(item["id"])])
    assert await _fire(ws) == 0  # the hold keeps the timer waiting
    assert await scalar(ws, PENDING) == 1
    await _release(ws)
    # The parked result is not applied yet: nothing is leased again meanwhile.
    await execute(
        ws,
        "UPDATE tally_jobs SET lease_expires_at = now() - interval '1 hour' WHERE id = :id",
        id=job["id"],
    )
    waiting = await client.get(f"{BRIDGE}/jobs", headers=bridge(token))
    assert waiting.json() == {"jobs": [], "poll_after_s": 10}
    assert await scalar(ws, "SELECT status FROM tally_jobs WHERE id = :id", id=job["id"]) == (
        "leased"
    )
    assert await _fire(ws) >= 1
    assert await scalar(ws, PENDING) == 0
    assert await scalar(ws, PARKED + " AND status = 'fired'") == 1
    assert await scalar(
        ws, "SELECT status FROM tally_sync_items WHERE id = :id", id=item["id"]
    ) == ("succeeded")
    assert await scalar(ws, "SELECT status FROM tally_jobs WHERE id = :id", id=job["id"]) == (
        "completed"
    )
    assert await scalar(ws, EVENTS) == reported + 1
    after = await client.get(f"{BRIDGE}/jobs", headers=bridge(token))
    assert after.json()["poll_after_s"] != 10


async def test_parked_result_dropped_when_stale(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_hook_log(monkeypatch)
    token, job = await _leased(client, ws)
    stranger = "0193a9f0-1c00-7000-8000-0000000000ff"
    await _hold(ws)
    assert (await _post(client, token, job["id"], [created(stranger)])).json()["parked"] is True
    await _release(ws)
    before = await _writes(ws)
    with capture_logs() as logs:
        await _fire(ws)
    assert [e["job_id"] for e in logs if e["event"] == "tally_parked_result_dropped"] == [job["id"]]
    assert await scalar(ws, PARKED + " AND status = 'fired'") == 1
    assert await _writes(ws) == before
    assert await scalar(ws, "SELECT status FROM tally_jobs WHERE id = :id", id=job["id"]) == (
        "leased"
    )


async def test_parked_result_dropped_when_job_completed_otherwise(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_hook_log(monkeypatch)
    token, job = await _leased(client, ws)
    [item] = job["items"]
    await _hold(ws)
    await _post(client, token, job["id"], [created(item["id"])])
    await execute(
        ws,
        "UPDATE tally_jobs SET status = 'completed', result_digest = 'other', "
        "result_summary = '{}'::jsonb WHERE id = :id",
        id=job["id"],
    )
    await _release(ws)
    with capture_logs() as logs:
        await _fire(ws)
    assert [e["job_id"] for e in logs if e["event"] == "tally_parked_result_dropped"] == [job["id"]]
    assert await scalar(ws, PARKED + " AND status = 'fired'") == 1
    assert await scalar(
        ws, "SELECT status FROM tally_sync_items WHERE id = :id", id=item["id"]
    ) == ("leased")


async def test_held_bridge_auth_errors_unchanged(client: httpx.AsyncClient, ws: Workspace) -> None:
    token, job = await _leased(client, ws)
    [item] = job["items"]
    other = str((await new_key(client, ws, "Second PC"))["token"])
    await register(client, other, machine="OTHER-PC")
    await _hold(ws)
    for headers in ({}, bridge("eftb_nope_nope")):
        r = await client.get(f"{BRIDGE}/jobs", headers=headers)
        assert r.status_code == 401
        assert "hold" not in r.text
        assert "suspend" not in r.text.lower()
    r = await _post(client, other, job["id"], [created(item["id"])])
    assert r.status_code == 404
    assert copy.TALLY["job_not_found"] in r.text
    assert await scalar(ws, PARKED) == 0
    assert (await client.get(f"{BRIDGE}/jobs", headers=bridge(token))).status_code == 200


async def test_hold_on_a_does_not_touch_b_bridge(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    token_a, job_a = await _leased(client, ws)
    token_b, job_b = await _leased(client, other_ws)
    [item_a] = job_a["items"]
    [item_b] = job_b["items"]
    await _hold(ws)
    parked = await _post(client, token_a, job_a["id"], [created(item_a["id"])])
    assert parked.json()["parked"] is True
    assert await scalar(ws, PENDING) == 1  # A has a pending parked timer; B must not notice
    await customer(client, other_ws)
    await reconcile(other_ws)
    leased_b = await lease(client, token_b)
    assert leased_b["poll_after_s"] != 10
    assert len(leased_b["jobs"]) == 1
    live = await _post(client, token_b, job_b["id"], [created(item_b["id"])])
    assert live.status_code == 200
    assert live.json()["parked"] is False
    assert [i["status"] for i in live.json()["items"]] == ["succeeded"]
    assert await scalar(ws, PARKED) == 1
    assert await scalar(other_ws, PARKED) == 0
    await _release(ws)
    await _fire(ws)
    await _fire(other_ws)
    assert await scalar(
        ws, "SELECT status FROM tally_sync_items WHERE id = :id", id=item_a["id"]
    ) == ("succeeded")
    assert await scalar(
        other_ws, "SELECT status FROM tally_jobs WHERE id = :id", id=job_b["id"]
    ) == ("completed")


async def test_unheld_bridge_unchanged(client: httpx.AsyncClient, ws: Workspace) -> None:
    token, job = await _leased(client, ws)
    [item] = job["items"]
    r = await _post(client, token, job["id"], [created(item["id"])])
    assert r.status_code == 200
    assert r.json()["parked"] is False
    assert [i["status"] for i in r.json()["items"]] == ["succeeded"]
    assert await scalar(ws, PARKED) == 0
    assert (await lease(client, token))["poll_after_s"] != 300


async def test_second_hold_after_dropped_result_parks_again(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    token, job = await _leased(client, ws)
    [item] = job["items"]
    stranger = "0193a9f0-1c00-7000-8000-0000000000ff"
    await _hold(ws)
    await _post(client, token, job["id"], [created(stranger)])
    await _release(ws)
    await _fire(ws)  # dropped as stale; the timer is fired
    assert await scalar(ws, PARKED + " AND status = 'fired'") == 1
    await _hold(ws)
    before = await _writes(ws)
    r = await _post(client, token, job["id"], [created(item["id"])])
    assert r.status_code == 200
    assert r.json()["parked"] is True
    assert await scalar(ws, PARKED) == 1  # same dedupe key, brought back
    assert await scalar(ws, PENDING) == 1
    assert await _writes(ws) == before
    other = await _post(client, token, job["id"], [created(item["id"], tally_id="999")])
    assert other.status_code == 409
    assert other.json()["details"]["code"] == "job_already_reported"
    await _release(ws)
    await _fire(ws)
    assert await scalar(
        ws, "SELECT status FROM tally_sync_items WHERE id = :id", id=item["id"]
    ) == ("succeeded")
    assert await scalar(ws, "SELECT status FROM tally_jobs WHERE id = :id", id=job["id"]) == (
        "completed"
    )


async def test_parked_result_redelivery_changes_nothing(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fresh_hook_log(monkeypatch)
    token, job = await _leased(client, ws)
    [item] = job["items"]
    await _hold(ws)
    await _post(client, token, job["id"], [created(item["id"])])
    await _release(ws)
    await _fire(ws)
    applied = await _writes(ws)
    # The timer is delivered a second time.
    await execute(ws, "UPDATE timers SET status = 'pending' WHERE kind = 'tally.parked_result'")
    with capture_logs() as logs:
        await _fire(ws)
    assert not [e for e in logs if e["event"] == "tally_parked_result_dropped"]
    assert await _writes(ws) == applied
    # The bridge re-posts after it was applied: the stored answer comes back, nothing is written.
    again = await _post(client, token, job["id"], [created(item["id"])])
    assert again.status_code == 200
    assert again.json()["parked"] is False
    assert await _writes(ws) == applied
