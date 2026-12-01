"""The screening lists this process refreshes (ADR 0004, ADR 0234), from `SCREENING_LISTS`.

An unknown code is a boot error. The EU list is skipped (with a warning) without its token; the
synthetic `fake` list exists only in development and test.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.screening_lists.base import ScreeningListSource
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError
from app.core.logging import get_logger
from app.core.screening_constants import ScreeningListCode

log = get_logger("screening_lists")


def build_screening_list_sources(
    settings: Settings,
) -> dict[ScreeningListCode, ScreeningListSource]:
    timeout, cap = settings.screening_fetch_timeout_s, settings.screening_fetch_max_bytes
    sources: dict[ScreeningListCode, ScreeningListSource] = {}
    for raw in settings.screening_list_codes:
        try:
            code = ScreeningListCode(raw)
        except ValueError as exc:
            raise ConfigError(f"Unknown screening list: {raw!r}") from exc
        match code:
            case ScreeningListCode.US_CSL:
                from app.clients.screening_lists.us_csl import UsConsolidatedScreeningList

                sources[code] = UsConsolidatedScreeningList(timeout_s=timeout, max_bytes=cap)
            case ScreeningListCode.UK_SL:
                from app.clients.screening_lists.uk_sanctions_list import UkSanctionsList

                sources[code] = UkSanctionsList(timeout_s=timeout, max_bytes=cap)
            case ScreeningListCode.UN_SC:
                from app.clients.screening_lists.un_sc import UnSecurityCouncilList

                sources[code] = UnSecurityCouncilList(timeout_s=timeout, max_bytes=cap)
            case ScreeningListCode.EU_FSF:
                if settings.screening_eu_fsf_token is None:
                    log.warning("screening_list_skipped", list=code.value, reason="no_token")
                    continue
                from app.clients.screening_lists.eu_fsf import EuFinancialSanctionsFiles

                sources[code] = EuFinancialSanctionsFiles(
                    token=settings.screening_eu_fsf_token.get_secret_value(),
                    timeout_s=timeout,
                    max_bytes=cap,
                )
            case ScreeningListCode.CA_SEMA:
                from app.clients.screening_lists.ca_sema import CanadaAutonomousSanctionsList

                sources[code] = CanadaAutonomousSanctionsList(timeout_s=timeout, max_bytes=cap)
            case ScreeningListCode.AU_DFAT:
                from app.clients.screening_lists.au_dfat import AustraliaConsolidatedList

                sources[code] = AustraliaConsolidatedList(timeout_s=timeout, max_bytes=cap)
            case ScreeningListCode.CH_SECO:
                from app.clients.screening_lists.ch_seco import SwissSanctionsList

                sources[code] = SwissSanctionsList(timeout_s=timeout, max_bytes=cap)
            case ScreeningListCode.FAKE:
                if not settings.allows_fakes:
                    raise ConfigError("The synthetic screening list is for development and test.")
                from app.clients.screening_lists.fake import FakeScreeningListSource

                sources[code] = FakeScreeningListSource()
    return sources


@lru_cache
def get_screening_list_sources() -> dict[ScreeningListCode, ScreeningListSource]:
    return build_screening_list_sources(get_settings())
