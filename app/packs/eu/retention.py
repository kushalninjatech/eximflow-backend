"""European Union: record retention per member state (#218, ADR 0330 "Member-state retention").

The union-wide row (customs declarations, 3 years) and the DE, FR and NL rows live in
`app/packs/eu/facts.py` and stay as they are. This module adds the other member states' own rows,
each read on the state's legislation portal or its tax or finance authority's guidance, accessed
2026-12-04. Every row is `to_verify` until a tax adviser in that state signs it off
(TICKET_STANDARD §10); `what=` names the check.

A member state's row applies to its tenants only (`CountryPack.narrowed_to`); where several rows
cover a document type, the longest wins. `StartEvent` has no "end of the VAT period" or "end of
the year the tax fell due": a row whose statute counts from one of those uses the nearest start
that is never earlier and says so in its notes (as the AE pack does, ADR 0329).

A statute that counts from the end of the calendar year in which the financial year closed (AT,
FI vouchers, SE) is kept one year longer than its period, from the end of the record's calendar
year: with a non-calendar financial year that calendar year can be the one after the record's.

States without a row: their primary source didn't answer from here (bot checks, timeouts). Until
each is sourced its tenants get only the union-wide customs row (3 years), and a workspace deletion
keeps trade records for `_global`'s default, 7 years from issue (`registry.record_retention`, ADR
0230 §6). Register entries EU-*-RECORD-RETENTION-UNSOURCED; the notes are below.
"""

# TODO(verify): Belgium record retention (Wetboek btw art. 60, Wetboek van economisch recht III.86).
# TODO(verify): Bulgaria record retention (Zakon za schetovodstvoto art. 12).
# TODO(verify): Cyprus record retention (VAT Law art. 43 and Tenth Annex; Companies Law).
# TODO(verify): Hungary record retention (Szamviteli torveny 169. par.).
# TODO(verify): Lithuania record retention (Finansines apskaitos istatymas; archive retention index).

from __future__ import annotations

from typing import Final

from app.packs.base import TRADE_RECORD_TYPES
from app.packs.eu.facts import ACCOUNTING_VOUCHERS
from app.packs.facts import RetentionRule, StartEvent, to_verify

ACCESSED: Final = "2026-12-04"
BUSINESS_RECORD_TYPES: Final = tuple(sorted(TRADE_RECORD_TYPES))
TAX_DOCUMENT_TYPES: Final = ("CI", "FREIGHT_INV")  # invoices issued and received


def _read(what: str) -> str:
    return f"{what}, accessed {ACCESSED}"


def _adviser(state: str, check: str) -> str:
    return f"A tax adviser in {state} confirms {check}."


_FY_CALENDAR = (
    "The statute counts from the end of the calendar year in which the financial year closed. "
    "With a non-calendar financial year that can be the calendar year after the record's, so "
    "EximFlow keeps the record one year longer than the statute's period, from the end of the "
    "record's calendar year: never earlier, and one year more than needed for a calendar "
    "financial year."
)


def _fy_calendar_check(years: int, rule: str) -> str:
    return (
        f"the {years} years of {rule}, and whether the extra year EximFlow adds (for a "
        "non-calendar financial year) can be dropped for a calendar financial year"
    )


