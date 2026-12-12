"""Taiwan (TW): identity and records (#144): the UBN, registrations, retention, residency and the
business calendar. Declarations and programmes come with the next TW tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule
from app.packs.tw.facts import CALENDAR, NUMBERING, RESIDENCY, RETENTION
from app.packs.tw.identity import REGISTRATIONS, UBN, UBN_NOTICE

PACK = CountryPack(
    code="TW",
    name="Taiwan",
    default_currency="TWD",
    fiscal_year_start_month=1,
    # TODO(verify): digit count from the orchestrator's reading (CCC 10 digits, 11 with the check digit); not confirmed on an official page.
    # Tried https://portal.sw.nat.gov.tw (Single Window portal): connection failed, no HTTP status; https://www.trade.gov.tw: HTTP 403.
    # Opened https://web.customs.gov.tw (Customs Administration, MOF): HTTP 200, links to the tariff query (XGC411) but states no digit count.
    tariff=TariffSchedule(
        name="Taiwan Customs Import Tariff (CCC code)",
        import_digits=(10, 11),
        export_digits=(10, 11),
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/east-asia-oceania.md#taiwan-tw-short",
        "https://web.customs.gov.tw",
        UBN_NOTICE,
        "https://www.trade.gov.tw/Pages/List.aspx?nodeid=4365",
    ),
    tax_ids=(UBN,),
    registrations=REGISTRATIONS,
    retention=RETENTION,
    calendar=CALENDAR,
    residency=RESIDENCY,
    numbering=NUMBERING,
)
