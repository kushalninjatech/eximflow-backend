"""Demo seed modules (#237). Wave-1 tickets append one line each to `MODULES`."""

from __future__ import annotations

from app.seed.modules.base import SeedModule
from app.seed.modules.lc_bank import LCBankModule

MODULES: list[type[SeedModule]] = [
    LCBankModule,  # #263 lc_bank
]

__all__ = ["MODULES"]