# --- Austria: Bundesabgabenordnung § 132(1), RIS consolidated text in force since 13.01.1999.
AT_BAO: Final = "https://www.ris.bka.gv.at/Dokumente/Bundesnormen/NOR12057374/NOR12057374.html"
# --- Czechia: accounting act 563/1991 § 31 (Finanční správa summary) and VAT act 235/2004 § 35
# (General Financial Directorate information on invoicing).
CZ_ACCOUNTING: Final = (
    "https://financnisprava.gov.cz/cs/dane/dane/dan-z-prijmu/ucetnictvi/obecne-informace"
)
CZ_VAT: Final = "https://financnisprava.gov.cz/assets/cs/prilohy/d-seznam-dani/2013_Informace_GFR_k_fakturaci.PDF"
# --- Denmark: Bogføringsloven § 12, Skattestyrelsen's legal guide A.B.3.1.3.
DK_GUIDE: Final = "https://info.skat.dk/data.aspx?oid=2062750"
# --- Estonia: Raamatupidamise seadus § 12, Ministry of Finance guidance.
EE_GUIDE: Final = (
    "https://fin.ee/finantspoliitika-valissuhted/arvestusvaldkond/"
    "raamatupidamise-algdokumendid-arved-e-arved"
)
# --- Spain: Código de Comercio art. 30.1, BOE consolidated text.
ES_CCOM: Final = "https://www.boe.es/buscar/act.php?id=BOE-A-1885-6627#a30"
# #657 re-read (2026-12-10): Código de Comercio art. 30.1 unchanged; Ley 58/2003 (LGT) art. 66
# (four-year limitation) and art. 70 (formal duties last while it runs) are shorter.
ES_LGT: Final = "https://www.boe.es/buscar/act.php?id=BOE-A-2003-23186"
RECHECK: Final = "2026-12-10"
# --- Finland: Kirjanpitolaki 2 luku 10 §, suomi.fi and Vero guidance.
FI_SUOMI: Final = (
    "https://www.suomi.fi/yritykselle/talouden-hallinta-ja-verotus/yrityksen-taloushallinto/opas/"
    "kirjanpito-ja-taloushallinto/kirjanpidon-jarjestaminen"
)
FI_VERO: Final = (
    "https://www.vero.fi/yritykset-ja-yhteisot/perustaminen-ja-muutokset/uusi-yritys/"
    "kirjanpito-tilikausi-verokausi/"
)
# --- Greece: Law 4308/2014 art. 7(1), AADE legal library.
GR_LAW: Final = "http://elib.aade.gr/elib/printview?d=%2Fgr%2Fact%2F2014%2F4308%2Fmain%2Fchp%2F3%2F"
# --- Croatia: Zakon o računovodstvu (NN 85/2024) arts. 10 and 13, Narodne novine.
HR_LAW: Final = "https://narodne-novine.nn.hr/clanci/sluzbeni/2024_07_85_1474.html"
HR_AMENDMENT: Final = "https://narodne-novine.nn.hr/clanci/sluzbeni/2025_12_151_2254.html"
# --- Ireland: Taxes Consolidation Act 1997 s. 886, Revenue Tax and Duty Manual 38-03-17.
IE_TDM: Final = (
    "https://www.revenue.ie/en/tax-professionals/tdm/income-tax-capital-gains-tax-corporation-tax/"
    "part-38/38-03-17.pdf"
)
# --- Italy: Codice civile art. 2220, Normattiva.
IT_CC: Final = (
    "https://www.normattiva.it/uri-res/N2Ls?urn:nir:stato:regio.decreto:1942-03-16;262~art2220"
)
# #657 re-read (2026-12-10): the URN with the code's annex number (":2") opens art. 2220 itself;
# DPR 600/1973 art. 22 c. 2 keeps records until the period's assessment is final, even beyond art.
# 2220 (from 1 Jan 2027 in D.Lgs. 141/2026 art. 29 c. 2, same wording).
IT_CC_ART: Final = (
    "https://www.normattiva.it/uri-res/N2Ls?urn:nir:stato:regio.decreto:1942-03-16;262:2~art2220"
)
IT_DPR_600_22: Final = (
    "https://www.normattiva.it/uri-res/N2Ls?urn:nir:stato:decreto.del.presidente.della.repubblica:"
    "1973-09-29;600~art22"
)
# --- Luxembourg: Code de commerce art. 16, Legilux consolidated text of 1 November 2023.
LU_CCOM: Final = (
    "https://data.legilux.public.lu/filestore/eli/etat/leg/code/commerce/20231101/fr/html/"
    "eli-etat-leg-code-commerce-20231101-fr-html.html"
)
# --- Latvia: Grāmatvedības likums art. 28, likumi.lv.
LV_LAW: Final = "https://likumi.lv/ta/id/324249-gramatvedibas-likums"
# --- Malta: Value Added Tax Act (Cap. 406) art. 48(4), legislation.mt.
MT_VAT: Final = "https://legislation.mt/eli/cap/406/eng/pdf"
# --- Poland: Ordynacja podatkowa arts. 70 § 1 and 86 § 1, consolidated text Dz.U. 2026 poz. 622.
PL_OP: Final = "https://api.sejm.gov.pl/eli/acts/DU/2026/622/text.pdf"
# --- Portugal: Código do IRC art. 123.º(4), Portal das Finanças.
PT_CIRC: Final = (
    "https://info.portaldasfinancas.gov.pt/pt/informacao_fiscal/codigos_tributarios/circ_rep/"
    "Pages/irc123.aspx"
)
# --- Romania: Legea contabilității 82/1991 art. 25, ANAF guide on accounting documents (2020).
RO_ANAF: Final = (
    "https://static.anaf.ro/static/10/Anaf/AsistentaContribuabili_r/"
    "GhidDocumenteFinanciarContabile_2020.pdf"
)
# --- Sweden: Bokföringslag (1999:1078) 7 kap. 2 §, Riksdagen (amended through SFS 2024:342).
SE_BFL: Final = (
    "https://www.riksdagen.se/sv/dokument-och-lagar/dokument/svensk-forfattningssamling/"
    "bokforingslag-19991078_sfs-1999-1078/"
)
# --- Slovenia: ZDDV-1 art. 86, SPOT business portal.
SI_SPOT: Final = "https://spot.gov.si/sl/teme/vodenje-poslovnih-knjig"
# --- Slovakia: zákon 431/2002 § 35, Finančná správa FAQ.
SK_FAQ: Final = (
    "https://podpora.financnasprava.sk/980677-Uchov%C3%A1vanie-a-ochrana-%C3%BA%C4%8Dtovnej-"
    "dokument%C3%A1cie"
)

