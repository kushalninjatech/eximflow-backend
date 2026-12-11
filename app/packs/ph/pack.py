"""Philippines (PH): identity and records (#243): the BIR TIN, BOC / SEC / DTI registrations, record
retention, residency, invoice numbering and the business calendar. Declarations and money come
with the next PH tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule
from app.packs.ph.facts import CALENDAR, NUMBERING, RESIDENCY, RETENTION
from app.packs.ph.identity import REGISTRATIONS, TIN

PACK = CountryPack(
    code="PH",
    name="Philippines",
    default_currency="PHP",
    fiscal_year_start_month=1,
    # TODO(verify): digit count from the AHTN standard (8 digits), not read from the page; not confirmed on an official page.
    # Opened https://tariffcommission.gov.ph/tariff-book/: Tariff Commission Tariff Book page, HTTP 200, states no digit count; customs.gov.ph returned 403.
    tariff=TariffSchedule(
        name="Philippine Tariff (AHTN 2022)", import_digits=(8,), export_digits=(8,)
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/asean.md#philippines-ph",
        "https://tariffcommission.gov.ph/tariff-book/",
        "https://elibrary.judiciary.gov.ph/thebookshelf/showdocsfriendly/10/78650",
        "https://customs.gov.ph/wp-content/uploads/2026/04/2026CAO-01-2026.pdf",
    ),
    tax_ids=(TIN,),
    registrations=REGISTRATIONS,
    retention=RETENTION,
    numbering=NUMBERING,
    calendar=CALENDAR,
    residency=RESIDENCY,
)
