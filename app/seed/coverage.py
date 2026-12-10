"""Seed coverage check (#277): every list the frontend renders has rows in every demo workspace
that is meant to show it.

`TABLE` maps an operationId to the minimum rows each workspace's owner must see. A module that
adds a list screen appends its rows here. The check resolves each operationId to its path from the
app's own OpenAPI document, calls it in-process as the workspace owner and reports a `Gap` for
every list with fewer rows than the table says. An entry that names an unknown operationId or a
path that needs parameters is a gap too (the table never silently skips a list).

Workspace keys: meridian (IN exporter), nordhafen (DE importer), harbourline (HK trader),
lakeshore (US importer), gulfgate (AE exporter). A workspace left out of a row is one that no seed
module fills for that list by design (the module's `workspaces` tuple); see the notes below.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.seed.demo import DemoWorld
from app.seed.modules.workspaces import DEMO_WORKSPACES, WorkspaceSpec

ALL = ("meridian", "nordhafen", "harbourline", "lakeshore", "gulfgate")
PAGE = 50  # the smallest page cap among the lists (inbox threads)

TABLE: dict[str, dict[str, int]] = {
    # --- core seeders (#242)
    "list_parties": dict.fromkeys(ALL, 1),
    "list_products": dict.fromkeys(ALL, 1),
    "list_shipments": dict.fromkeys(ALL, 1),
    "list_sales_orders": dict.fromkeys(("meridian", "harbourline", "gulfgate"), 1),
    "list_purchase_orders": dict.fromkeys(("meridian", "nordhafen", "harbourline", "lakeshore"), 1),
    # --- lc_bank (#263): four LCs and three bank submissions per exporter workspace. KNOWN GAP:
    # the module declares harbourline and gulfgate too, but needs five open shipments with a sales
    # order and those workspaces have three, so it returns 0 there without raising. Meridian only
    # until the module is fixed (reported on #277; widen to EXPORTERS then). Same follow-up: #820.
    "list_letters_of_credit": {"meridian": 4},
    "list_bank_submissions": {"meridian": 3},
    # --- customs (#267): every workspace
    "list_customs_declarations": dict.fromkeys(ALL, 1),
    # --- buying_stock (#269): meridian, importers; harbourline only drop-ships (no receipts)
    "list_goods_receipts": dict.fromkeys(("meridian", "nordhafen", "lakeshore"), 1),
    "list_lots": dict.fromkeys(("meridian", "nordhafen", "lakeshore"), 1),
    "list_inspections": {"meridian": 1},
    "list_vendor_bills": dict.fromkeys(("meridian", "nordhafen", "lakeshore"), 1),
    "list_outgoing_payments": {"meridian": 1},
    # --- masters_extras (#271): meridian and nordhafen
    "list_price_lists": dict.fromkeys(("meridian", "nordhafen"), 1),
    "list_registrations": dict.fromkeys(("meridian", "nordhafen"), 1),
    # --- work_ai (#272). KNOWN GAP (follow-up #820): `work_ai` does not list gulfgate, so it has
    # no tasks, and as an exporter it should also have screenings, skills and samples. Not the
    # design: widen tasks to ALL and the other three to EXPORTERS once #820 seeds gulfgate.
    "list_tasks": dict.fromkeys(("meridian", "nordhafen", "harbourline", "lakeshore"), 5),
    "list_screenings": dict.fromkeys(("meridian", "harbourline"), 1),
    "list_skills": dict.fromkeys(("meridian", "harbourline"), 1),
    "list_samples": dict.fromkeys(("meridian", "harbourline"), 1),
    # --- core flows (Meridian only)
    "list_approvals": {"meridian": 1},
    "list_threads": {"meridian": 1},
}


@dataclass(frozen=True)
class Gap:
    operation_id: str
    workspace: str
    expected: int
    found: int
    note: str = ""

    def __str__(self) -> str:
        extra = f" ({self.note})" if self.note else ""
        return (
            f"{self.operation_id} in {self.workspace}: expected at least {self.expected} "
            f"row(s), found {self.found}{extra}"
        )


@dataclass
class Coverage:
    checked: dict[str, int] = field(default_factory=dict)  # workspace -> lists checked
    empty: dict[str, int] = field(default_factory=dict)  # workspace -> lists below the minimum
    gaps: list[Gap] = field(default_factory=list)

    def lines(self) -> list[str]:
        return [
            f"{ws}: {n} lists checked, {self.empty.get(ws, 0)} empty"
            for ws, n in self.checked.items()
        ]


def _paths(world: DemoWorld) -> dict[str, str]:
    """operationId -> path of every parameterless GET in the app's OpenAPI document."""
    out: dict[str, str] = {}
    for path, item in world.app.openapi()["paths"].items():
        op = item.get("get")
        if op and "{" not in path:
            out[op["operationId"]] = path
    return out


def _rows(body: Any) -> tuple[int, str]:
    """(row count, reason when the body is not a list screen's shape)."""
    if isinstance(body, list):
        return len(body), ""
    if isinstance(body, Mapping) and isinstance(body.get("items"), list):
        return len(body["items"]), ""
    return 0, "response has no `items` list"


async def report(
    world: DemoWorld,
    table: Mapping[str, Mapping[str, int]] | None = None,
    workspaces: Sequence[WorkspaceSpec] = DEMO_WORKSPACES,
) -> Coverage:
    """Call every list in `table` as each workspace's owner and count rows."""
    table = TABLE if table is None else table
    paths = _paths(world)
    result = Coverage()
    for spec in workspaces:
        api = world.client(spec.org, spec.prefix)
        try:
            for operation_id, minimums in table.items():
                minimum = minimums.get(spec.key)
                if minimum is None:
                    continue
                result.checked[spec.key] = result.checked.get(spec.key, 0) + 1
                path = paths.get(operation_id)
                if path is None:
                    gap = Gap(operation_id, spec.key, minimum, 0, "no such list endpoint")
                else:
                    response = await api.call_full(
                        "GET", path, params={"limit": PAGE}, expect=tuple(range(200, 600))
                    )
                    if response.status != 200:
                        gap = Gap(operation_id, spec.key, minimum, 0, f"HTTP {response.status}")
                    else:
                        found, why = _rows(response.body)
                        if found >= minimum and not why:
                            continue
                        gap = Gap(operation_id, spec.key, minimum, found, why)
                result.gaps.append(gap)
                result.empty[spec.key] = result.empty.get(spec.key, 0) + 1
        finally:
            await api.http.aclose()
    return result


async def check(
    world: DemoWorld, table: Mapping[str, Mapping[str, int]] | None = None
) -> list[Gap]:
    """The lists with fewer rows than `table` (default `TABLE`) says, in workspace order."""
    return (await report(world, table)).gaps
