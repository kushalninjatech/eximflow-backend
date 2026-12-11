"""Sri Lanka (LK): identity and records (#307): the TIN, VAT and Customs registrations, record
retention, residency and the business calendar. Declarations and programmes come with the next LK
tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule
from app.packs.lk.facts import CALENDAR, RESIDENCY, RETENTION
from app.packs.lk.identity import REGISTRATIONS, TIN

PACK = CountryPack(
    code="LK",
    name="Sri Lanka",
    default_currency="LKR",
    fiscal_year_start_month=4,
    # TODO(verify): digit count from the orchestrator's reading (HS 8 digits); not confirmed on an official page.
    # Opened https://www.customs.gov.lk/customs-tariff/import-tariff/: Sri Lanka Customs Import Tariff page, HTTP 200, no digit count stated.
    tariff=TariffSchedule(
        name="Sri Lanka Customs tariff (HS)", import_digits=(8,), export_digits=(8,)
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/south-asia.md#sri-lanka",
        "https://www.customs.gov.lk/customs-tariff/import-tariff/",
        "https://www.customs.gov.lk/services/registration-guide/",
        "https://www.dpa.gov.lk/",
    ),
    tax_ids=(TIN,),
    registrations=REGISTRATIONS,
    retention=RETENTION,
    calendar=CALENDAR,
    residency=RESIDENCY,
)
