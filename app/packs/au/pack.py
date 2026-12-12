"""Australia (AU): identity and records (#341): the ABN, ACN, GST and ICS registrations, record
retention, residency and the business calendar. Declarations and money come with the next AU
tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.au.facts import CALENDAR, RESIDENCY, RETENTION
from app.packs.au.identity import ABN, ACN, REGISTRATIONS
from app.packs.base import CountryPack, TariffSchedule

PACK = CountryPack(
    code="AU",
    name="Australia",
    default_currency="AUD",
    fiscal_year_start_month=7,
    # TODO(verify): digit count from the orchestrator's reading (8-digit tariff classification, 10 with the 2-digit statistical code); not confirmed on an official page. Exports are classified under AHECC (8 digits), not the import tariff plus statistical code, so export_digits (8, 10) is too wide; the AU ticket must fix it.
    # Tried https://www.abf.gov.au/importing-exporting-and-manufacturing/tariff-classification: ABF tariff classification page, HTTP 200, no digit count in the page text.
    tariff=TariffSchedule(
        name="Australian Customs Tariff with statistical code",
        import_digits=(8, 10),
        export_digits=(8, 10),
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/east-asia-oceania.md#australia-au",
        "https://www.abf.gov.au/importing-exporting-and-manufacturing/tariff-classification",
        "https://abr.business.gov.au/Help/AbnFormat",
        "https://www.legislation.gov.au/C1901A00006/2022-01-01/2022-01-01/text/1/epub/OEBPS/document_2/document_2.html",
    ),
    tax_ids=(ABN, ACN),
    registrations=REGISTRATIONS,
    retention=RETENTION,
    calendar=CALENDAR,
    residency=RESIDENCY,
)
