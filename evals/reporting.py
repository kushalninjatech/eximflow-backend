"""How a suite hands its measured metrics to the nightly run (`evals/nightly.py`).

A suite calls `record_metrics("intake", {...})`; the values land in
`<EXIMFLOW_EVAL_METRICS_DIR>/<suite>.json` (default `.scratch/evals/metrics/`), merged with what
other tests of the same suite recorded. The nightly run reads them into the suite's record in
`evals/results/latest.json`, under the names `evals/gates.yaml` gates.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METRICS_ENV = "EXIMFLOW_EVAL_METRICS_DIR"
DEFAULT_DIR = ROOT / ".scratch" / "evals" / "metrics"


def metrics_dir() -> Path:
    configured = os.environ.get(METRICS_ENV)
    return Path(configured) if configured else DEFAULT_DIR


def _file(directory: Path, suite: str) -> Path:
    return directory / f"{suite.replace('/', '__')}.json"


def record_metrics(suite: str, metrics: Mapping[str, float], *, trials: int | None = None) -> Path:
    """Merge `metrics` into the suite's file (later values win)."""
    bad = [k for k, v in metrics.items() if not math.isfinite(v)]
    if bad:
        raise ValueError(f"metrics must be finite numbers: {bad}")
    directory = metrics_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = _file(directory, suite)
    current = read_metrics(directory, suite)
    merged = {**current[0], **{k: float(v) for k, v in metrics.items()}}
    data: dict[str, object] = {"suite": suite, "metrics": merged}
    if trials is not None or current[1] is not None:
        data["trials"] = trials if trials is not None else current[1]
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", "utf-8")
    return path


def read_metrics(directory: Path, suite: str) -> tuple[dict[str, float], int | None]:
    path = _file(directory, suite)
    if not path.exists():
        return {}, None
    data = json.loads(path.read_text("utf-8"))
    metrics = {str(k): float(v) for k, v in dict(data.get("metrics", {})).items()}
    trials = data.get("trials")
    return metrics, int(trials) if trials is not None else None
