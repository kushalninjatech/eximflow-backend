"""Fixtures of the HS suggestion eval (#696). No Docker, no database: the reader runs through an
in-memory recorder and the headings come from the seeded CSV.

`tests/conftest.py` is not imported: it pins fake providers in the environment, which would break
the live run. `EXIMFLOW_EVAL_CLASSIFICATION_LIMIT` runs only the first N items (default all 500).
"""

from __future__ import annotations

import os

import pytest

from evals.suites.classification.metrics import GoldenItem, load_golden

LIMIT_ENV = "EXIMFLOW_EVAL_CLASSIFICATION_LIMIT"


def limit() -> int | None:
    raw = os.environ.get(LIMIT_ENV, "").strip()
    return int(raw) if raw else None


@pytest.fixture
def golden() -> tuple[GoldenItem, ...]:
    return load_golden(limit=limit())
