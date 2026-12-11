"""India: export incentive, refund and relief programmes for the tracker (ADR 0045, ADR 0126).

Checked 2026-12-02:

- RoDTEP: the claim is the item-level declaration on the shipping bill; the credit issues after
  the LEO and the export manifest (Customs Notification 76/2021-Cus (N.T.)). The exporter creates
  the e-scrip within one year of the scroll, else the system creates it (Electronic Duty Credit
  Ledger Regulations 2021 reg. 4(1); Bengaluru Customs PN 34/2021); e-scrips are valid two years
  (Notification 79/2022-Cus (N.T.); PN 09/2022). The scheme runs to 31 Dec 2026 (DGFT
  Notification 41/2026-27). No separate claim deadline exists, so no window.
- RoSCTL: declared on the shipping bill like RoDTEP (PN 35/2021); extended to 31 Dec 2026 (PIB
  release of the Ministry of Textiles, 30.09.2026; the notification itself not found on an official
  site, read 2026-12-09).
- Drawback: TODO(verify) the Drawback Rules 2017 are cited from a secondary copy; no official copy
  of G.S.R. 1177(E) was found on cbic.gov.in, taxinformation.cbic.gov.in or egazette.gov.in
  (searched 2026-12-09).
- IGST refund: the shipping bill is the refund application once the export manifest and GSTR-3B
  are filed (CGST Rules r. 96(1)); refunds are applied for within two years of the relevant date,
  for goods by sea or air the day the ship or aircraft leaves India (CGST Act s. 54(1), Expl. 2).
- Advance Authorisation: export obligation within 18 months of issue (HBP 2023 para 4.40(a));
  EODC application within six months after it ends (para 4.43(b)).
"""

from __future__ import annotations

from datetime import date

from app.packs.base import (
    ClaimStep,
    ClaimWindow,
    DeadlineAnchor,
    IncentiveProgram,
    ProgrammeKind,
    ReliefTerms,
)
from app.packs.in_.payments import (
    DECLARATION_FIELDS,
    DECLARATION_ONLY,
    DRAWBACK_RULES,
    IGST_REFUND_RULES,
    RODTEP_RULES,
)

PN_34_2021 = "https://bangalorecustoms.gov.in/wp-content/uploads/2024/05/mcc_pn_34_2021.pdf"
PN_35_2021 = "https://bangalorecustoms.gov.in/wp-content/uploads/2024/05/mcc_pn_35_2021.pdf"
PN_09_2022 = "https://bangalorecustoms.gov.in/wp-content/uploads/2023/12/cco_pn_09_2022-1.pdf"
HBP_CH4 = "https://content.dgft.gov.in/Website/HBP_07_2026_Chapter_04.pdf"
FTP_CH4 = "https://content.dgft.gov.in/Website/Chapter_4_Revised_FTP_2026.pdf"
DGFT_41_2026 = (
    "https://content.dgft.gov.in/Website/dgftprod/be0b7ef2-e1e3-48a1-adc8-529ba4de48c5/"
    "RODTEP%20NOTIFICATION.pdf"
)
# PIB release "Ministry of Textiles extends RoSCTL Scheme till 31 December 2026" (30.09.2026).
ROSCTL_2026 = "https://pib.gov.in/PressReleasePage.aspx?PRID=2317338"
DRAWBACK_RULES_COPY = "https://taxguru.in/?p=624490"
CGST_RULE_96 = (
    "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/"
    "chapter10/rule96_v1.00.html"
)
CGST_S54 = (
    "https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/"
    "active/chapter11/section54_v1.00.html"
)

SCHEME_END = date(2026, 12, 31)
_EGM = ClaimStep("Export manifest (EGM)", "the shipping line", "Filed after sailing.")
_LEO = ClaimStep("Let export order (LEO)", "customs")

