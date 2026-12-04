"""Canada: duty drawback, the Duties Relief Program (duty deferral) and the Export Distribution
Centre program, for the refund tracker (ADR 0045, ADR 0126).

Read 2026-12-04 against the Customs Tariff (S.C. 1997, c. 36, current to 2026-11-12), the Goods
Imported and Exported Refund and Drawback Regulations (SOR/96-42), the Duties Relief Regulations
(SOR/96-44), the Imported Goods Records Regulations (SOR/86-1011), the Excise Tax Act s.273.1,
CBSA Memoranda D7-4-1 (12 Nov 2024), D7-4-2 and D7-4-3 (21 Oct 2024) and CRA bulletin B-088:

- Drawback: the application is made "within four years ... after the goods in respect of which
  it is made are released" (Customs Tariff s.113(3)(c); D7-4-2 para. 13); spirits, wine or beer
  under s.89(1)(b) within five years after release (SOR/96-42 s.10). The goods are exported (or
  deemed exported) before the claim is filed (D7-4-2 para. 14). Equivalent goods of the same class
  (s.89(1)(d)-(e)) are exported within two years after release (SOR/96-42 s.4(c)-(e)). Form K32
  is filed in the CARM Client Portal, with waivers (K32A, K32B) from every other eligible claimant
  (s.119; D7-4-2 paras. 6, 11-12). Interest runs from the 91st day after the claim is received
  (s.127). GST/HST is never drawn back (D7-4-2 para. 4).
- Duties Relief Program: a licence (Form K90) lets duties be deferred on import; the goods are
  exported within four years after release, five for spirits, wine or beer, two for equivalent
  goods (SOR/96-44 s.7; D7-4-1 para. 12). Duties on goods that no longer qualify are paid within
  90 days (D7-4-1 para. 27); exports to the US or Mexico are reported and their customs duties
  paid within 60 days (Customs Tariff s.95(1)(a); D7-4-3 para. 29). Records are kept six years
  after the relief is granted (SOR/86-1011 s.3.1(d)).
- Export Distribution Centre: a CRA authorization (Form GST528) to buy and import inventory
  without GST/HST, for a registrant that doesn't substantially alter property, keeps value added
  on customers' goods to 10% (non-basic services) or 20% (total), and has an export revenue
  percentage of at least 90%; it ends three years after it takes effect, and is deemed revoked
  after a year with export revenue under 80% (Excise Tax Act s.273.1(7), (11), (12)). It has no
  claim window, so none is given.

Every window, programme and parameter here is to verify by a Canadian customs broker or tax
adviser (`verified=False` / `verify`, register entries CA-DRAWBACK, CA-DUTIES-RELIEF, CA-EDC).
Nothing is filed for the tenant: the claim is filed in CARM by the claimant or its broker
(hard rule 9).
"""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    ClaimStep,
    ClaimType,
    ClaimWindow,
    DeadlineAnchor,
    IncentiveProgram,
    PackParameter,
    ProgrammeKind,
    ReliefTerms,
)
from app.packs.incentives import (
    date_fact_required,
    declaration_required,
    exported_within,
    fact_required,
)

_LAWS = "https://laws-lois.justice.gc.ca/eng/"
CT_FULL = _LAWS + "acts/C-54.011/FullText.html"  # ss.96, 97, 119 (section pages time out)
CT_S89 = _LAWS + "acts/C-54.011/section-89.html"
CT_S95 = _LAWS + "acts/C-54.011/section-95.html"
CT_S113 = _LAWS + "acts/C-54.011/section-113.html"
CT_S127 = _LAWS + "acts/C-54.011/section-127.html"
SOR_96_42 = _LAWS + "regulations/SOR-96-42/FullText.html"
SOR_96_44 = _LAWS + "regulations/SOR-96-44/FullText.html"
SOR_86_1011 = _LAWS + "regulations/SOR-86-1011/FullText.html"
ETA_S273_1 = _LAWS + "acts/E-15/section-273.1.html"
# The memoranda are cited by their PDFs: the 2024 text (and its paragraph numbers) is only there.
# The d7-4-1 HTML page still shows the 2015 text, and the d7-4-2 HTML page is a stub linking to
# the d7/ PDF (read 2026-12-04).
_D_MEMO = "https://www.cbsa-asfc.gc.ca/publications/dm-md/"
D7_4_1 = _D_MEMO + "pdf/d7-4-1-eng.pdf"
D7_4_2 = _D_MEMO + "d7/d7-4-2-eng.pdf"
D7_4_3 = _D_MEMO + "pdf/d7-4-3-eng.pdf"
CRA_B088 = (
    "https://www.canada.ca/en/revenue-agency/services/forms-publications/publications/b-088/"
    "export-distribution-centre-program.html"
)
CRA_GST528 = "https://www.canada.ca/en/revenue-agency/services/forms-publications/forms/gst528.html"

