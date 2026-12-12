"""Malaysia (MY): identity and records (#212): the LHDN TIN, SSM, Dagang Net and MyTradeLink
registrations, 7-year retention kept in Malaysia, PDPA transfers and the calendar. Declarations and
programmes come with the next MY tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule
from app.packs.my.facts import CALENDAR, RESIDENCY, RETENTION
from app.packs.my.identity import REGISTRATIONS, TIN

PACK = CountryPack(
    code="MY",
    name="Malaysia",
    default_currency="MYR",
    fiscal_year_start_month=1,
    # TODO(verify): digit count from the orchestrator's reading (10 digits); not confirmed on an official page.
    # Tried https://www.customs.gov.my/en/pd/Pages/pd_ctr.aspx: HTTP 404 (legacy page gone).
    # Opened https://www.customs.gov.my/ (HTTP 301 to /ms/, then 200): JKDM home page, no digit count stated.
    tariff=TariffSchedule(
        name="Malaysia Customs Duties Order tariff", import_digits=(10,), export_digits=(10,)
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/asean.md#malaysia-my",
        "https://www.customs.gov.my/ms/",
    ),
    tax_ids=(TIN,),
    registrations=REGISTRATIONS,
    retention=RETENTION,
    calendar=CALENDAR,
    residency=RESIDENCY,
)
