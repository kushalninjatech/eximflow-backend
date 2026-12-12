"""Seed module `customs` (#267): broker jobs, checklists and declarations on the demo workspaces."""

from __future__ import annotations

from typing import Any

import pytest

from app.seed.demo import DemoClient, DemoReport, DemoWorld
from app.seed.modules.base import DemoWorkspace
from app.seed.modules.customs import CustomsSeed
from app.seed.modules.runner import run_modules
from app.seed.modules.workspaces import resolve_workspaces


class _NoMarkers:
    """Never seeded, so a run really re-runs the module (the rerun must still create nothing)."""

    async def is_seeded(self, ws: DemoWorkspace, module_key: str) -> bool:
        return False

    async def mark(self, ws: DemoWorkspace, module_key: str, created: int) -> None:
        return None


async def _workspaces(world: DemoWorld) -> dict[str, DemoWorkspace]:
    return {w.key: w for w in await resolve_workspaces(world.sessions)}


async def _declarations(api: DemoClient) -> list[dict[str, Any]]:
    page = await api.get("customs-declarations", limit=200)
    return list(page["items"])


async def test_ac1_meridian_declarations_and_jobs(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    ws = (await _workspaces(demo_world))["meridian"]
    api = demo_world.client(ws.org, ws.prefix)
    try:
        declarations = [d for d in await _declarations(api) if d["trade_direction"] == "export"]
        assert len(declarations) == 3
        by_status = {d["status"]: d for d in declarations}
        assert set(by_status) == {"draft", "filed", "cleared"}
        assert len(by_status["filed"]["events"]) >= 2
        shipments = {s["ref"]: s for s in (await api.get("shipments", limit=200))["items"]}
        jobs = [
            await api.get(f"shipments/{shipments[ref]['id']}/customs-job")
            for ref in ("EXP-0401", "EXP-0402", "EXP-0403")
        ]
        assert all(j["exists"] for j in jobs)
        approved = [j for j in jobs if j["checklist_status"] == "approved"]
        assert len(approved) == 2
    finally:
        await api.http.aclose()


@pytest.mark.parametrize("key", ["nordhafen", "lakeshore"])
async def test_ac2_import_declarations_link_import_shipments(
    demo: list[DemoReport], demo_world: DemoWorld, key: str
) -> None:
    workspaces = await _workspaces(demo_world)
    if key not in workspaces:
        pytest.skip(f"{key} is seeded by #242")
    ws = workspaces[key]
    api = demo_world.client(ws.org, ws.prefix)
    try:
        declarations = await _declarations(api)
        assert len(declarations) == 2
        assert {d["status"] for d in declarations} == {"filed", "cleared"}
        shipments = {s["id"]: s for s in (await api.get("shipments", limit=200))["items"]}
        for d in declarations:
            assert d["trade_direction"] == "import"
            assert shipments[d["shipment_id"]]["trade_direction"] == "import"
    finally:
        await api.http.aclose()


async def test_ac3_ac4_types_come_from_the_pack(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    for key, ws in (await _workspaces(demo_world)).items():
        api = demo_world.client(ws.org, ws.prefix)
        try:
            declarations = await _declarations(api)
            offered = {
                (t["code"], t["direction"]) for t in await api.get("customs-declaration-types")
            }
            for d in declarations:
                assert (d["type_code"], d["trade_direction"]) in offered, key
            if key in {"harbourline", "gulfgate"}:
                has_export_type = any(direction == "export" for _, direction in offered)
                assert bool(declarations) == has_export_type
        finally:
            await api.http.aclose()


async def test_ac5_rerun_creates_nothing_and_records_are_audited(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    workspaces = list((await _workspaces(demo_world)).values())
    report = await run_modules(
        demo_world, workspaces, only={"customs"}, modules=[CustomsSeed], markers=_NoMarkers()
    )
    assert set(report["customs"].values()) == {0}
    ws = (await _workspaces(demo_world))["meridian"]
    api = demo_world.client(ws.org, ws.prefix)
    try:
        declaration = (await _declarations(api))[0]
        audit = await api.get(
            "audit", subject_type="customs_declaration", subject_id=declaration["id"]
        )
        assert audit["items"]
        assert all(e["actor_id"] is not None and e["actor_type"] == "human" for e in audit["items"])
    finally:
        await api.http.aclose()