RODTEP = IncentiveProgram(
    "RODTEP",
    "RoDTEP (Remission of Duties and Taxes on Exported Products)",
    rules=RODTEP_RULES,
    declaration_fields=(*DECLARATION_FIELDS, "rodtep_claimed", "rodtep_amount"),
    kind=ProgrammeKind.INCENTIVE,
    opened_by_fact="rodtep_claimed",  # #703: the shipping bill is the claim
    claimed_amount_fact="rodtep_amount",
    sources=(DGFT_41_2026, PN_34_2021, PN_09_2022, HBP_CH4),
    effective_to=SCHEME_END,
    steps=(
        ClaimStep(
            "Declare RoDTEP on the shipping bill",
            "your customs broker",
            "Item by item; the declaration is the claim.",
        ),
        _LEO,
        _EGM,
        ClaimStep("Scroll generated", "customs", "The credit is listed in your ledger on ICEGATE."),
        ClaimStep(
            "Create the e-scrip",
            "you",
            "Within one year of the scroll, else ICEGATE creates it.",
        ),
        ClaimStep(
            "Use or transfer the e-scrip",
            "you",
            "Within its two-year validity; unused credit lapses.",
        ),
        ClaimStep(
            "Annual RoDTEP return",
            "you",
            "Missed past 30 June, further scrolls stop (HBP 2023 para 4.94).",
        ),
    ),
    records=(
        "Shipping bill with the RoDTEP declaration on each item",
        "Export manifest (EGM)",
        "e-scrip number and its use or transfer",
    ),
    notes=(
        "Exports up to 31 Dec 2026 (DGFT Notification 41/2026-27).",
        "e-scrips are valid two years from creation.",
    ),
)

ROSCTL = IncentiveProgram(
    "ROSCTL",
    "RoSCTL (Rebate of State and Central Taxes and Levies)",
    rules=DECLARATION_ONLY,
    kind=ProgrammeKind.INCENTIVE,
    sources=(PN_35_2021, ROSCTL_2026),
    effective_to=SCHEME_END,
    steps=(
        ClaimStep(
            "Declare RoSCTL on the shipping bill",
            "your customs broker",
            "Item by item, with the drawback claim.",
        ),
        _LEO,
        _EGM,
        ClaimStep("Create and use the e-scrip", "you", "As for RoDTEP."),
    ),
    records=("Shipping bill with the RoSCTL declaration on each item",),
    verified=False,
    verify="the Ministry of Textiles notification F.No.12015/12/2026-TTP(Pt.1) of 30.09.2026 "
    "extending RoSCTL to 31.12.2026: the PIB release of 30.09.2026 confirms the period; the "
    "notification text was not found (texmin.gov.in and texmin.nic.in refused access, not found "
    "on egazette.gov.in, 2026-12-09)",
)

DRAWBACK = IncentiveProgram(
    "DRAWBACK",
    "Duty drawback",
    rules=DRAWBACK_RULES,
    declaration_fields=(*DECLARATION_FIELDS, "drawback_claimed", "drawback_amount"),
    kind=ProgrammeKind.DRAWBACK,
    opened_by_fact="drawback_claimed",  # #703
    claimed_amount_fact="drawback_amount",
    sources=(DRAWBACK_RULES_COPY,),
    steps=(
        ClaimStep(
            "File the shipping bill under drawback",
            "your customs broker",
            "With the drawback serial numbers; the shipping bill is the claim from the LEO date.",
        ),
        _LEO,
        _EGM,
        ClaimStep("Drawback credited", "customs", "To your bank account registered with customs."),
        ClaimStep(
            "Supplementary claim, if under-paid",
            "you",
            "Within three months (extendable for a fee).",
        ),
    ),
    records=("Shipping bill filed under the drawback scheme", "Export manifest (EGM)"),
    verified=False,
    verify="Drawback Rules 2017 rule 14(1) (the EDI shipping bill is the claim, filed on the LEO "
    "date) and rule 16 (supplementary claims within three months), read on a secondary site; "
    "check the gazette G.S.R. 1177(E) of 21.09.2017 (no official copy found on cbic.gov.in, "
    "taxinformation.cbic.gov.in or egazette.gov.in, 2026-12-09)",
)

