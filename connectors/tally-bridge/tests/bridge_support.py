"""Helpers for the bridge tests (imported by name: `tests/` is on the test path)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "eftb_k4x9m2q7z1w8.Synthetic-Secret_0123456789abcdefghijklmnopq"
COMPANY = "Meridian Exports Synthetic Pvt Ltd"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def contract(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "contract" / name).read_text(encoding="utf-8"))
    return data
