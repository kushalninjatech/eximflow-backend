"""Hong Kong, China (HK): skeleton pack, identity only. Tax ids, declarations and programmes come with the
country tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule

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
    ),
)
