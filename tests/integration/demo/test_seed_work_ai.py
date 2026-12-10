"""Seed module `work_ai` (#272): tasks, screenings, AI skills and samples on the demo workspaces."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import clock
from app.seed.demo import DemoClient, DemoReport, DemoSeedError, DemoWorld
from app.seed.modules.base import DemoWorkspace
from app.seed.modules.runner import SKIPPED, EventMarkers, run_modules
from app.seed.modules.work_ai import (
    CLEARED_PARTY,
    PENDING_PARTY,
    SAMPLES,
    SKILLS,
    TASKS,
    WorkAiSeed,
)
from app.seed.modules.workspaces import resolve_workspaces
from tests.integration.screening.conftest import _clear_lists


class _NoMarkers:
    """Never seeded, so a run really re-runs the module."""

    async def is_seeded(self, ws: DemoWorkspace, module_key: str) -> bool:
        return False

    async def mark(self, ws: DemoWorkspace, module_key: str, created: int) -> None:
        return None


async def _run(world: DemoWorld) -> dict[str, dict[str, int]]:
    workspaces = await resolve_workspaces(world.sessions)
    return await run_modules(
        world, workspaces, modules=[WorkAiSeed], markers=_NoMarkers(), now=None
    )


async def _client(world: DemoWorld, key: str) -> DemoClient:
    ws = {w.key: w for w in await resolve_workspaces(world.sessions)}[key]
    return world.client(ws.org, ws.prefix)


async def _mine(api: DemoClient) -> dict[str, dict[str, Any]]:
    titles = {t.title for t in TASKS}
    items = (await api.get("tasks", limit=200))["items"]
    return {t["title"]: t for t in items if t["title"] in titles}


async def test_ac1_tasks_per_workspace(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    for key, min_users in (("meridian", 3), ("nordhafen", 2)):
        api = await _client(demo_world, key)
        try:
            mine = await _mine(api)
            assert len(mine) == 8
            assert {t["title"]: t["status"] for t in mine.values()} == {
                t.title: t.status for t in TASKS
            }
            assert len({t["assignee_user_id"] for t in mine.values()}) >= min_users
            assert sorted(t["title"] for t in mine.values() if t["overdue"]) == sorted(
                [TASKS[0].title, TASKS[1].title]
            )
            zone = ZoneInfo((await api.get("workspace"))["timezone"])
            today = clock.now().astimezone(zone).date()  # the workspace's today, not UTC's
            due_today = [
                t
                for t in mine.values()
                if datetime.fromisoformat(t["due_at"]).astimezone(zone).date() == today
            ]
            assert len(due_today) == 2
            checked = mine[TASKS[6].title]
            assert (checked["checklist_done"], checked["checklist_total"]) == (2, 3)
            assert [i["done"] for i in checked["checklist"]] == [True, True, False]
            kinds = {t["subject_type"] for t in mine.values()}
            assert {"shipment", "party"} <= kinds
            # My tasks (open) reflect them for an assignee.
            first = mine[TASKS[0].title]
            open_tasks = (
                await api.get("tasks", limit=200, assignee=first["assignee_user_id"], open=True)
            )["items"]
            assert TASKS[0].title in {t["title"] for t in open_tasks}
            assert (await api.get("me/nav-counts"))["tasks"] >= 0
            audit = (await api.get("audit", subject_type="task", subject_id=first["id"]))["items"]
            assert audit
            assert {r["actor_type"] for r in audit} == {"human"}
            assert all(r["actor_id"] for r in audit)
        finally:
            await api.http.aclose()


async def test_ac2_ac5_rerun_creates_nothing_and_leaves_ai_switches(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    api = await _client(demo_world, "meridian")
    try:
        features_before = await api.get("ai/features")
        assert await _run(demo_world) == {
            "work_ai": {"meridian": 0, "nordhafen": 0, "harbourline": 0, "lakeshore": 0}
        }


        assert await _run(demo_world) == {"work_ai": {"meridian": 0, "nordhafen": 0}}
        assert await api.get("ai/features") == features_before

        parties = {
            p["legal_name"]: p
            for p in (await api.get("parties", limit=200, include_inactive=True))["items"]
        }
        pending = parties[PENDING_PARTY]
        cleared = parties[CLEARED_PARTY]
        items = (await api.get("screenings", limit=200))["items"]
        by_party = {s["party_id"]: s for s in items}
        assert by_party[pending["id"]]["status"] == "potential_match"
        assert by_party[pending["id"]]["pending_count"] == 1
        assert by_party[cleared["id"]]["status"] == "potential_match"
        assert by_party[cleared["id"]]["pending_count"] == 0
        unresolved = (await api.get("screenings", limit=200, unresolved=True))["items"]
        assert [s["party_id"] for s in unresolved] == [pending["id"]]

        detail = await api.get(f"screenings/{by_party[cleared['id']]['id']}")
        [match] = detail["matches"]
        assert match["status"] == "cleared"
        assert match["listed_name"] == "Zorvanthe Petrotrade LLC"
        owner = next(m for m in await api.get("workspace/members") if m["role"] == "owner")
        assert match["decided_by"] == owner["user_id"]
        [open_match] = (await api.get(f"screenings/{by_party[pending['id']]['id']}"))["matches"]
        assert open_match["status"] == "pending"
        assert open_match["listed_name"] == "Zorvanthe Petrotrade LLC"
    finally:
        await api.http.aclose()


async def test_task_resume_restores_a_lost_step(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    api = await _client(demo_world, "meridian")
    try:
        task = (await _mine(api))[TASKS[3].title]
        assert task["status"] == "waiting_external"
        await api.patch(f"tasks/{task['id']}", {"status": "open"}, task["version"])
        # The ticked checklist item is lost too.
        checked = (await _mine(api))[TASKS[6].title]
        item = checked["checklist"][0]
        await api.call(
            "PATCH",
            f"tasks/{checked['id']}/checklist-items/{item['id']}",
            {"done": False},
            headers={"If-Match": f'W/"{checked["version"]}"'},
        )
        assert (await _run(demo_world)) == {
            "work_ai": {"meridian": 0, "nordhafen": 0, "harbourline": 0, "lakeshore": 0}
        }


        assert (await _run(demo_world)) == {"work_ai": {"meridian": 0, "nordhafen": 0}}
        mine = await _mine(api)
        assert mine[TASKS[3].title]["status"] == "waiting_external"
        assert mine[TASKS[6].title]["checklist_done"] == 2
    finally:
        await api.http.aclose()


async def test_ac3_skills(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    api = await _client(demo_world, "meridian")
    try:
        skills = {s["name"]: s for s in await api.get("skills")}
        assert set(skills) == {s["name"] for s in SKILLS}
        details = {n: await api.get(f"skills/{s['id']}") for n, s in skills.items()}
        for detail in details.values():
            assert [v["version_no"] for v in detail["versions"]] == [1, 2]
            assert detail["active_version_id"] == detail["versions"][0]["id"]
            assert detail["versions"][0]["status"] == "active"
            assert detail["versions"][0]["eval_status"] == "passed"
        rolled = details["Cut-off watch"]
        assert [v["status"] for v in rolled["versions"]] == ["active", "retired"]
        assert rolled["versions"][1]["eval_status"] == "passed"
        other = details["Supplier follow-up"]
        assert [v["status"] for v in other["versions"]] == ["active", "draft"]
        assert other["versions"][1]["eval_status"] == "not_run"
        audit = (await api.get("audit", subject_type="skill", subject_id=rolled["id"]))["items"]
        assert sum("rolled back" in r["summary"].lower() for r in audit) == 1
        assert {r["actor_type"] for r in audit} == {"human"}
        # Skills are not tied to the importer workspace.
        nordhafen = await _client(demo_world, "nordhafen")
        try:
            assert await nordhafen.get("skills") == []
        finally:
            await nordhafen.http.aclose()
    finally:
        await api.http.aclose()


async def test_ac4_samples(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    api = await _client(demo_world, "meridian")
    try:
        purposes = [s["purpose"] for s in SAMPLES]
        items = (await api.get("samples", limit=200))["items"]
        mine = {s["purpose"]: s for s in items if s["purpose"] in purposes}
        assert [mine[p]["status"] for p in purposes] == ["requested", "dispatched", "converted"]
        converted = mine[purposes[2]]
        assert converted["feedback_outcome"] == "approved"
        assert converted["quotation_id"]
        assert converted["quotation_ref"]
        assert mine[purposes[1]]["tracking_number"] == "SYN-MER-0002"
        quotation = await api.get(f"orders/quotations/{converted['quotation_id']}")
        assert quotation["status"] == "draft"
        assert (quotation["customer_id"], len(quotation["lines"])) == (
            converted["customer_id"],
            1,
        )
        audit = (await api.get("audit", subject_type="sample", subject_id=converted["id"]))["items"]
        assert {r["actor_type"] for r in audit} == {"human"}
        # Importers get no samples.
        nordhafen = await _client(demo_world, "nordhafen")
        try:
            theirs = (await nordhafen.get("samples", limit=200))["items"]
            assert not {s["purpose"] for s in theirs} & set(purposes)
        finally:
            await nordhafen.http.aclose()
    finally:
        await api.http.aclose()


async def test_the_module_loads_the_synthetic_list_itself(
    demo: list[DemoReport],
    demo_world: DemoWorld,
    api_sessions: async_sessionmaker[AsyncSession],
) -> None:
    """No list loaded (as on a fresh stack before the first refresh): the module loads the
    synthetic one and screens, rather than skipping and being marked done."""
    await _clear_lists(api_sessions)
    assert await _run(demo_world) == {
        "work_ai": {"meridian": 0, "nordhafen": 0, "harbourline": 0, "lakeshore": 0}
    }


    assert await _run(demo_world) == {"work_ai": {"meridian": 0, "nordhafen": 0}}
    api = await _client(demo_world, "meridian")
    try:
        lists = (await api.get("screening-lists"))["lists"]
        assert [x["list_code"] for x in lists if x["current"]] == ["fake"]
        parties = (await api.get("parties", limit=200, include_inactive=True))["items"]
        by_name = {p["legal_name"]: p for p in parties}
        for name in (PENDING_PARTY, CLEARED_PARTY):
            history = (await api.get(f"parties/{by_name[name]['id']}/screenings"))["items"]
            assert len(history) == 1
    finally:
        await api.http.aclose()


async def test_real_markers_are_written_only_by_a_complete_run(
    demo: list[DemoReport],
    demo_world: DemoWorld,
    api_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspaces = await resolve_workspaces(demo_world.sessions)
    meridian = next(w for w in workspaces if w.key == "meridian")
    markers = EventMarkers(demo_world)
    # The demo seed already ran the module with the real markers: nothing runs again.
    assert await markers.is_seeded(meridian, "work_ai")
    assert await run_modules(demo_world, workspaces, modules=[WorkAiSeed]) == {
        "work_ai": {
            "meridian": SKIPPED,
            "nordhafen": SKIPPED,
            "harbourline": SKIPPED,
            "lakeshore": SKIPPED,
        }


        "work_ai": {"meridian": SKIPPED, "nordhafen": SKIPPED}
    }

    class Probe(WorkAiSeed):
        key = f"work_ai_probe_{uuid.uuid4().hex[:8]}"

    class _NoFakes:
        allows_fakes = False

    # No list and no fakes allowed: the run fails loudly and leaves no marker behind.
    await _clear_lists(api_sessions)
    monkeypatch.setattr("app.seed.modules.work_ai.get_settings", lambda: _NoFakes())
    with pytest.raises(DemoSeedError, match="no screening list"):
        await run_modules(demo_world, workspaces, modules=[Probe], only={Probe.key})
    assert not await markers.is_seeded(meridian, Probe.key)

    # With fakes allowed again the next run finishes the job and only then writes the marker.
    monkeypatch.undo()
    done = await run_modules(demo_world, workspaces, modules=[Probe], only={Probe.key})
    assert done == {Probe.key: {"meridian": 0, "nordhafen": 0, "harbourline": 0, "lakeshore": 0}}


    assert done == {Probe.key: {"meridian": 0, "nordhafen": 0}}
    assert await markers.is_seeded(meridian, Probe.key)
