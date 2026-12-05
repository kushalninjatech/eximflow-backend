"""Seed modules on the container database (#237): after the core, resumable, dev/test only."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

from app.core.exceptions import ConfigError
from app.seed.demo import DemoReport, DemoWorld, seed_demo
from app.seed.modules.base import SeedContext
from app.seed.modules.runner import SKIPPED, run_modules
from app.seed.modules.workspaces import DEMO_WORKSPACES, resolve_workspaces


class TaggedModule:
    """Reads the core data through the API (the shared test database must stay unchanged)."""

    key: ClassVar[str] = "test_tagged"
    workspaces: ClassVar[tuple[str, ...]] = ("meridian", "nordhafen")

    async def run(self, ctx: SeedContext) -> int:
        assert await ctx.refs.parties()
        assert (await ctx.refs.users())["owner"]["role"] == "owner"
        return 1


class LateModule(TaggedModule):
    key: ClassVar[str] = "test_late"
    workspaces: ClassVar[tuple[str, ...]] = ("meridian",)

    async def run(self, ctx: SeedContext) -> int:
        assert "EXP-0409" in await ctx.refs.shipments()
        assert await ctx.refs.products()
        assert await ctx.refs.sales_orders()
        return 0


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> Any:
    from app.seed import modules

    monkeypatch.setattr(modules, "MODULES", [TaggedModule])
    return modules.MODULES


async def test_ac1_modules_run_after_core(
    demo: list[DemoReport], demo_world: DemoWorld, registered: Any
) -> None:
    reports = await seed_demo(demo_world.sessions, world=demo_world)
    assert [r.already_seeded for r in reports] == [True, True]  # the core was a no-op
    assert [r.modules for r in reports] == [{"test_tagged": 1}, {"test_tagged": 1}]
    # A second run creates nothing: every module reports -1 and the core test still holds.
    again = await seed_demo(demo_world.sessions, world=demo_world)
    assert [r.modules for r in again] == [{"test_tagged": SKIPPED}, {"test_tagged": SKIPPED}]


async def test_ac3_new_module_runs_on_seeded_db(
    demo: list[DemoReport], demo_world: DemoWorld, registered: Any
) -> None:
    workspaces = await resolve_workspaces(demo_world.sessions)
    await run_modules(demo_world, workspaces, now=None)  # the first module is now marked
    registered.append(LateModule)
    result = await run_modules(demo_world, workspaces, now=None)
    assert result["test_tagged"] == {"meridian": SKIPPED, "nordhafen": SKIPPED}
    assert result["test_late"] == {"meridian": 0}
    only = await run_modules(demo_world, workspaces, only={"test_late"}, now=None)
    assert only == {"test_late": {"meridian": SKIPPED}}


async def test_ac7_refuses_outside_dev(
    demo_world: DemoWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Prod:
        allows_fakes = False

    monkeypatch.setattr("app.seed.modules.runner.get_settings", lambda: _Prod())
    with pytest.raises(ConfigError):
        await run_modules(demo_world, await resolve_workspaces(demo_world.sessions), now=None)


def test_registry_lists_the_two_core_workspaces() -> None:
    assert [w.key for w in DEMO_WORKSPACES] == ["meridian", "nordhafen"]