IGST_REFUND = IncentiveProgram(
    "IGST_REFUND",
    "IGST refund on exports",
    rules=IGST_REFUND_RULES,
    declaration_fields=(*DECLARATION_FIELDS, "egm_filed", "igst_paid", "igst_amount"),
    kind=ProgrammeKind.REFUND,
    opened_by_fact="igst_paid",  # #703
    claimed_amount_fact="igst_amount",
    sources=(CGST_RULE_96, CGST_S54),
    windows=(
        ClaimWindow(
            anchor=DeadlineAnchor.EXIT_DATE,
            months=24,
            basis="two years from the day the ship or aircraft carrying the goods leaves India "
            "(CGST Act s. 54(1), Explanation 2(a))",
            sources=(CGST_S54,),
        ),
    ),
    steps=(
        ClaimStep(
            "Report the export with IGST paid",
            "you",
            "In GSTR-1 (table 6A) and file GSTR-3B for the month.",
        ),
        ClaimStep("Shipping bill with IGST paid", "your customs broker"),
        _EGM,
        ClaimStep(
            "Refund processed",
            "customs",
            "The shipping bill is the refund application once the EGM and GSTR-3B are filed and "
            "they match GSTR-1 (CGST Rules r. 96(1)).",
        ),
    ),
    records=("Shipping bill", "Export manifest (EGM)", "GSTR-1 and GSTR-3B for the month"),
)

ADVANCE_AUTHORISATION = IncentiveProgram(
    "ADVANCE_AUTHORISATION",
    "Advance Authorisation",
    rules=DECLARATION_ONLY,
    kind=ProgrammeKind.RELIEF,
    sources=(HBP_CH4, FTP_CH4),
    relief=ReliefTerms(
        authorisation_label="Advance Authorisation number",
        debit="Inputs imported duty-free against the authorisation",
        discharge="Exports against the authorisation within the export obligation period: 18 "
        "months from the date of issue (HBP 2023 para 4.40(a))",
        closing="Export obligation discharge (EODC) application within six months after the "
        "export obligation period ends (HBP 2023 para 4.43(b))",
        sources=(HBP_CH4,),
    ),
    steps=(
        ClaimStep("Hold the authorisation", "you", "Issued by DGFT."),
        ClaimStep("Import inputs duty-free", "your customs broker"),
        ClaimStep(
            "Export against the authorisation",
            "your customs broker",
            "Shipping bills name the authorisation.",
        ),
        ClaimStep(
            "Apply for EODC",
            "you",
            "Within six months after the export obligation period ends.",
        ),
    ),
    records=(
        "Shipping bills and bills of entry against the authorisation",
        "EODC application and the redemption letter",
    ),
)

EPCG = IncentiveProgram(
    "EPCG", "Export Promotion Capital Goods", rules=DECLARATION_ONLY, kind=ProgrammeKind.RELIEF
)
EOU_SEZ = IncentiveProgram(
    "EOU_SEZ", "EOU / SEZ schemes", rules=DECLARATION_ONLY, kind=ProgrammeKind.RELIEF
)

# --- #880 refund account: IGST refunds are paid only into the bank account registered on ICEGATE
# for export incentives, once PFMS has validated it. Read 2026-12-11 (official only):
# - Chennai Customs, "IGST Refund Response/Error Codes and Rectification procedure" (SB000): "SBs
#   may appear in the Temporary IGST Scroll but not in the Final Scroll if ... The IEC's account
#   is not validated by PFMS."
# - Bangalore City Customs Public Notice 45/2020 of 04.09.2020: "account details already
#   registered with the department are being verified by PFMS"; IEC holders "can check the PFMS
#   verification status after registering themselves on ICEGATE ... in IEC wise PFMS invalidated
#   A/Cs report"; IEC users add/update the "Bank A/c for Export Promotion Incentive (IGST Refund)"
#   themselves, "exactly matching to the details in their actual bank account".
# TODO(verify): IGST refund account is an INR account and the ICEGATE report is still called
# "IEC wise PFMS invalidated A/Cs" (inferred / read in a 2020 notice; register IN-IGST-REFUND-ACCOUNT)
import dataclasses as _dc  # noqa: E402
from datetime import date as _date  # noqa: E402

