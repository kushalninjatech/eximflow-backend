"""Taiwan (TW): skeleton pack, identity only. Tax ids, declarations and programmes come with the
country tickets (ADR 0300)."""

from __future__ import annotations

from app.packs.base import CountryPack, TariffSchedule

PACK = CountryPack(
    code="TW",
    name="Taiwan",
    default_currency="TWD",
    fiscal_year_start_month=1,
    # TODO(verify): digit count from the orchestrator's reading (CCC 10 digits, 11 with the check digit); not confirmed on an official page.
    # Tried https://portal.sw.nat.gov.tw: Single Window portal, connection failed; trade.gov.tw returned 403.
    tariff=TariffSchedule(
        name="Taiwan Customs Import Tariff (CCC code)",
        import_digits=(10, 11),
        export_digits=(10, 11),
    ),
    sources=(
        "https://github.com/kushalninjatech/eximflow-backend/blob/dev/docs/product/research/global/east-asia-oceania.md#taiwan-tw-short",
        "https://portal.sw.nat.gov.tw",
    ),
)
