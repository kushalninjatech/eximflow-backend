"""Demo seed modules (#237). Wave-1 tickets append one line each to `MODULES`."""

from __future__ import annotations

from app.seed.modules.base import SeedModule
from app.seed.modules.buying_stock import BuyingStockModule  # #269
from app.seed.modules.customs import CustomsSeed  # #267
from app.seed.modules.lc_bank import LCBankModule
from app.seed.modules.masters_extras import MastersExtras
from app.seed.modules.work_ai import WorkAiSeed  # #272

MODULES: list[type[SeedModule]] = [
    LCBankModule,  # #263 lc_bank
    CustomsSeed,  # #267
    BuyingStockModule,  # #269
    MastersExtras,  # --- #271 masters_extras
    WorkAiSeed,  # #272
]

__all__ = ["MODULES"]
