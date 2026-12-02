"""China (CN): export VAT rebate rates per tariff code (ADR 0084, ADR 0126).

The rebate rate of every code is published in the State Taxation Administration's rebate-rate
library (退税率文库); the library isn't loaded. What is here is a sample of codes whose rate a
Ministry of Finance / State Taxation Administration announcement changed, read from the
announcements' annexes on szs.mof.gov.cn (checked 2026-12-02):

- MOF/SAT Announcement 2024 No. 15, from 1 Dec 2024: annex 1 cancels the rebate (0 %) for
  aluminium and copper materials and chemically modified oils; annex 2 lowers listed products
  (refined oil, photovoltaics, batteries, some non-metallic minerals) from 13 % to 9 %.
- MOF/SAT Announcement 2026 No. 2, from 1 Apr 2026: annex 1 cancels the rebate for photovoltaic
  and related products; annex 2 lowers battery products from 9 % to 6 % until 31 Dec 2026 and
  cancels their rebate from 1 Jan 2027.

The rate that applies is the one in force on the export date of the customs declaration. Codes
before a change listed here have no row (no pack data) rather than a guessed earlier rate.
MOF/SAT Announcement 2026 No. 29 (new-energy vehicles 13 % -> 9 % and e-cigarette devices
cancelled, from 1 Apr 2027) lists no codes we could confirm, so it is a note only.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.packs.cn.rebate import RATE_LIBRARY_2026A
from app.packs.tariff import IncentiveRate, TariffData

ANNOUNCEMENT_2024_15 = "https://szs.mof.gov.cn/zhengcefabu/202411/t20241115_3947628.htm"
ANNEX_2024_15_CANCELLED = "https://szs.mof.gov.cn/zhengcefabu/202411/P020241115588649278131.pdf"
ANNEX_2024_15_LOWERED = "https://szs.mof.gov.cn/zhengcefabu/202411/P020241115588649495755.pdf"
ANNOUNCEMENT_2026_2 = "https://szs.mof.gov.cn/zhengcefabu/202601/t20260109_3981637.htm"
ANNEX_2026_2_CANCELLED = "https://szs.mof.gov.cn/zhengcefabu/202601/P020260109557339206884.pdf"
ANNEX_2026_2_BATTERIES = "https://szs.mof.gov.cn/zhengcefabu/202601/P020260109557339413738.pdf"
ANNOUNCEMENT_2026_29 = "https://fgk.chinatax.gov.cn/zcfgk/c102416/c5252906/content.html"

DEC_2024 = date(2024, 12, 1)
APR_2026 = date(2026, 4, 1)
JAN_2027 = date(2027, 1, 1)
_DAY = date.resolution


def _rate(code: str, pct: str, start: date, source: str, end: date | None = None) -> IncentiveRate:
    return IncentiveRate(
        programme="VAT_REBATE",
        prefix=code,
        rate_pct=Decimal(pct),
        valid_from=start,
        valid_to=end,
        source=source,
    )


_RATES = (
    # 2024 No. 15 annex 1: rebate cancelled from 1 Dec 2024.
    _rate("15180000", "0", DEC_2024, ANNEX_2024_15_CANCELLED),  # chemically modified oils, fats
    _rate("74081100", "0", DEC_2024, ANNEX_2024_15_CANCELLED),  # refined copper wire > 6 mm
    _rate("74091110", "0", DEC_2024, ANNEX_2024_15_CANCELLED),  # refined copper plate, coiled
    _rate("76042100", "0", DEC_2024, ANNEX_2024_15_CANCELLED),  # aluminium alloy hollow profiles
    # 2024 No. 15 annex 2: 13 % -> 9 % from 1 Dec 2024.
    _rate("27101923", "9", DEC_2024, ANNEX_2024_15_LOWERED),  # diesel
    _rate("68029311", "9", DEC_2024, ANNEX_2024_15_LOWERED),  # granite monuments
    # Photovoltaic cells: 9 % from 1 Dec 2024, cancelled from 1 Apr 2026 (2026 No. 2 annex 1).
    _rate("85414200", "9", DEC_2024, ANNEX_2024_15_LOWERED, APR_2026 - _DAY),
    _rate("85414200", "0", APR_2026, ANNEX_2026_2_CANCELLED),
    _rate("85414300", "9", DEC_2024, ANNEX_2024_15_LOWERED, APR_2026 - _DAY),
    _rate("85414300", "0", APR_2026, ANNEX_2026_2_CANCELLED),
    # Lithium-ion accumulators: 9 % from 1 Dec 2024, 6 % from 1 Apr 2026, 0 from 1 Jan 2027.
    _rate("85076000", "9", DEC_2024, ANNEX_2024_15_LOWERED, APR_2026 - _DAY),
    _rate("85076000", "6", APR_2026, ANNEX_2026_2_BATTERIES, JAN_2027 - _DAY),
    _rate("85076000", "0", JAN_2027, ANNEX_2026_2_BATTERIES),
    # 2026 No. 2 annex 1: rebate cancelled from 1 Apr 2026.
    _rate("38180014", "0", APR_2026, ANNEX_2026_2_CANCELLED),  # monocrystalline silicon wafers
    _rate("38180015", "0", APR_2026, ANNEX_2026_2_CANCELLED),
    _rate("28269020", "0", APR_2026, ANNEX_2026_2_CANCELLED),  # lithium hexafluorophosphate
    _rate("2841900010", "0", APR_2026, ANNEX_2026_2_CANCELLED),  # lithium cobalt oxide
    # 2026 No. 2 annex 2: batteries 6 % until 31 Dec 2026, cancelled from 1 Jan 2027.
    _rate("85075000", "6", APR_2026, ANNEX_2026_2_BATTERIES, JAN_2027 - _DAY),  # NiMH
    _rate("85075000", "0", JAN_2027, ANNEX_2026_2_BATTERIES),
    _rate("85065000", "6", APR_2026, ANNEX_2026_2_BATTERIES, JAN_2027 - _DAY),  # lithium cells
    _rate("85065000", "0", JAN_2027, ANNEX_2026_2_BATTERIES),
)

DATA = TariffData(
    country="CN",
    rates=_RATES,
    notes=(
        "Export VAT rebate rates of the codes a 2024-2026 announcement changed; for other codes "
        "check the rebate-rate library (退税率文库).",
        "New-energy vehicles go from 13% to 9% and e-cigarette devices lose the rebate from "
        "1 Apr 2027 (MOF/SAT Announcement 2026 No. 29); their codes aren't loaded.",
    ),
    sources=(
        ANNOUNCEMENT_2024_15,
        ANNOUNCEMENT_2026_2,
        ANNOUNCEMENT_2026_29,
        RATE_LIBRARY_2026A,
    ),
)
