"""Shadow mode on the real database (ADR 0212): the switches API with modes, the accuracy
dashboard's permissions and validation, tenant isolation of the new tables, accuracy history with
AI off, retention, partitions and the metrics reader autonomy gates use."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core import clock
from app.core.config import get_settings
from app.core.constants import Role
from app.core.ids import new_id
from app.core.shadow import ShadowJob
from app.db.session import tenant_session
from app.models.shadow import AIJobMetricDaily, ShadowMatch, ShadowRun
from app.repositories.shadow import ShadowRepositories
from app.services.shadow.compare import ShadowCompareService, ShadowSettings
from app.services.shadow.reader import DbShadowMetrics
from tests.integration.conftest import Workspace
from tests.integration.shadow.support import ACCURACY, FEATURES, accuracy_of, metrics, sys_ctx


@pytest.fixture
def deployment(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def set_env(**env: str) -> None:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()

    yield set_env
    monkeypatch.undo()
    get_settings.cache_clear()


async def seed(
    ws: Workspace,
    *,
    job: ShadowJob = ShadowJob.FOLLOW_UPS,
    at: datetime | None = None,
    verdict: str | None = "match",
    critical: bool = False,
    action_type: str | None = "send_reminder",
    recipient_class: str | None = "regular_forwarder",
    output: dict[str, Any] | None = None,
) -> ShadowRun:
    created = at or clock.now() - timedelta(hours=2)
    run = ShadowRun(
        id=new_id(),
        created_at=created,
        tenant_id=ws.tenant_id,
        job=job.value,
        subject_type="shipment",
        subject_id=uuid.uuid4(),
        action_type=action_type,
        recipient_class=recipient_class,
        output=output or {"summary": "Synthetic reminder"},
        context={},
        ai_run_ids=[],
        dedupe_key=f"seed:{uuid.uuid4()}",
        observe_until=created + timedelta(days=1),
        status="compared" if verdict else "pending",
    )
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(run)
        await s.flush()
        if verdict:
            s.add(
                ShadowMatch(
                    tenant_id=ws.tenant_id,
                    shadow_run_id=run.id,
                    run_created_at=created,
                    job=job.value,
                    action_type=action_type,
                    recipient_class=recipient_class,
                    verdict=verdict,
                    critical_error=critical,
                    field_scores={},
                    fields_scored=0,
                    fields_matched=0,
                    details={},
                )
            )
    return run


async def rollup(ws: Workspace) -> None:
    await ShadowCompareService(ws.sessions).rollup_tenant(sys_ctx(ws), now=clock.now())


# ---------------------------------------------------------------- the switches API


async def test_modes_through_the_switches_api(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.put(f"{FEATURES}/smart_inbox", json={"mode": "shadow"}, headers=ws.headers())
    assert r.status_code == 200, r.text
    inbox = next(f for f in r.json()["features"] if f["key"] == "smart_inbox")
    assert (inbox["enabled"], inbox["mode"], inbox["workspace_mode"]) == (False, "shadow", "shadow")
    assert inbox["reason"] == "shadow_for_workspace"
    assert inbox["mode_label"] == "Measuring in the background"
    assert inbox["shadow_supported"] is True
    purser = next(f for f in r.json()["features"] if f["key"] == "purser")
    assert purser["shadow_supported"] is False
    # The wording rule covers what people read, not machine keys (`external_agents`, #138).
    for f in r.json()["features"]:
        for field, value in f.items():
            if field != "key" and isinstance(value, str):
                assert "agent" not in value.lower(), (f["key"], field)

    refused = await client.put(f"{FEATURES}/purser", json={"mode": "shadow"}, headers=ws.headers())
    assert refused.status_code == 409
    assert refused.json()["details"]["code"] == "ai_shadow_unsupported"
    conflict = await client.put(
        f"{FEATURES}/smart_inbox", json={"enabled": False, "mode": "on"}, headers=ws.headers()
    )
    assert conflict.status_code == 400
    assert conflict.json()["details"]["code"] == "ai_mode_conflict"
    empty = await client.put(f"{FEATURES}/smart_inbox", json={}, headers=ws.headers())
    assert empty.status_code == 400
    bad = await client.put(f"{FEATURES}/smart_inbox", json={"mode": "maybe"}, headers=ws.headers())
    assert bad.status_code == 422
    viewer = await ws.add_member(Role.VIEWER)
    denied = await client.put(f"{FEATURES}/smart_inbox", json={"mode": "on"}, headers=viewer)
    assert denied.status_code == 403

    audit = await client.get("/api/v1/audit?subject_type=ai_feature", headers=ws.headers())
    assert audit.status_code == 200, audit.text
    [entry] = audit.json()["items"]
    assert entry["changes"]["mode"] == {"from": "on", "to": "shadow"}
    back = await client.put(f"{FEATURES}/smart_inbox", json={"enabled": True}, headers=ws.headers())
    assert next(f for f in back.json()["features"] if f["key"] == "smart_inbox")["mode"] == "on"


async def test_the_deployment_default_caps_every_workspace(
    client: httpx.AsyncClient, ws: Workspace, deployment: Any
) -> None:
    deployment(AI_DEFAULT_MODE="shadow")
    r = await client.get(FEATURES, headers=ws.headers())
    body = r.json()
    assert (body["mode"], body["deployment_mode"], body["reason"]) == (
        "shadow",
        "shadow",
        "shadow_for_deployment",
    )
    modes = {f["key"]: (f["mode"], f["reason"]) for f in body["features"]}
    assert modes["document_reading"] == ("shadow", "shadow_for_deployment")
    assert modes["purser"] == ("off", "shadow_unsupported")
    # A workspace can't go beyond it.
    up = await client.put(f"{FEATURES}/follow_ups", json={"mode": "on"}, headers=ws.headers())
    assert next(f for f in up.json()["features"] if f["key"] == "follow_ups")["mode"] == "shadow"


async def test_a_paused_allowance_stops_on_but_never_shadow(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """ADR 0214 x ADR 0212: a used-up `pause` allowance turns an `on` feature off; shadow work
    is never billable, so a feature measuring in the background keeps running."""
    from app.core.ai_usage import Meter, usage_key
    from tests.integration.ai_usage.support import record, set_allowance

    await set_allowance(ws, Meter.DOCUMENT_PAGES_READ, 1)
    await record(
        ws, Meter.DOCUMENT_PAGES_READ, 1, usage_key(Meter.DOCUMENT_PAGES_READ, "run", uuid.uuid4())
    )

    def reading(body: dict[str, Any]) -> tuple[str, str, bool]:
        f = next(f for f in body["features"] if f["key"] == "document_reading")
        return f["mode"], f["reason"], f["enabled"]

    paused = await client.get(FEATURES, headers=ws.headers())
    assert reading(paused.json()) == ("off", "allowance_exhausted", False)
    shadow = await client.put(
        f"{FEATURES}/document_reading", json={"mode": "shadow"}, headers=ws.headers()
    )
    assert reading(shadow.json()) == ("shadow", "shadow_for_workspace", False)
    back = await client.put(
        f"{FEATURES}/document_reading", json={"mode": "on"}, headers=ws.headers()
    )
    assert reading(back.json()) == ("off", "allowance_exhausted", False)


# ---------------------------------------------------------------- the accuracy dashboard


async def test_accuracy_readers_and_sample_permissions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await seed(ws)
    await rollup(ws)
    for role in (Role.VIEWER, Role.OPS, Role.FINANCE):
        h = await ws.add_member(role)
        assert (await client.get(ACCURACY, headers=h)).status_code == 200, role
        samples = await client.get(f"{ACCURACY}/follow_ups/samples", headers=h)
        assert samples.status_code == 403, role
    admin = await ws.add_member(Role.ADMIN)
    page = await client.get(f"{ACCURACY}/follow_ups/samples", headers=admin)
    assert page.status_code == 200, page.text
    assert len(page.json()["items"]) == 1
    unknown = await client.get(f"{ACCURACY}/nonsense/samples", headers=ws.headers())
    assert unknown.status_code == 422
    backwards = await client.get(
        ACCURACY, params={"from": "2026-12-02", "to": "2026-12-01"}, headers=ws.headers()
    )
    assert backwards.status_code == 400
    assert backwards.json()["details"]["code"] == "accuracy_bad_period"
    too_long = await client.get(
        ACCURACY, params={"from": "2024-01-01", "to": "2026-12-01"}, headers=ws.headers()
    )
    assert too_long.status_code == 400
    assert (await client.get(ACCURACY)).status_code == 401


async def test_accuracy_rates_carry_n_and_a_wilson_interval(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for verdict in ("match", "match", "match", "partial", "false_positive", "no_human_action"):
        await seed(ws, verdict=verdict)
    await seed(ws, verdict=None)  # still waiting
    await rollup(ws)
    row = await accuracy_of(client, ws, ShadowJob.FOLLOW_UPS)
    assert (row["runs"], row["compared"], row["pending"]) == (7, 6, 1)
    assert row["verdicts"] == {
        "match": 3,
        "partial": 1,
        "miss": 0,
        "false_positive": 1,
        "no_human_action": 1,
    }
    rate = row["match_rate"]
    assert (rate["n"], rate["successes"], rate["value"]) == (5, 3, 0.6)
    assert rate["lower"] == pytest.approx(0.230724, abs=1e-5)
    assert rate["upper"] == pytest.approx(0.882381, abs=1e-5)
    assert row["field_accuracy"] is None
    [slice_] = row["slices"]
    assert (slice_["action_type"], slice_["recipient_class"]) == (
        "send_reminder",
        "regular_forwarder",
    )
    filtered = await client.get(
        f"{ACCURACY}/follow_ups/samples", params={"verdict": "pending"}, headers=ws.headers()
    )
    assert [i["status"] for i in filtered.json()["items"]] == ["pending"]
    partial = await client.get(
        f"{ACCURACY}/follow_ups/samples", params={"verdict": "partial"}, headers=ws.headers()
    )
    assert [i["match"]["verdict"] for i in partial.json()["items"]] == ["partial"]
    paged = await client.get(
        f"{ACCURACY}/follow_ups/samples", params={"limit": 4}, headers=ws.headers()
    )
    assert len(paged.json()["items"]) == 4
    rest = await client.get(
        f"{ACCURACY}/follow_ups/samples",
        params={"limit": 4, "cursor": paged.json()["next_cursor"]},
        headers=ws.headers(),
    )
    assert len(rest.json()["items"]) == 3
    assert rest.json()["next_cursor"] is None


async def test_history_stays_readable_with_ai_off(client: httpx.AsyncClient, ws: Workspace) -> None:
    await seed(ws, job=ShadowJob.INTAKE_LINKING, action_type=None, recipient_class=None)
    await rollup(ws)
    r = await client.put(f"{FEATURES}/all", json={"enabled": False}, headers=ws.headers())
    assert r.status_code == 200, r.text
    row = await accuracy_of(client, ws, ShadowJob.INTAKE_LINKING)
    assert row["mode"] == "off"
    assert row["match_rate"]["n"] == 1
    samples = await client.get(f"{ACCURACY}/intake_linking/samples", headers=ws.headers())
    assert len(samples.json()["items"]) == 1


# ---------------------------------------------------------------- tenant isolation


async def test_shadow_tables_are_isolated_between_workspaces(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    run = await seed(ws, critical=True)
    await rollup(ws)
    assert await metrics(ws)
    # The other workspace sees nothing, through the API or the database.
    row = await accuracy_of(client, other_ws, ShadowJob.FOLLOW_UPS)
    assert (row["runs"], row["compared"], row["critical_errors"]) == (0, 0, 0)
    page = await client.get(f"{ACCURACY}/follow_ups/samples", headers=other_ws.headers())
    assert page.json()["items"] == []
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        for model in (ShadowRun, ShadowMatch, AIJobMetricDaily):
            assert (await s.execute(select(func.count()).select_from(model))).scalar_one() == 0
    # And can't write into it.
    with pytest.raises(DBAPIError):
        async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
            await s.execute(
                text(
                    "INSERT INTO shadow_matches (id, tenant_id, shadow_run_id, run_created_at, job,"
                    " verdict, critical_error, field_scores, fields_scored, fields_matched, details)"
                    " VALUES (:id, :t, :r, :at, 'follow_ups', 'match', false, '{}', 0, 0, '{}')"
                ),
                {"id": uuid.uuid4(), "t": ws.tenant_id, "r": run.id, "at": run.created_at},
            )


# ---------------------------------------------------------------- retention and partitions


async def test_retention_purges_old_runs_and_their_matches_only(
    ws: Workspace, other_ws: Workspace
) -> None:
    now = clock.now()
    old = await seed(ws, at=now - timedelta(days=200))
    old_other = await seed(other_ws, at=now - timedelta(days=181))
    recent = await seed(ws, at=now - timedelta(days=10))
    await ShadowCompareService(ws.sessions).rollup_tenant(sys_ctx(ws), now=now)
    kept_metrics = len(await metrics(ws))
    service = ShadowCompareService(
        ws.sessions, ShadowSettings(retention=timedelta(days=180), purge_batch=1)
    )
    assert await service.purge(now=now) == 2  # across tenants, in batches
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        left = set((await s.execute(select(ShadowRun.id))).scalars())
        matched = set((await s.execute(select(ShadowMatch.shadow_run_id))).scalars())
    assert left == {recent.id}
    assert matched == {recent.id}  # the old run's match went with it
    assert old.id not in left
    async with tenant_session(sys_ctx(other_ws), other_ws.sessions) as s:
        assert old_other.id not in set((await s.execute(select(ShadowRun.id))).scalars())
    assert len(await metrics(ws)) == kept_metrics  # counts are history, never purged
    assert await service.purge(now=now) == 0


async def test_shadow_runs_are_partitioned_by_month(ws: Workspace) -> None:
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        parents = set(
            (
                await s.execute(
                    text(
                        "SELECT c.relname FROM pg_partitioned_table p"
                        " JOIN pg_class c ON c.oid = p.partrelid"
                    )
                )
            ).scalars()
        )
        with pytest.raises(DBAPIError):
            await s.execute(text("SELECT count(*) FROM shadow_runs_default"))
    assert "shadow_runs" in parents


# ---------------------------------------------------------------- the reader autonomy gates use


async def test_metrics_reader_reports_agreement_and_recent_critical_errors(
    ws: Workspace,
) -> None:
    for verdict, critical in (
        ("match", False),
        ("match", False),
        ("match", False),
        ("miss", True),
        ("no_human_action", False),
    ):
        await seed(ws, verdict=verdict, critical=critical)
    await seed(ws, recipient_class="supplier")  # another pair
    await rollup(ws)
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        reader = DbShadowMetrics(ShadowRepositories.for_session(s))
        a = await reader.agreement(action_type="send_reminder", recipient_class="regular_forwarder")
        none = await reader.agreement(action_type="send_buyer_update", recipient_class="customer")
    assert (a.samples, a.matches, a.no_human_action) == (4, 3, 1)
    assert a.rate.value == 0.75
    assert 0 < a.lower_bound < 0.75
    assert (a.recent, a.critical_errors_recent) == (4, 1)
    assert a.last_critical_at is not None
    assert (none.samples, none.lower_bound, none.critical_errors_recent) == (0, 0.0, 0)
