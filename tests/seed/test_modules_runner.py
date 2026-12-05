"""The seed-module runner with fake modules and an in-memory marker store (#237)."""

from __future__ import annotations

import uuid
from typing import Any, ClassVar, cast

import pytest

from app.seed import modules
from app.seed.__main__ import main
from app.seed.demo import DemoWorld
from app.seed.modules.base import DemoWorkspace, SeedContext, SeedModule
from app.seed.modules.runner import SKIPPED, UnknownModuleError, module_rng, run_modules

MERIDIAN = DemoWorkspace("meridian", "org_a", "demo_", "IN", uuid.uuid4())
NORDHAFEN = DemoWorkspace("nordhafen", "org_b", "demo_eu_", "DE", uuid.uuid4())
WORKSPACES = [MERIDIAN, NORDHAFEN]


class _Http:
    closed = False

    async def aclose(self) -> None:
        self.closed = True


class _Api:
    def __init__(self) -> None:
        self.http = _Http()


class _World:
    sessions: Any = None

    def client(self, org: str, prefix: str = "demo_") -> _Api:
        return _Api()


class _Markers:
    def __init__(self) -> None:
        self.done: set[tuple[str, str]] = set()

    async def is_seeded(self, ws: DemoWorkspace, module_key: str) -> bool:
        return (ws.key, module_key) in self.done

    async def mark(self, ws: DemoWorkspace, module_key: str, created: int) -> None:
        self.done.add((ws.key, module_key))


def _module(key: str, workspaces: tuple[str, ...], log: list[Any], *, fail_once: bool = False):
    created: set[str] = set()  # stands in for the records a module finds by natural key
    state = {"failed": False}

    class Fake:
        pass

    Fake.key = key  # type: ignore[attr-defined]
    Fake.workspaces = workspaces  # type: ignore[attr-defined]

    async def run(self: Any, ctx: SeedContext) -> int:
        log.append((key, ctx.ws.key, ctx.rng.random()))
        n = 0
        for name in (f"{ctx.ws.key}-1", f"{ctx.ws.key}-2"):
            if name in created:
                continue
            created.add(name)
            n += 1
            if fail_once and not state["failed"]:
                state["failed"] = True
                raise RuntimeError("boom after one record")
        return n

    Fake.run = run  # type: ignore[attr-defined]
    return cast("type[SeedModule]", Fake), created


async def _run(modules: list[Any], markers: _Markers, **kw: Any) -> dict[str, dict[str, int]]:
    return await run_modules(
        cast("DemoWorld", _World()), WORKSPACES, modules=modules, markers=markers, **kw
    )


async def test_ac2_second_run_skips() -> None:
    log: list[Any] = []
    mod, _ = _module("alpha", ("meridian", "nordhafen"), log)
    markers = _Markers()
    assert await _run([mod], markers) == {"alpha": {"meridian": 2, "nordhafen": 2}}
    assert await _run([mod], markers) == {"alpha": {"meridian": SKIPPED, "nordhafen": SKIPPED}}
    assert len(log) == 2  # the second run did not call the module


async def test_ac3_a_new_module_runs_alone() -> None:
    log: list[Any] = []
    old, _ = _module("old", ("meridian",), log)
    new, _ = _module("new", ("meridian", "nordhafen"), log)
    markers = _Markers()
    await _run([old], markers)
    result = await _run([old, new], markers)
    assert result == {"old": {"meridian": SKIPPED}, "new": {"meridian": 2, "nordhafen": 2}}


async def test_ac4_resume_after_failure() -> None:
    log: list[Any] = []
    mod, created = _module("flaky", ("meridian",), log, fail_once=True)
    markers = _Markers()
    with pytest.raises(RuntimeError):
        await _run([mod], markers)
    assert created == {"meridian-1"}
    assert not markers.done  # no marker for a half-finished module
    assert await _run([mod], markers) == {"flaky": {"meridian": 1}}  # only the missing record
    assert created == {"meridian-1", "meridian-2"}


async def test_ac5_only_and_unknown_key(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[Any] = []
    a, _ = _module("a_mod", ("meridian",), log)
    b, _ = _module("b_mod", ("meridian",), log)
    assert list(await _run([a, b], _Markers(), only={"b_mod"})) == ["b_mod"]
    with pytest.raises(UnknownModuleError) as exc:
        await _run([a, b], _Markers(), only={"nope"})
    assert "unknown seed module 'nope'; known: a_mod, b_mod" in str(exc.value)
    # The CLI exits with code 2 before touching the database.
    monkeypatch.setattr(modules, "MODULES", [a])
    with pytest.raises(SystemExit) as stop:
        main(["demo", "--only", "nope"])
    assert stop.value.code == 2
    assert "known: a_mod" in capsys.readouterr().err


async def test_ac6_rng_deterministic() -> None:
    first: list[Any] = []
    second: list[Any] = []
    mod1, _ = _module("rnd", ("meridian", "nordhafen"), first)
    mod2, _ = _module("rnd", ("meridian", "nordhafen"), second)
    await _run([mod1], _Markers())
    await _run([mod2], _Markers())
    assert first == second
    assert first[0][2] != first[1][2]  # different per workspace
    assert module_rng("rnd", "meridian").random() == first[0][2]


async def test_modules_outside_their_workspaces_are_left_alone() -> None:
    log: list[Any] = []
    mod, _ = _module("eu_only", ("nordhafen",), log)
    assert await _run([mod], _Markers()) == {"eu_only": {"nordhafen": 2}}


async def test_ac7_refuses_outside_development(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.exceptions import ConfigError

    class _Prod:
        allows_fakes: ClassVar[bool] = False

    monkeypatch.setattr("app.seed.modules.runner.get_settings", lambda: _Prod())
    with pytest.raises(ConfigError):
        await _run([], _Markers())


def test_ac6_modules_do_not_import_repositories() -> None:
    """AC6: seed modules look records up through the API; only the runner (event markers) and
    the workspace resolver (tenant lookup) may touch repositories."""
    import ast
    from pathlib import Path

    allowed = {"runner.py", "workspaces.py"}
    root = Path(modules.__file__).parent
    offenders = []
    for path in sorted(root.glob("*.py")):
        if path.name in allowed:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else []
            )
            if any(n == "app.repositories" or n.startswith("app.repositories.") for n in names):
                offenders.append(path.name)
    assert not offenders
