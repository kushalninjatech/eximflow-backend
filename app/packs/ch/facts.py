"""Switzerland: pack framework v2 facts (ADR 0230) for the pack's identity: business calendar and
residency. Customs (Passar declarations), duties, VAT treatments and retention follow in the other
CH tickets (epic #8).

Every fact is `to_verify` (TICKET_STANDARD §10): each was read on a primary source, cited with
its access date, but only a qualified expert's sign-off makes it verified. Research starting
point: docs/product/research/global/europe.md §3 (Switzerland).

Left out because no primary source states them (ADR 0327, VERIFY register):
- TODO(verify): Swiss VAT invoice numbering. ESTV's MWST-Info 16 §2.2 lists what an invoice should
  contain (Art. 26 MWSTG) and names no invoice number, so no numbering rule is stated.
- TODO(verify): the language of Swiss invoices. German, French and Italian are official languages,
  but no source read sets an invoice language, so no document language is stated.
"""

from __future__ import annotations

from typing import Final

from app.packs.facts import (
    HolidaySource,
    PackCalendar,
    Residency,
    ResidencyRule,
    Weekday,
    to_verify,
)

BJ_HOLIDAYS: Final = (
    "https://www.bj.admin.ch/dam/de/sd-web/MW4dthCLc4Nv/kant-feiertage.pdf (read 2026-12-03)"
)
FDPIC_TRANSFERS: Final = (
    "https://www.edoeb.admin.ch/en/cross-border-transfer-of-personal-data (read 2026-12-03)"
)
FDPIC_ADEQUACY: Final = "https://www.edoeb.admin.ch/en/adequacy (read 2026-12-03)"
DPO_ANNEX_1: Final = (
    "https://fedlex.data.admin.ch/filestore/fedlex.data.admin.ch/eli/cc/2022/568/20240915/en/"
    "pdf-a/fedlex-data-admin-ch-eli-cc-2022-568-20240915-en-pdf-a.pdf (read 2026-12-03)"
)
EC_ADEQUACY: Final = (
    "https://commission.europa.eu/law/law-topic/data-protection/international-dimension-data-"
    "protection/adequacy-decisions_en (read 2026-12-03)"
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country="CH",
        # Cantonal holidays differ; a canton is set only once a tenant's canton is chosen.
        holiday_subdivision=None,
        notes=(
            "1 August (the national day) is the only public holiday set by federal law; the "
            "cantons set every other public holiday, so they differ from canton to canton.",
            "New Year's Day, Ascension Day and Christmas Day are public holidays in every canton.",
        ),
        provenance=to_verify(
            BJ_HOLIDAYS,
            what=(
                "Customs broker (Switzerland): confirm Saturday and Sunday are the weekend for "
                "customs and bank deadlines, and which public holidays apply when no canton is "
                "chosen (only 1 August is federal; the cantons set the others)."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    # No Swiss cell exists (KNOWN_CELLS); the EU cell is suggested because the Federal Council
    # lists the EU and EEA states as adequate and the EU finds Switzerland adequate (ADR 0327).
    suggested_cells=("eu-1",),
    rules=(
        ResidencyRule(
            code="FADP_TRANSFERS",
            summary=(
                "Personal data may be disclosed abroad when the Federal Council has found the "
                "destination's data protection adequate (the list in Annex 1 of the Data "
                "Protection Ordinance, which includes the EU and EEA states); otherwise only with "
                "safeguards such as standard data protection clauses recognised by the FDPIC or "
                "binding corporate rules, or under an exception. No rule requires the data to "
                "stay in Switzerland."
            ),
            legal_basis=(
                "Revised Federal Act on Data Protection (FADP) Art. 16, 17 and 19; Data "
                "Protection Ordinance (DPO) Art. 8 and Annex 1"
            ),
            tenant_duty=(
                "Tell data subjects when their personal data is disclosed abroad (FADP Art. 19 "
                "para. 4)."
            ),
            provenance=to_verify(
                FDPIC_TRANSFERS,
                DPO_ANNEX_1,
                what=(
                    "Lawyer (Swiss data protection): confirm that keeping a Swiss tenant's data "
                    "in an EU cell needs no safeguard beyond the DPO Annex 1 listing, and what the "
                    "tenant must tell data subjects about the disclosure abroad (FADP Art. 19)."
                ),
            ),
        ),
        ResidencyRule(
            code="EU_ADEQUACY_FOR_CH",
            summary=(
                "The European Union recognises Switzerland's data protection as adequate (a "
                "decision of 2000, confirmed under the GDPR in the Commission's report of 15 "
                "January 2024), so personal data can flow from an EU cell back to Switzerland "
                "without extra safeguards."
            ),
            legal_basis="European Commission adequacy decision for Switzerland",
            provenance=to_verify(
                FDPIC_ADEQUACY,
                EC_ADEQUACY,
                what=(
                    "Lawyer (Swiss data protection): confirm the EU adequacy decision for "
                    "Switzerland is in force and covers transfers from an EU cell back to Swiss "
                    "tenants."
                ),
            ),
        ),
    ),
)
