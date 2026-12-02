"""Real-model evals: `uv run pytest evals -m eval` (costs money), or `make evals-nightly`.

They run only when at least two model families have API keys (judges and second opinions come
from another family: `evals/families.py`); otherwise every eval is skipped, and the nightly run
records the suite "not run". Reports are written as JSON under `.scratch/evals/` (gitignored);
measured metrics go to the nightly run through `evals.reporting.record_metrics`. Size with
EXIMFLOW_EVAL_SHIPMENTS (default 4).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from app.clients.llm.base import LLMProvider
from app.clients.llm.factory import build_llm_providers
from app.core.config import Settings
from evals.families import live_families, missing_families_reason, real_models_allowed

REPORTS = Path(__file__).resolve().parents[1] / ".scratch" / "evals"


def _live_settings() -> Settings:
    return Settings(llm_provider_mode="live")


def live_providers() -> dict[str, LLMProvider]:
    return build_llm_providers(_live_settings())


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    families = live_families(_live_settings())
    if real_models_allowed(families):
        return
    skip = pytest.mark.skip(reason=missing_families_reason(families))
    for item in items:
        if "eval" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def providers() -> dict[str, LLMProvider]:
    return live_providers()


@pytest.fixture(scope="session")
def shipments_count() -> int:
    return int(os.environ.get("EXIMFLOW_EVAL_SHIPMENTS", "4"))


def write_report(name: str, data: dict[str, Any]) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"{name}.json"
    path.write_text(json.dumps(data, indent=2, default=str), "utf-8")
    return path
