"""Hong Kong, China (HK): identity and records (#48): the BRN, registrations, record retention,
residency, record languages and the business calendar. Declarations and programmes come with the
next HK tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule
from app.packs.hk.facts import CALENDAR, DOCUMENT_LANGUAGES, RESIDENCY, RETENTION
from app.packs.hk.identity import BRN, REGISTRATIONS

PACK = CountryPack(
    code="HK",
    name="Hong Kong, China",
    default_currency="HKD",
    fiscal_year_start_month=4,
    # TODO(verify): digit count from the orchestrator's reading (8 digits); not confirmed on an official page.
    # Tried https://www.customs.gov.hk/en/trade-facilitation/classification/index.html: HK C&ED classification page, HTTP 200, page text did not state a digit count.
    tariff=TariffSchedule(
        name="Hong Kong Imports and Exports Classification List",
        import_digits=(8,),
        export_digits=(8,),
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/east-asia-oceania.md#hong-kong-hk",
        "https://www.customs.gov.hk/en/trade-facilitation/classification/index.html",
        "https://www.ird.gov.hk/eng/pdf/ir1263a.pdf",
        "https://www.ird.gov.hk/eng/tax/bus_rke.htm",
    ),
    tax_ids=(BRN,),
    registrations=REGISTRATIONS,
    retention=RETENTION,
    calendar=CALENDAR,
    residency=RESIDENCY,
    document_languages=DOCUMENT_LANGUAGES,
)