from app.packs.base import PayoutAccountRule  # noqa: E402

IGST_REFUND_SCROLL_CODES = (
    "https://www.chennaicustoms.gov.in/wp-content/uploads/2025/08/IGST-Refund-Response.pdf"
)
BLR_PN_45_2020 = "https://bangalorecustoms.gov.in/wp-content/uploads/2024/04/city_pn_45_2020.pdf"
IGST_REFUND_ACCOUNT = PayoutAccountRule(
    label="Bank account registered on ICEGATE for export incentives (IGST refund)",
    authority="ICEGATE / PFMS",
    where_to_check="ICEGATE: IEC-wise PFMS invalidated accounts report",
    blocked_message="PFMS hasn't validated the bank account you registered on ICEGATE for IGST "
    "refunds, so customs can't pay this refund. Correct the account on ICEGATE so it matches "
    "your bank's records exactly, then mark it validated here.",
    currency="INR",
    sources=(IGST_REFUND_SCROLL_CODES, BLR_PN_45_2020),
    accessed_on=_date(2026, 12, 11),
    verified=False,
    verify="That the IGST refund account is an INR account (inferred: an Indian account for a "
    "rupee refund; no page states it) and that ICEGATE still names the report 'IEC wise PFMS "
    "invalidated A/Cs' (Bangalore City Customs PN 45/2020 of 04.09.2020)",
)
IGST_REFUND = _dc.replace(IGST_REFUND, payout_account=IGST_REFUND_ACCOUNT)
# --- end #880

PROGRAMMES = (RODTEP, ROSCTL, DRAWBACK, ADVANCE_AUTHORISATION, EPCG, IGST_REFUND, EOU_SEZ)


# --- #315 scrips: RoDTEP and RoSCTL credit is issued as e-scrips in the Electronic Duty Credit
# Ledger on ICEGATE (ADR 0377). Checked 2026-12-03:
# - Electronic Duty Credit Ledger Regulations 2021 (Notification 75/2021-Customs (N.T.) of
#   23.09.2021, G.S.R. 654(E), read in the Gazette copy below): reg. 6(2) an e-scrip is valid from
#   the date of its creation in the ledger and unused credit lapses; reg. 7(1) credit in an e-scrip
#   may be transferred to another IEC holder; reg. 7(2) only the entire amount of an e-scrip at a
#   time, never in part; reg. 7(3) a transfer doesn't change the validity.
# - Notification 79/2022-Customs (N.T.) of 15.09.2022 put "two years" for "one year" in regs.
#   6(2) and 7(3) (Bengaluru Customs Public Notice 09/2022, read).
# TODO(verify): e-scrip validity and transfer: read Notification 79/2022-Customs (N.T.) itself
import dataclasses  # noqa: E402

from app.packs.base import ScripTerms  # noqa: E402

EDCL_REGULATIONS_2021 = (
    "https://www.thc.nic.in/Central%20Governmental%20Regulations/"
    "Electronic%20%20Duty%20Credit%20Ledger%20Regulations,2021.pdf"
)
E_SCRIP = ScripTerms(
    validity_months=24,
    transferable=True,
    validity_from="creation",
    sources=(PN_09_2022, EDCL_REGULATIONS_2021),
    verified=False,
    verify="Notification 79/2022-Customs (N.T.) of 15.09.2022 (two-year validity, read through "
    "Bengaluru Customs PN 09/2022) and the Electronic Duty Credit Ledger Regulations 2021 regs. "
    "6-7 (read in a Gazette copy on a court's site); confirm on CBIC that e-scrips stay valid two "
    "years from creation and are transferable whole",
)
RODTEP = dataclasses.replace(RODTEP, scrip=E_SCRIP)
ROSCTL = dataclasses.replace(ROSCTL, scrip=E_SCRIP)
if tuple(p.code for p in PROGRAMMES[:2]) != (RODTEP.code, ROSCTL.code):
    raise RuntimeError("PROGRAMMES must start with RoDTEP and RoSCTL")
PROGRAMMES = (RODTEP, ROSCTL, *PROGRAMMES[2:])
