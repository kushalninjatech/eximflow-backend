from __future__ import annotations

import json

from tests import sharding


def test_every_file_lands_on_exactly_one_shard_and_load_is_balanced() -> None:
    durations = {f"t/f{i}.py": float(i % 7 + 1) for i in range(60)}
    out = sharding.assign_shards([*durations, "t/new.py"], durations, 4)
    assert set(out) == set(durations) | {"t/new.py"}
    loads = [0.0] * 4
    avg = sum(durations.values()) / len(durations)
    for f, s in out.items():
        loads[s] += durations.get(f, avg)
    assert max(loads) - min(loads) <= 7


def test_assignment_is_deterministic_and_ignores_input_order() -> None:
    files = [f"t/f{i}.py" for i in range(20)]
    d = {f: float(i) for i, f in enumerate(files)}
    assert sharding.assign_shards(files, d, 5) == sharding.assign_shards(reversed(files), d, 5)


def test_missing_durations_file_falls_back_to_even_spread(tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert sharding.load_durations(tmp_path / "none.json") == {}
    out = sharding.assign_shards([f"a{i}" for i in range(6)], {}, 3)
    assert sorted(out.values()) == [0, 0, 1, 1, 2, 2]


def test_committed_durations_file_is_valid() -> None:
    raw = json.loads(sharding.DURATIONS_FILE.read_text())
    assert raw
    assert all(isinstance(v, int | float) and v >= 0 for v in raw.values())
