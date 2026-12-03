"""Australia (AU): skeleton pack, identity only. Tax ids, declarations and programmes come with the
country tickets (ADR 0300)."""

from __future__ import annotations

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
    ),
)