# Claim facts: the CAD the imported goods were accounted on, and their release date (the
# `import_date` fact every IMPORT_DATE window counts from).
IMPORT_TRANSACTION = "import_transaction"
IMPORT_DATE = "import_date"

FOUR_YEARS, FIVE_YEARS, TWO_YEARS = 48, 60, 24
_BROKER = "customs broker, Canada"

# ------------------------------------------------------------------------------- drawback

DRAWBACK_WINDOW = ClaimWindow(
    anchor=DeadlineAnchor.IMPORT_DATE,
    months=FOUR_YEARS,
    basis="within four years after the imported goods were released (Customs Tariff "
    "s.113(3)(c); CBSA D7-4-2 para. 13)",
    sources=(CT_S113, D7_4_2),
    lapses=True,
    verified=False,
    verify="Customs Tariff s.113(3)(c) and D7-4-2 para. 13: a drawback claim is filed within four "
    "years of the release date of the imported goods and a later claim is refused; the release "
    f"date is what the claim's import date holds ({_BROKER})",
)

DRAWBACK_SPIRITS_WINDOW = ClaimWindow(
    anchor=DeadlineAnchor.IMPORT_DATE,
    months=FIVE_YEARS,
    basis="within five years after the imported spirits, wine or beer were released "
    "(SOR/96-42 s.10; CBSA D7-4-2 para. 13)",
    sources=(SOR_96_42, D7_4_2),
    lapses=True,
    verified=False,
    verify="SOR/96-42 s.10: spirits, wine or beer imported under Customs Tariff s.89(1)(b) are "
    "claimed within five years after release; D7-4-2 para. 13 words it for spirits used to make "
    f"exported distilled spirits ({_BROKER})",
)

DRAWBACK_CLAIM_TYPES = (
    ClaimType(
        "SAME_CONDITION",
        "Exported in the same condition",
        "Customs Tariff ss.89(1)(a), 113(1)(a)",
        notes=(
            "Not used in Canada except for display or demonstration, or in developing or "
            "producing goods for export (D7-4-2 para. 2).",
        ),
    ),
    ClaimType(
        "PROCESSED",
        "Processed in Canada, or consumed or expended in processing",
        "Customs Tariff ss.89(1)(b)-(c), 113(1)(a)",
        records=("Processing records showing the imported goods in the exported goods",),
        notes=(
            "Fuel and plant equipment don't qualify as consumed or expended goods "
            "(D7-4-2 para. 19).",
        ),
    ),
    ClaimType(
        "EQUIVALENT",
        "Equivalent goods of the same class",
        "Customs Tariff ss.89(1)(d)-(e), 113(1)(a); SOR/96-42 s.4(c)-(e)",
        records=("Production records showing the imported goods were used first, in the plant",),
        notes=("Export within two years of the imported goods' release (SOR/96-42 s.4).",),
    ),
    ClaimType(
        "SPIRITS_WINE_BEER",
        "Spirits, wine or beer",
        "Customs Tariff s.89(1)(b); SOR/96-42 s.10",
        windows=(DRAWBACK_SPIRITS_WINDOW,),
        notes=("Claim within five years of release.",),
    ),
)

DRAWBACK_RULES = (
    declaration_required("export declaration (or CERS proof of report)"),
    fact_required(
        IMPORT_TRANSACTION,
        "import_transaction_missing",
        "Add the transaction number of the CAD the imported goods were accounted on.",
    ),
    date_fact_required(
        IMPORT_DATE,
        "import_date_missing",
        "Add the date the imported goods were released; the four-year window counts from it.",
    ),
    exported_within(
        months=TWO_YEARS,
        from_key=IMPORT_DATE,
        code="exported_after_window",
        message="This export is more than two years after the imported goods were released; "
        "equivalent goods must be exported within two years to qualify (SOR/96-42 s.4).",
        claim_types=frozenset({"EQUIVALENT"}),
    ),
)

