"""#277 the demo coverage check: after a full seed every list the table names has rows in the
workspaces it names, and an entry nobody seeded shows up as a gap that says which list and where."""

from __future__ import annotations

from app.seed.coverage import ALL, TABLE, Gap, check, report
from app.seed.demo import DemoReport, DemoWorld


async def test_ac1_full_seed_has_no_gaps(demo: list[DemoReport], demo_world: DemoWorld) -> None:
    gaps = await check(demo_world)
    assert gaps == [], "\n".join(str(g) for g in gaps)


async def test_ac1_an_unseeded_entry_is_a_gap(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    # Inspections are seeded in Meridian only (Gulfgate has none); the second list does not exist.
    table = {
        "list_inspections": {"meridian": 1, "gulfgate": 1},
        "list_nonexistent_things": {"lakeshore": 2},
    }
    gaps = await check(demo_world, table)
    assert [(g.operation_id, g.workspace) for g in gaps] == [
        ("list_nonexistent_things", "lakeshore"),  # workspace order: lakeshore, then gulfgate
        ("list_inspections", "gulfgate"),
    ]
    assert gaps[1] == Gap("list_inspections", "gulfgate", expected=1, found=0)
    assert "list_inspections in gulfgate" in str(gaps[1])


async def test_ac3_report_counts_every_workspace(
    demo: list[DemoReport], demo_world: DemoWorld
) -> None:
    result = await report(demo_world)
    assert set(result.checked) == set(ALL)
    assert result.gaps == []
    expected = {ws: sum(1 for row in TABLE.values() if ws in row) for ws in ALL}
    assert result.checked == expected
    assert result.lines()[0] == f"meridian: {expected['meridian']} lists checked, 0 empty"
