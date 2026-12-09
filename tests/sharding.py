"""CI test sharding: whole test files are packed onto N shards by measured duration.

`assign_shards` is greedy longest-processing-time packing: files go heaviest first onto the
currently lightest shard. Durations come from `tests/shard_durations.json` (seconds per test
file); files missing from it get the average of the known ones, so new files still spread out.
Every shard computes the same assignment because it collects the same files.
`record_file_duration` / `write_durations` produce a fresh map (see the test-durations workflow).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path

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
