"""Demo seed modules (#237). Wave-1 tickets append one line each to `MODULES`."""

from __future__ import annotations

from app.seed.modules.base import SeedModule

MODULES: list[type[SeedModule]] = []

__all__ = ["MODULES"]
