"""Philippines (PH): skeleton pack, identity only. Tax ids, declarations and programmes come with the
country tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule

PACK = CountryPack(
    code="PH",
    name="Philippines",
    default_currency="PHP",
    fiscal_year_start_month=1,
    # TODO(verify): digit count from the AHTN standard (8 digits), not read from the page; not confirmed on an official page.
    # Tried https://www.tariffcommission.gov.ph: Tariff Commission home page, HTTP 200, lists the AHTN 2022 Tariff Book but states no digit count; customs.gov.ph returned 403.
    tariff=TariffSchedule(
        name="Philippine Tariff (AHTN 2022)", import_digits=(8,), export_digits=(8,)
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/asean.md#philippines-ph",
        "https://www.tariffcommission.gov.ph",
    ),
)
