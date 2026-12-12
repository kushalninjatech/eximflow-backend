"""Brazil: pack framework v2 facts (ADR 0230). Every fact is to verify until an expert signs it off
(TICKET_STANDARD §10). Research starting point: docs/product/research/global/americas.md §Brazil.

Numbering: an export's fiscal document is the NF-e, whose numbering belongs to the NF-e scheme
(the BR tax and NF-e ticket); no source was found that sets a rule for the commercial invoice
itself, so the pack states none.
TODO(verify): whether any rule numbers the export commercial invoice (fatura comercial) apart
from the NF-e.
"""

from __future__ import annotations

from typing import Final

from app.packs.facts import (
    RECORDS,
    DocumentLanguageRule,
    HolidaySource,
    PackCalendar,
    Residency,
    ResidencyRule,
    Weekday,
    to_verify,
)

READ_ON: Final = "(read 2026-12-03)"
RESEARCH: Final = "docs/product/research/global/americas.md §Brazil"
HOLIDAYS: Final = "https://pypi.org/project/holidays/"
LGPD: Final = "https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm"
CODIGO_CIVIL: Final = "https://www.planalto.gov.br/ccivil_03/leis/2002/l10406compilada.htm"

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="BR",
        notes=(
            "National holidays only: state and municipal holidays differ, so a deadline at a "
            "port or customs unit may also skip local ones.",
        ),
        provenance=to_verify(
            f"{HOLIDAYS} {READ_ON}",
            RESEARCH,
            what=(
                "Customs broker, Brazil: confirm the Saturday-Sunday weekend for customs and tax "
                "deadlines, and which state and municipal holidays move them."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    # No cell is in Brazil (KNOWN_CELLS); us-1 is the suggestion until one is (to verify, below).
    suggested_cells=("us-1",),
    rules=(
        ResidencyRule(
            code="LGPD_INTERNATIONAL_TRANSFER",
            summary=(
                "Personal data may leave Brazil only in the cases the LGPD lists: a country with "
                "adequate protection, the controller's guarantees (specific or standard "
                "contractual clauses, global corporate rules, seals and certificates), the "
                "data subject's specific consent, or the other cases of art. 33. No rule keeps "
                "the records in Brazil."
            ),
            legal_basis="Lei 13.709/2018 (LGPD) art. 33",
            records_in_country=False,
            tenant_duty=(
                "As controller, choose and document the art. 33 mechanism for the data kept "
                "outside Brazil (for example standard contractual clauses)."
            ),
            provenance=to_verify(
                f"{LGPD} {READ_ON}",
                RESEARCH,
                what=(
                    "Lawyer, Brazil: confirm which art. 33 mechanism covers a tenant's data in "
                    "the us-1 cell (ANPD standard contractual clauses, Resolução CD/ANPD 19/2024), "
                    "and that no sector rule requires the records to stay in Brazil. The EU "
                    "adequacy decision for Brazil (26 Jan 2026) is an EU fact, not this one."
                ),
            ),
        ),
    ),
)

DOCUMENT_LANGUAGES: Final = (
    DocumentLanguageRule(
        document=RECORDS,
        languages=("pt",),
        rule="Books are kept in Portuguese and in Brazilian reais (Código Civil art. 1.183).",
        provenance=to_verify(
            f"{CODIGO_CIVIL} {READ_ON}",
            what=(
                "Accountant or tax adviser, Brazil: confirm art. 1.183 (bookkeeping in the "
                "national language and currency) covers the records EximFlow keeps, and whether "
                "translations alongside are accepted."
            ),
        ),
    ),
)
