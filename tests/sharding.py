"""CI test sharding: whole test files are packed onto N shards by measured duration.

`assign_shards` is greedy longest-processing-time packing: files go heaviest first onto the
currently lightest shard. Durations come from `tests/shard_durations.json` (seconds per test
file); files missing from it get the average of the known ones, so new files still spread out.
Every shard computes the same assignment because it collects the same files.
`record_file_duration` / `write_durations` produce a fresh map (see the test-durations workflow).

Inside a shard, pytest-xdist runs the files on several workers (`-n 4 --dist loadfile`).
`xdist_scheduler` replaces loadfile's scheduler with the same file grouping, plus two changes:
work units start heaviest first (by the same durations), and the files in `SPLIT_BY_PARAM` are
split into one unit per module-scoped parameter (a country case of the acceptance journey).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

DURATIONS_FILE = Path(__file__).parent / "shard_durations.json"


def load_durations(path: Path = DURATIONS_FILE) -> dict[str, float]:
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return {str(k): float(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def assign_shards(
    files: Iterable[str], durations: Mapping[str, float], total: int
) -> dict[str, int]:
    unique = sorted(set(files))
    known = [durations[f] for f in unique if f in durations]
    default = sum(known) / len(known) if known else 1.0
    weight = {f: durations.get(f, default) for f in unique}
    loads = [0.0] * total
    out: dict[str, int] = {}
    for f in sorted(unique, key=lambda name: (-weight[name], name)):
        shard = min(range(total), key=lambda i: (loads[i], i))
        out[f] = shard
        loads[shard] += weight[f]
    return out


_measured: dict[str, float] = defaultdict(float)


def record_file_duration(nodeid: str, seconds: float) -> None:
    _measured[nodeid.split("::", 1)[0]] += seconds


def write_durations(path: Path) -> None:
    data = {f: round(v, 1) for f, v in sorted(_measured.items())}
    path.write_text(json.dumps(data, indent=1) + "\n")


# Files whose units of work are one module-scoped parameter each instead of the whole file. Every
# test there takes the indirect `journey` parameter (module scope), so pytest already orders the
# file case by case and one case's steps stay together, in order, on one worker.
SPLIT_BY_PARAM = frozenset({"tests/integration/e2e/test_core_v1_acceptance.py"})


def xdist_scope(nodeid: str) -> str:
    """The unit of work a test belongs to: its file, or its file and case (`SPLIT_BY_PARAM`)."""
    file, _, rest = nodeid.partition("::")
    if file in SPLIT_BY_PARAM and rest.endswith("]") and "[" in rest:
        case = rest[rest.index("[") + 1 : -1].split("-", 1)[0]
        return f"{file}::[{case}]"
    return file


def scope_order(nodeids: Iterable[str], durations: Mapping[str, float]) -> list[str]:
    """Units of work heaviest first: a file's measured seconds, shared by its units in proportion
    to their tests. Unknown files weigh the average, like `assign_shards`."""
    tests: dict[str, int] = defaultdict(int)
    per_file: dict[str, int] = defaultdict(int)
    for nodeid in nodeids:
        tests[xdist_scope(nodeid)] += 1
        per_file[nodeid.split("::", 1)[0]] += 1
    known = [durations[f] for f in per_file if f in durations]
    default = sum(known) / len(known) if known else 1.0

    def weight(scope: str) -> float:
        file = scope.split("::", 1)[0]
        return durations.get(file, default) * tests[scope] / per_file[file]

    return sorted(tests, key=lambda scope: (-weight(scope), scope))


def xdist_scheduler(config: Any, log: Any) -> Any:
    """loadfile's scheduler with `xdist_scope` units, queued heaviest first."""
    from xdist.scheduler import LoadScopeScheduling

    durations = load_durations()

    class FileScheduling(LoadScopeScheduling):
        def _split_scope(self, nodeid: str) -> str:
            return xdist_scope(nodeid)

        def schedule(self) -> None:
            # The base class fills `workqueue` (an ordered dict) by assigning each unit; keys
            # inserted here first keep this order. Only when every worker collected the same
            # tests: otherwise the base class reports the difference and schedules nothing.
            collections = list(self.registered_collections.values())
            if (
                self.collection is None
                and self.collection_is_completed
                and collections
                and all(c == collections[0] for c in collections)
            ):
                for scope in scope_order(collections[0], durations):
                    self.workqueue[scope] = {}
            super().schedule()

    return FileScheduling(config, log)
