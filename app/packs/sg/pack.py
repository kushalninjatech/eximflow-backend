"""Singapore (SG): skeleton pack, identity only. Tax ids, declarations and programmes come with the
country tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule

PACK = CountryPack(
    code="SG",
    name="Singapore",
    default_currency="SGD",
    fiscal_year_start_month=1,
    # TODO(verify): digit count from the orchestrator's reading (AHTN 8 digits); not confirmed on an official page.
    # Tried https://www.customs.gov.sg/businesses/importing-goods/overview/hs-code-and-tariff: Singapore Customs page, HTTP 200, page text did not state a digit count.
    tariff=TariffSchedule(
        name="ASEAN Harmonised Tariff Nomenclature (AHTN), Singapore Customs",
        import_digits=(8,),
        export_digits=(8,),
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/asean.md#singapore-sg",
        "https://www.customs.gov.sg/businesses/importing-goods/overview/hs-code-and-tariff",
    ),
)