MEMBER_STATE_RETENTION: Final = (
    RetentionRule(
        code="BOOKS_AND_RECORDS",
        member_state="AT",
        name="Books, records and their vouchers; business papers relevant to tax",
        years=8,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Bundesabgabenordnung § 132(1): seven years from the end of the calendar year of the "
            "entries (vouchers and business papers: of the year they relate to)"
        ),
        document_types=BUSINESS_RECORD_TYPES,
        notes=(
            "Longer while they matter to a pending tax procedure.",
            "Business papers relevant to tax 'should' be kept seven years; books, records and "
            "vouchers must.",
            _FY_CALENDAR,
        ),
        provenance=to_verify(
            AT_BAO,
            _read("Bundesabgabenordnung § 132 (RIS, version in force since 13.01.1999)"),
            what=_adviser(
                "Austria",
                _fy_calendar_check(7, "BAO § 132(1)")
                + ", and that trade documents (invoices, customs and transport documents) are "
                "among the vouchers and business papers it covers",
            ),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_RECORDS",
        member_state="CZ",
        name="Accounting documents, books and records",
        years=5,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Zákon o účetnictví (563/1991 Sb.) § 31(2)(b) and (c): five years from the end of the "
            "accounting period they relate to"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=("Financial statements and annual reports: 10 years (§ 31(2)(a)).",),
        provenance=to_verify(
            CZ_ACCOUNTING,
            _read("Finanční správa, účetnictví - obecné informace (úschova účetních záznamů)"),
            what=_adviser("Czechia", "the 5 years of § 31 on the current e-Sbírka text"),
        ),
    ),
    RetentionRule(
        code="TAX_DOCUMENTS",
        member_state="CZ",
        name="VAT tax documents (invoices issued and received)",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Zákon o DPH (235/2004 Sb.) § 35: ten years from the end of the tax period in which "
            "the supply took place"
        ),
        document_types=TAX_DOCUMENT_TYPES,
        notes=(
            "The act counts from the end of the VAT period; EximFlow counts from the end of the "
            "calendar year, which is never earlier.",
        ),
        provenance=to_verify(
            CZ_VAT,
            _read("Informace GFŘ k fakturaci od 1. 1. 2013, § 35 zákona o DPH"),
            what=_adviser("Czechia", "the 10 years of VAT act § 35 on the current e-Sbírka text"),
        ),
    ),
    RetentionRule(
        code="BOOKS_AND_RECORDS",
        member_state="DK",
        name="Bookkeeping and accounting material",
        years=5,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Bogføringsloven § 12: five years from the end of the financial year the material "
            "relates to"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=("Some material is kept longer under other laws (e.g. investment goods).",),
        provenance=to_verify(
            DK_GUIDE,
            _read("Den juridiske vejledning 2026-2, A.B.3.1.3 (Skattestyrelsen)"),
            what=_adviser("Denmark", "the 5 years and the section of the current Bogføringslov"),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_RECORDS",
        member_state="EE",
        name="Accounting source documents and registers",
        years=7,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Raamatupidamise seadus § 12: seven years from the end of the financial year in which "
            "the transaction was recorded"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        provenance=to_verify(
            EE_GUIDE,
            _read("Rahandusministeerium, raamatupidamise algdokumendid, arved, e-arved"),
            what=_adviser("Estonia", "the 7 years of RPS § 12 on the Riigi Teataja text"),
        ),
    ),
    RetentionRule(
        code="BUSINESS_RECORDS",
        member_state="ES",
        name="Books, correspondence, documentation and receipts of the business",
        years=6,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Código de Comercio art. 30.1: six years from the last entry made in the books"
        ),
        document_types=BUSINESS_RECORD_TYPES,
        notes=(
            "The code counts from the last entry in the books; EximFlow counts from the close of "
            "the financial year the record belongs to.",
        ),
        provenance=to_verify(
            ES_CCOM,
            _read("Código de Comercio art. 30 (BOE consolidated text)"),
            f"{ES_CCOM}, Código de Comercio art. 30.1, accessed {RECHECK}",
            f"{ES_LGT}, Ley 58/2003 arts. 66 and 70, accessed {RECHECK}",
            what=_adviser(
                "Spain",
                "that the last entry in the books is the close of the financial year, and "
                "whether tax law (Ley General Tributaria) asks for longer",
            ),
        ),
    ),
    RetentionRule(
        code="BOOKS_AND_STATEMENTS",
        member_state="FI",
        name="Financial statements, annual report, books and their lists",
        years=10,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis="Kirjanpitolaki 2 luku 10 § 1 mom.: ten years from the end of the financial "
        "year",
        provenance=to_verify(
            FI_SUOMI,
            FI_VERO,
            _read("suomi.fi kirjanpidon järjestäminen; Vero kirjanpito, tilikausi, verokausi"),
            what=_adviser("Finland", "the 10 years of Kirjanpitolaki 2:10 on Finlex"),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_VOUCHERS",
        member_state="FI",
        name="Vouchers, business correspondence and other accounting material",
        years=7,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Kirjanpitolaki 2 luku 10 § 2 mom.: six years from the end of the year in which the "
            "financial year ended"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=(_FY_CALENDAR,),
        provenance=to_verify(
            FI_SUOMI,
            FI_VERO,
            _read("suomi.fi kirjanpidon järjestäminen; Vero kirjanpito, tilikausi, verokausi"),
            what=_adviser("Finland", _fy_calendar_check(6, "Kirjanpitolaki 2:10 on Finlex")),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_RECORDS",
        member_state="GR",
        name="Accounting records",
        years=5,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Law 4308/2014 art. 7(1): five years from the end of the period, or longer where other "
            "legislation says so"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=("Longer where tax law's limitation period is longer.",),
        provenance=to_verify(
            GR_LAW,
            _read("Law 4308/2014 chapter 3 (AADE legal library)"),
            what=_adviser(
                "Greece",
                "the 5 years of Law 4308/2014 art. 7 and the longer period the tax procedure "
                "code asks for",
            ),
        ),
    ),
    RetentionRule(
        code="BOOKS_AND_DOCUMENTS",
        member_state="HR",
        name="Business books and the bookkeeping documents behind them",
        years=11,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Zakon o računovodstvu (NN 85/2024) arts. 10(2), 10(8) and 13: at least eleven years "
            "from the last day of the business year"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=(
            "Since NN 151/2025 the fiscalisation law may set another period for some documents "
            "(e-invoices).",
        ),
        provenance=to_verify(
            HR_LAW,
            HR_AMENDMENT,
            _read("Zakon o računovodstvu NN 85/2024 and NN 151/2025 (Narodne novine)"),
            what=_adviser(
                "Croatia",
                "the 11 years and what the fiscalisation law sets for e-invoices",
            ),
        ),
    ),
    RetentionRule(
        code="TAX_RECORDS",
        member_state="IE",
        name="Records and linking documents (invoices, statements, receipts)",
        years=6,
        start=StartEvent.TRANSACTION_END,
        legal_basis=(
            "Taxes Consolidation Act 1997 s. 886: six years from the completion of the "
            "transactions, acts or operations they relate to"
        ),
        document_types=BUSINESS_RECORD_TYPES,
        notes=(
            "Counted from the completion of the transaction the record relates to, which can be "
            "later than the invoice date.",
            "Longer where a return was not made, or while an enquiry, audit or appeal is open.",
        ),
        provenance=to_verify(
            IE_TDM,
            _read("Revenue Tax and Duty Manual Part 38-03-17 (updated December 2024)"),
            what=_adviser(
                "Ireland",
                "the 6 years of TCA s. 886, counted from the completion of the transaction the "
                "record relates to",
            ),
        ),
    ),
    RetentionRule(
        code="BOOKS_AND_INVOICES",
        member_state="IT",
        name="Accounting records, invoices and letters received and sent",
        years=10,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Codice civile art. 2220: ten years from the date of the last entry; invoices, letters "
            "and telegrams received and copies of those sent for the same period"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=(
            "The code counts from the last entry in the books; EximFlow counts from the close of "
            "the financial year the record belongs to.",
        ),
        provenance=to_verify(
            IT_CC,
            _read("Codice civile art. 2220 (Normattiva, version 2)"),
            f"{IT_CC_ART}, Codice civile art. 2220, accessed {RECHECK}",
            f"{IT_DPR_600_22}, DPR 600/1973 art. 22 c. 2, accessed {RECHECK}",
            what=_adviser(
                "Italy",
                "that the last entry is the close of the financial year, and whether tax law "
                "(DPR 600/1973 art. 22) keeps records longer while an assessment is open",
            ),
        ),
    ),
    RetentionRule(
        code="BOOKS_AND_INVOICES",
        member_state="LU",
        name="Books, supporting documents and correspondence",
        years=10,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Code de commerce art. 16: the documents of arts. 11, 12, 14 and 15 are kept ten years "
            "from the close of the financial year they relate to"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        provenance=to_verify(
            LU_CCOM,
            _read("Code de commerce art. 16 (Legilux, consolidated 1 November 2023)"),
            what=_adviser("Luxembourg", "the 10 years and the documents arts. 11-15 cover"),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_REGISTERS",
        member_state="LV",
        name="Inventory lists, accounting registers and accounting organisation documents",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="Grāmatvedības likums art. 28(2): ten years",
        provenance=to_verify(
            LV_LAW,
            _read("Grāmatvedības likums art. 28 (likumi.lv)"),
            what=_adviser(
                "Latvia",
                "the 10 years; the law states no start, so the end of the calendar year is assumed",
            ),
        ),
    ),
    RetentionRule(
        code="SUPPORTING_DOCUMENTS",
        member_state="LV",
        name="Supporting documents",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Grāmatvedības likums art. 28(5): as long as needed to trace the transaction, at least "
            "five years"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        provenance=to_verify(
            LV_LAW,
            _read("Grāmatvedības likums art. 28 (likumi.lv)"),
            what=_adviser(
                "Latvia",
                "the 5-year minimum and whether tax law asks for longer; the law states no start, "
                "so the end of the calendar year is assumed",
            ),
        ),
    ),
    RetentionRule(
        code="VAT_RECORDS",
        member_state="MT",
        name="VAT records, invoices and supporting documents",
        years=6,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Value Added Tax Act (Cap. 406) art. 48(4): at least six years from the end of the "
            "year to which they relate"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        provenance=to_verify(
            MT_VAT,
            _read("Value Added Tax Act Cap. 406 art. 48 (legislation.mt)"),
            what=_adviser(
                "Malta",
                "the 6 years of VAT Act art. 48(4) and whether the Companies Act asks for longer",
            ),
        ),
    ),
    RetentionRule(
        code="TAX_RECORDS",
        member_state="PL",
        name="Tax books and the documents behind them",
        years=6,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Ordynacja podatkowa art. 86 § 1 with art. 70 § 1: until the tax liability is "
            "time-barred, five years from the end of the calendar year in which the tax fell due"
        ),
        document_types=BUSINESS_RECORD_TYPES,
        notes=(
            "The tax on a calendar year's records falls due in that year or the next, so "
            "EximFlow keeps them six years from the end of the record's calendar year, which is "
            "never earlier for a calendar financial year.",
            "Longer when the limitation period is suspended or interrupted.",
        ),
        provenance=to_verify(
            PL_OP,
            _read("Ordynacja podatkowa, tekst jednolity Dz.U. 2026 poz. 622, arts. 70 and 86"),
            what=_adviser(
                "Poland",
                "the time-bar rule and the six years counted from the end of the record's year, "
                "and the accounting act's own periods (ustawa o rachunkowości art. 74)",
            ),
        ),
    ),
    RetentionRule(
        code="BOOKS_AND_RECORDS",
        member_state="PT",
        name="Books, accounting records and their supporting documents",
        years=10,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis="Código do IRC art. 123.º(4): ten years",
        document_types=ACCOUNTING_VOUCHERS,
        provenance=to_verify(
            PT_CIRC,
            _read("Código do IRC art. 123.º (Portal das Finanças)"),
            what=_adviser(
                "Portugal",
                "the 10 years; the article states no start, so the close of the financial year "
                "is assumed",
            ),
        ),
    ),
    RetentionRule(
        code="BOOKS_AND_INVOICES",
        member_state="RO",
        name="Mandatory accounting registers and supporting documents",
        years=10,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis=(
            "Legea contabilității 82/1991 art. 25(1): ten years from the close of the financial "
            "year in which they were drawn up"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=(
            "Payroll: 50 years. A finance minister's order may set 5 years for some registers "
            "and documents.",
        ),
        provenance=to_verify(
            RO_ANAF,
            _read(
                "ANAF, Ghid privind întocmirea și utilizarea documentelor financiar-contabile, "
                "2020, §2.1.1"
            ),
            what=_adviser(
                "Romania",
                "the 10 years on the current text of Law 82/1991 and which documents the "
                "minister's order keeps for 5 years",
            ),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_RECORDS",
        member_state="SE",
        name="Accounting information (räkenskapsinformation)",
        years=8,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Bokföringslag (1999:1078) 7 kap. 2 §: until the end of the seventh year after the end "
            "of the calendar year in which the financial year closed"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=(_FY_CALENDAR,),
        provenance=to_verify(
            SE_BFL,
            _read("Bokföringslag (1999:1078) 7 kap. 2 § (Riksdagen, through SFS 2024:342)"),
            what=_adviser("Sweden", _fy_calendar_check(7, "BFL 7:2")),
        ),
    ),
    RetentionRule(
        code="INVOICES",
        member_state="SI",
        name="Copies of invoices issued and invoices received",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Zakon o davku na dodano vrednost (ZDDV-1) art. 86: ten years after the end of the "
            "year the invoices relate to"
        ),
        document_types=TAX_DOCUMENT_TYPES,
        notes=("Invoices for immovable property: 20 years.",),
        provenance=to_verify(
            SI_SPOT,
            _read("SPOT, vodenje poslovnih knjig (hramba računov)"),
            what=_adviser(
                "Slovenia",
                "the 10 years of ZDDV-1 art. 86 and the books' own period (ZDavP-2)",
            ),
        ),
    ),
    RetentionRule(
        code="ACCOUNTING_RECORDS",
        member_state="SK",
        name="Accounting documents, books and records",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Zákon o účtovníctve (431/2002 Z. z.) § 35(3): ten years following the year they "
            "relate to"
        ),
        document_types=ACCOUNTING_VOUCHERS,
        notes=("At least until the right to assess the tax lapses, where that is later.",),
        provenance=to_verify(
            SK_FAQ,
            _read("Finančná správa, uchovávanie a ochrana účtovnej dokumentácie"),
            what=_adviser("Slovakia", "the 10 years of § 35 on the Slov-Lex text"),
        ),
    ),
)
