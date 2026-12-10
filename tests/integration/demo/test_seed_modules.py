"""Seed modules on the container database (#237): after the core, resumable, dev/test only."""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

import pytest

from app.core.exceptions import ConfigError
from app.seed.demo import DemoReport, DemoWorld, seed_demo
from app.seed.modules.base import SeedContext
from app.seed.modules.runner import SKIPPED, run_modules
from app.seed.modules.workspaces import DEMO_WORKSPACES, resolve_workspaces


def _tagged(key: str) -> type:
    class TaggedModule:
        """Reads the core data through the API; only its marker event is written."""

        workspaces: ClassVar[tuple[str, ...]] = ("meridian", "nordhafen")

        async def run(self, ctx: SeedContext) -> int:
            assert await ctx.refs.parties()
            assert (await ctx.refs.users())["owner"]["role"] == "owner"
            return 1

    TaggedModule.key = key  # type: ignore[attr-defined]
    return TaggedModule


def _late(key: str) -> type:
    class LateModule:
        workspaces: ClassVar[tuple[str, ...]] = ("meridian",)

        async def run(self, ctx: SeedContext) -> int:
            assert "EXP-0409" in await ctx.refs.shipments()
            assert await ctx.refs.products()
            assert await ctx.refs.sales_orders()
            return 0

    LateModule.key = key  # type: ignore[attr-defined]
    return LateModule


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Registry with one fresh module: a unique key per test, so no test depends on run order
    or on markers another test left in the shared database."""
    from app.seed import modules

    tagged = _tagged(f"test_tagged_{uuid.uuid4().hex[:8]}")
    monkeypatch.setattr(modules, "MODULES", [tagged])
    return modules.MODULES


async def test_ac1_modules_run_after_core(
    demo: list[DemoReport], demo_world: DemoWorld, registered: Any
) -> None:
    # The container database is shared and already holds the core demo (the `demo` fixture), so
    # a truly empty database cannot be had here; this proves a module runs after the core in
    # the same seed_demo call (the core is a no-op, the module still runs).
    key = registered[0].key
    reports = await seed_demo(demo_world.sessions, world=demo_world)
    assert len(reports) == len(DEMO_WORKSPACES)
    assert all(r.already_seeded for r in reports)  # the core was a no-op
    assert [r.modules for r in reports] == [{key: 1}, {key: 1}, {}, {}, {}]
    # A second run creates nothing: every module reports -1 and the core test still holds.
    again = await seed_demo(demo_world.sessions, world=demo_world)
    assert [r.modules for r in again] == [{key: SKIPPED}, {key: SKIPPED}, {}, {}, {}]


async def test_ac3_new_module_runs_on_seeded_db(
    demo: list[DemoReport], demo_world: DemoWorld, registered: Any
) -> None:
    first_key = registered[0].key
    workspaces = await resolve_workspaces(demo_world.sessions)
    first = await run_modules(demo_world, workspaces, now=None)  # marks the first module
    assert first == {first_key: {"meridian": 1, "nordhafen": 1}}
    late = _late(f"test_late_{uuid.uuid4().hex[:8]}")
    registered.append(late)
    result = await run_modules(demo_world, workspaces, now=None)
    assert result[first_key] == {"meridian": SKIPPED, "nordhafen": SKIPPED}
    assert result[late.key] == {"meridian": 0}
    only = await run_modules(demo_world, workspaces, only={late.key}, now=None)
    assert only == {late.key: {"meridian": SKIPPED}}


async def test_ac7_refuses_outside_dev(
    demo_world: DemoWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Prod:
        allows_fakes = False

    monkeypatch.setattr("app.seed.modules.runner.get_settings", lambda: _Prod())
    with pytest.raises(ConfigError):
        await run_modules(demo_world, await resolve_workspaces(demo_world.sessions), now=None)


def test_registry_lists_the_two_core_workspaces() -> None:
    assert [w.key for w in DEMO_WORKSPACES] == [
        "meridian",
        "nordhafen",
        "harbourline",
        "lakeshore",
        "gulfgate",
    ]