DRAWBACK = IncentiveProgram(
    "DRAWBACK",
    "Duty drawback (Customs Tariff s.113)",
    rules=DRAWBACK_RULES,
    declaration_fields=(IMPORT_TRANSACTION, IMPORT_DATE),
    kind=ProgrammeKind.DRAWBACK,
    sources=(CT_S113, CT_S89, SOR_96_42, D7_4_2, D7_4_3, CT_FULL, CT_S127, SOR_86_1011),
    windows=(DRAWBACK_WINDOW,),
    claim_types=DRAWBACK_CLAIM_TYPES,
    steps=(
        ClaimStep(
            "Import and pay the duties",
            "your customs broker",
            "The CAD transaction number and release date tie the claim to the import.",
        ),
        ClaimStep(
            "Export and keep the proof",
            "you",
            "The goods are exported, or deemed exported, before the claim is filed "
            "(D7-4-2 para. 14).",
        ),
        ClaimStep(
            "Collect the waivers",
            "you",
            "Form K32A or K32B from every other person who could claim (Customs Tariff s.119; "
            "D7-4-2 paras. 11-12).",
        ),
        ClaimStep(
            "File Form K32 in the CARM Client Portal",
            "you or your customs broker",
            "Within four years of release, five for spirits, wine or beer, with the supporting "
            "documents (D7-4-2 paras. 6-7 and 13).",
        ),
        ClaimStep(
            "Claim processed",
            "the CBSA",
            "Interest runs from the 91st day after the claim is received until the drawback is "
            "granted (Customs Tariff s.127).",
        ),
        ClaimStep("Drawback received", "the CBSA"),
    ),
    records=(
        "CAD transaction number and release date of the imported goods",
        "Commercial invoice of the export sale and evidence of export (D7-4-2 para. 7)",
        "Waivers from other eligible claimants: Form K32A or K32B (Customs Tariff s.119)",
        "Satisfactory evidence of the duties paid on entry, for exports to the United States or "
        "Mexico (D7-4-3)",
        "Keep import records six years after importation (Imported Goods Records Regulations s.2)",
    ),
    notes=(
        "You or your customs broker file the claim in CARM; EximFlow tracks it and never files.",
        "GST/HST paid on import is not refunded by drawback (D7-4-2 para. 4).",
        "For exports to the United States or Mexico, the drawback is at most the lesser of the "
        "Canadian duties and the duties paid there, and SIMA duties aren't drawn back "
        "(Customs Tariff ss.96-97).",
    ),
    verified=False,
    verify="the claim types, steps and records against Customs Tariff ss.89, 113, 119 and 127, "
    f"SOR/96-42 and CBSA D7-4-2 / D7-4-3 ({_BROKER})",
)

# ------------------------------------------------------------------- duties relief (deferral)


def _relief_window(months: int, basis: str, sources: tuple[str, ...], verify: str) -> ClaimWindow:
    """An export deadline under the relief: past it, the deferred duties become payable (the
    relief isn't lost to a late claim, so the window doesn't lapse)."""
    return ClaimWindow(
        anchor=DeadlineAnchor.IMPORT_DATE,
        months=months,
        basis=basis,
        sources=sources,
        verified=False,
        verify=verify,
    )


DUTY_RELIEF_WINDOW = _relief_window(
    FOUR_YEARS,
    "export within four years after the imported goods were released (Duties Relief "
    "Regulations s.7(1); CBSA D7-4-1 para. 12)",
    (SOR_96_44, D7_4_1),
    "SOR/96-44 s.7(1) and D7-4-1 para. 12: goods imported under the Duties Relief Program are "
    f"exported within four years of their release date ({_BROKER})",
)

DUTY_RELIEF_CLAIM_TYPES = (
    ClaimType(
        "SAME_CONDITION",
        "Exported in the same condition",
        "Customs Tariff s.89(1)(a); Duties Relief Regulations s.7(1)",
    ),
    ClaimType(
        "PROCESSED",
        "Processed in Canada, or consumed or expended in processing",
        "Customs Tariff s.89(1)(b)-(c); Duties Relief Regulations s.7(1)",
    ),
    ClaimType(
        "EQUIVALENT",
        "Equivalent goods of the same class",
        "Customs Tariff s.89(1)(d)-(e); Duties Relief Regulations s.7(3)",
        windows=(
            _relief_window(
                TWO_YEARS,
                "export within two years after the imported goods were released (Duties "
                "Relief Regulations s.7(3); CBSA D7-4-1 para. 21)",
                (SOR_96_44, D7_4_1),
                "SOR/96-44 s.7(3) and D7-4-1 para. 21: goods made with equivalent goods of the "
                f"same class are exported within two years of the imported goods' release ({_BROKER})",
            ),
        ),
    ),
    ClaimType(
        "SPIRITS_WINE_BEER",
        "Spirits, wine or beer",
        "Customs Tariff s.89(1)(b); Duties Relief Regulations s.7(2)",
        windows=(
            _relief_window(
                FIVE_YEARS,
                "export within five years after the spirits, wine or beer were released "
                "(Duties Relief Regulations s.7(2); CBSA D7-4-1 para. 12)",
                (SOR_96_44, D7_4_1),
                "SOR/96-44 s.7(2): imported spirits, wine or beer under relief are exported "
                f"within five years after release ({_BROKER})",
            ),
        ),
    ),
)

