"""Brazil (BR): identity, registrations, calendar, residency and document languages (ticket #49,
ADR 0326). Customs (DU-E, DUIMP), tax treatments and NF-e, incentives and retention come in the
other BR tickets.

Fiscal year: corporate income tax is computed over periods closing on 31 March, 30 June,
30 September and 31 December, and the annual real profit on 31 December (Lei 9.430/1996 arts. 1
and 2 §3, https://www.planalto.gov.br/ccivil_03/leis/l9430.htm, read 2026-12-03), so the default
is January; a company's exercício social is set by its bylaws (Lei 6.404/1976 art. 175).
TODO(verify): January as the default fiscal-year start for Brazilian companies.
"""

from __future__ import annotations

from typing import Final

from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    RegistrationType,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
)
from app.packs.br.facts import CALENDAR, DOCUMENT_LANGUAGES, RESIDENCY
from app.packs.br.tax_ids import (
    CNPJ_HINT,
    CPF_HINT,
    RADAR_HINT,
    validate_cnpj,
    validate_cpf,
    validate_radar,
)

CNPJ_FAQ: Final = (
    "https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/"
    "cnpj/cnpj-alfanumerico.pdf"
)
SERPRO_DV: Final = "https://serpro.gov.br/menu/noticias/videos/calculodvcnpjalfanaumerico.pdf"
IN_RFB_1984: Final = (
    "https://www.normasbrasil.com.br/norma/instrucao-normativa-1984-2020_403421.html"
)
LEI_9430: Final = "https://www.planalto.gov.br/ccivil_03/leis/l9430.htm"

TAX_IDS: Final = (
    TaxIdType(
        "CNPJ",
        "CNPJ (Cadastro Nacional da Pessoa Jurídica)",
        validate_cnpj,
        TaxIdHolder.BUSINESS,
        ChecksumStatus.VERIFIED,
        CNPJ_HINT,
        on_trade_documents=True,
    ),
    TaxIdType(
        "CPF",
        "CPF (Cadastro de Pessoas Físicas)",
        validate_cpf,
        TaxIdHolder.INDIVIDUAL,
        ChecksumStatus.UNOFFICIAL,
        CPF_HINT,
        on_trade_documents=False,
    ),
)

REGISTRATIONS: Final = (
    RegistrationType(
        "IE",
        "Inscrição Estadual",
        None,  # the format differs by state; no per-state rules are loaded
        hint="the state registration as the state's tax authority (SEFAZ) issued it; one per state",
        multiple=True,
    ),
    RegistrationType(
        "RADAR",
        "Habilitação no Siscomex (RADAR)",
        validate_radar,
        hint=RADAR_HINT,
        expires=False,
    ),
)

PACK = CountryPack(
    code="BR",
    name="Brazil",
    default_currency="BRL",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(
        name="NCM (Nomenclatura Comum do Mercosul)", import_digits=(8,), export_digits=(8,)
    ),
    tax_ids=TAX_IDS,
    registrations=REGISTRATIONS,
    notes=(
        "Numeric and alphanumeric CNPJs are both valid; alphanumeric ones are issued to new "
        "registrations from July 2026.",
        "The Siscomex habilitação (RADAR) has no number of its own: it is keyed to the CNPJ, so "
        "record its modality.",
        "A habilitação with no customs operation for twelve months is disabled automatically "
        "(IN RFB 1.984/2020 art. 47).",
        "Corporate income tax follows the calendar year (Lei 9.430/1996).",
    ),
    sources=(CNPJ_FAQ, SERPRO_DV, IN_RFB_1984, LEI_9430),
    calendar=CALENDAR,
    residency=RESIDENCY,
    document_languages=DOCUMENT_LANGUAGES,
)
