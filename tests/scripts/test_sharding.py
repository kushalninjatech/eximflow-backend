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


ACC = "tests/integration/e2e/test_core_v1_acceptance.py"


def test_xdist_units_are_files_except_the_acceptance_journey_by_case() -> None:
    assert sharding.xdist_scope("tests/a/test_x.py::test_one[3-b]") == "tests/a/test_x.py"
    assert sharding.xdist_scope("tests/a/test_x.py::Cls::test_m") == "tests/a/test_x.py"
    assert sharding.xdist_scope(f"{ACC}::test_step_07_ci[ZA]") == f"{ACC}::[ZA]"
    assert sharding.xdist_scope(f"{ACC}::test_step_01[IN]") == f"{ACC}::[IN]"
    assert sharding.xdist_scope(f"{ACC}::test_helper") == ACC


def test_units_are_queued_heaviest_first_with_a_files_time_shared_by_its_cases() -> None:
    nodeids = [
        "t/light.py::a",
        "t/heavy.py::a",
        "t/heavy.py::b",
        *(f"{ACC}::test_step_{i:02}[{c}]" for c in ("DE", "IN") for i in range(3)),
        "t/unknown.py::a",
    ]
    order = sharding.scope_order(nodeids, {"t/light.py": 1.0, "t/heavy.py": 50.0, ACC: 60.0})
    # ACC's 60 s split over two cases = 30 s each; t/unknown.py weighs the average (37 s).
    assert order == ["t/heavy.py", "t/unknown.py", f"{ACC}::[DE]", f"{ACC}::[IN]", "t/light.py"]


def test_the_acceptance_journey_takes_only_the_case_parameter() -> None:
    """Splitting by case is safe only while every step's sole parameter is the module-scoped case
    (`journey`): a second parameter would put one case's steps into different units."""
    import ast

    tree = ast.parse((sharding.DURATIONS_FILE.parents[1] / ACC).read_text())
    steps = [
        n
        for n in tree.body
        if isinstance(n, ast.AsyncFunctionDef | ast.FunctionDef) and n.name.startswith("test_")
    ]
    assert steps
    for step in steps:
        marks = [ast.unparse(d) for d in step.decorator_list]
        assert not any("parametrize" in m for m in marks), (step.name, marks)