DUTY_RELIEF_RULES = (
    fact_required(
        "authorisation_ref",
        "licence_missing",
        "Add the Duties Relief Program licence number the goods were imported under.",
    ),
    date_fact_required(
        IMPORT_DATE,
        "import_date_missing",
        "Add the date the goods were released; the export deadline counts from it.",
    ),
)

DUTY_DEFERRAL = IncentiveProgram(
    "DUTY_DEFERRAL",
    "Duties Relief Program (duty deferral)",
    TradeDirection.IMPORT,
    rules=DUTY_RELIEF_RULES,
    declaration_fields=("authorisation_ref", IMPORT_DATE),
    kind=ProgrammeKind.RELIEF,
    sources=(CT_S89, SOR_96_44, D7_4_1, D7_4_3, CT_S95, SOR_86_1011),
    windows=(DUTY_RELIEF_WINDOW,),
    claim_types=DUTY_RELIEF_CLAIM_TYPES,
    relief=ReliefTerms(
        authorisation_label="Duties Relief Program licence number",
        debit="Goods accounted on a CAD with the licence number in the Special Auth Duty Relief "
        "Licence field; duties are deferred (D7-4-1 para. 10)",
        discharge="Export within the time limit, transfer to another licence holder, payment of "
        "the relieved duties, reclassification as duty-free, transfer to another relief program "
        "or destruction under the obsolete-goods regulations (D7-4-1 para. 11)",
        closing="No period return is set; the CBSA audits periodically and may ask for an "
        "activity summary since the last audit (D7-4-1 para. 14)",
        sources=(D7_4_1, SOR_96_44),
    ),
    steps=(
        ClaimStep(
            "Apply on Form K90",
            "you",
            "In the CARM Client Portal; the CBSA visits to confirm your control records "
            "(D7-4-1 paras. 6-8).",
        ),
        ClaimStep("Licence issued", "the CBSA", "Not retroactive (D7-4-1 para. 13)."),
        ClaimStep(
            "Import under the licence",
            "your customs broker",
            "Licence number in the Special Auth Duty Relief Licence field of the CAD.",
        ),
        ClaimStep(
            "Export in time",
            "you",
            "Within four years of release; two for equivalent goods, five for spirits, wine or "
            "beer (Duties Relief Regulations s.7).",
        ),
        ClaimStep(
            "Pay duties on goods that no longer qualify",
            "you",
            "A CAD adjustment, paid within 90 days of the day they stopped qualifying "
            "(D7-4-1 paras. 25-27).",
        ),
        ClaimStep(
            "Exports to the United States or Mexico",
            "you",
            "Report the export and pay the deferred customs duties within 60 days unless "
            "satisfactory evidence reduces them (Customs Tariff s.95; D7-4-3 para. 29).",
        ),
    ),
    records=(
        "The licence number and the approved Form K90",
        "Control records of receipts, processing and movement of the goods (D7-4-1 para. 7)",
        "Transfer certificates: Form K32A or commercial documents (D7-4-1 paras. 15-16)",
        "Proof of export",
        "Keep these records six years after the relief is granted (Imported Goods Records "
        "Regulations s.3.1(d))",
    ),
    notes=(
        "A relief, not a refund: duties are deferred while the goods are held for export.",
        "GST/HST is not relieved by this program; the EDC and EOPS programs relieve it "
        "(D7-4-1 paras. 4-5).",
        "Duties paid before the licence is issued are recovered by drawback (D7-4-1 para. 13).",
    ),
    verified=False,
    verify="the licence process, discharges and records against Customs Tariff ss.89-95, "
    f"SOR/96-44 and CBSA D7-4-1 / D7-4-3 ({_BROKER})",
)

