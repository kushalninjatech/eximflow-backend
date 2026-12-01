"""`python -m app.seed` argument handling (the database work is covered by integration tests)."""

from __future__ import annotations

import uuid

import pytest

from app.core.config import Settings
from app.repositories.reference import UpsertResult
from app.seed import __main__ as seed_main
from app.seed.demo import DemoReport


def test_reference_runs_the_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Settings] = []

    async def fake_seed(settings: Settings) -> dict[str, UpsertResult]:
        calls.append(settings)
        return {"currencies": UpsertResult(1, 0, 0)}

    monkeypatch.setattr(seed_main, "seed_reference", fake_seed)
    assert seed_main.main(["reference"]) == 0
    assert len(calls) == 1


def test_demo_runs_the_demo_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Settings] = []

    async def fake_demo(settings: Settings) -> list[DemoReport]:
        calls.append(settings)
        return [DemoReport(uuid.uuid4(), "meridian-exports-demo", False, {"shipments": 42})]

    monkeypatch.setattr(seed_main, "seed_demo_workspaces", fake_demo)
    assert seed_main.main(["demo"]) == 0
    assert len(calls) == 1


@pytest.mark.parametrize("argv", [[], ["everything"]])
def test_unknown_dataset_is_rejected(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        seed_main.main(argv)
    assert exc.value.code == 2