# --------------------------------------------------------------- export distribution centre

EDC = IncentiveProgram(
    "EDC",
    "Export Distribution Centre program",
    kind=ProgrammeKind.RELIEF,
    sources=(ETA_S273_1, CRA_B088, CRA_GST528),
    steps=(
        ClaimStep(
            "Apply on Form GST528",
            "you",
            "To the CRA, for a new authorization or a renewal (Excise Tax Act s.273.1(8)).",
        ),
        ClaimStep(
            "Authorization issued",
            "the CRA",
            "In writing, with its effective and expiry dates and the number you quote "
            "(s.273.1(9)).",
        ),
        ClaimStep(
            "Give suppliers your EDC certificate",
            "you",
            "With the authorization number and expiry date, to buy inventory without GST/HST "
            "(CRA B-088).",
        ),
        ClaimStep(
            "Import without GST/HST",
            "your customs broker",
            "Quoting the authorization number when the goods are accounted for (s.273.1(9)).",
        ),
        ClaimStep(
            "Check the conditions each fiscal year",
            "you",
            "An export revenue percentage under 80%, or a substantial alteration of property, "
            "revokes the authorization after the year (s.273.1(11)).",
        ),
        ClaimStep(
            "Renew before it ends",
            "you",
            "An authorization ends three years after it took effect (s.273.1(12)).",
        ),
    ),
    records=(
        "The CRA's notice of authorization with its number, effective date and expiry date",
        "Export revenue percentage and value-added calculations for each fiscal year",
        "EDC certificates given to suppliers",
    ),
    notes=(
        "For GST/HST registrants engaged exclusively in commercial activities (s.273.1(7)).",
        "No manufacturing or production: no substantial alteration of property in the year.",
        "Value added on customers' goods at most 10% from non-basic services, or 20% in total.",
        "Export revenue at least 90% of specified total revenue for the year.",
        "A GST/HST relief administered by the CRA; customs duties are not relieved.",
    ),
    verified=False,
    verify="the EDC conditions and process against Excise Tax Act s.273.1 and CRA B-088 (dated "
    "October 2001; the GST528 form now replaces its written application) "
    "(tax adviser, Canada)",
)

# -------------------------------------------------------------------------------- parameters

PARAMETERS = (
    PackParameter(
        key="drawback_interest_from_day",
        label="Interest on a drawback runs from this day after the claim is received",
        value="91",
        unit="day",
        sources=(CT_S127, D7_4_2),
        applies_to="drawback claims (Customs Tariff s.127)",
        verify=f"Customs Tariff s.127(1) and D7-4-2 para. 29 ({_BROKER})",
    ),
    PackParameter(
        key="duty_relief_cusma_report_days",
        label="Exports to the United States or Mexico under duty relief are reported and the "
        "deferred customs duties paid within",
        value="60",
        unit="days",
        sources=(CT_S95, D7_4_3),
        applies_to="Duties Relief Program (Customs Tariff s.95(1)(a))",
        verify=f"Customs Tariff s.95(1)(a) and D7-4-3 para. 29 ({_BROKER})",
    ),
    PackParameter(
        key="duty_relief_record_retention",
        label="Duties Relief Program records kept after the relief is granted",
        value="6",
        unit="years",
        sources=(SOR_86_1011,),
        applies_to="Duties Relief Program (Imported Goods Records Regulations s.3.1(d))",
        verify=f"Imported Goods Records Regulations s.3.1(d) ({_BROKER})",
    ),
    PackParameter(
        key="edc_export_revenue_min",
        label="Export revenue percentage an EDC authorization needs for the year",
        value="90",
        unit="%",
        sources=(ETA_S273_1, CRA_B088),
        applies_to="Export Distribution Centre program (Excise Tax Act s.273.1(7)(c))",
        verify="Excise Tax Act s.273.1(7)(c); under 80% the authorization is deemed revoked "
        "(s.273.1(11)(c)) (tax adviser, Canada)",
    ),
    PackParameter(
        key="edc_authorization_years",
        label="An EDC authorization ends this long after it takes effect",
        value="3",
        unit="years",
        sources=(ETA_S273_1, CRA_B088),
        applies_to="Export Distribution Centre program (Excise Tax Act s.273.1(12))",
        verify="Excise Tax Act s.273.1(12)(b) (tax adviser, Canada)",
    ),
)
