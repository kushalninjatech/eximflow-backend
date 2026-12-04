"""South Africa: Schedule 4 rebates and Schedule 5 drawbacks for the refund tracker (ADR 0126,
ADR 0331).

Read on 2026-12-04:

- Schedule 4 to the Customs and Excise Act 91 of 1964 (SARS consolidated text dated 2026-11-06),
  Part 3 rebate item 470.00, Note 3: goods under rebate item 470.03 are used to process or
  manufacture goods for export, and those goods are exported within 12 months from the date of
  entry (470.03/00.00/01.00 and 02.00) or 3 years (470.03/00.00/03.00, yachts); goods under
  470.02 are repaired, cleaned or reconditioned and exported within 6 months from the date of
  entry. The Commissioner may extend the period in exceptional circumstances, on an application
  made before it ends. Note 4: the duty liability ceases on proof of use and export.
- Schedule 5 (SARS consolidated text dated 2026-01-01), Notes 1, 5, 7 and 8: drawbacks under
  section 75; paid to the importer who paid the duty unless the Commissioner authorises another
  person; for items 501.00 to 521.00 the customs procedure code (CPC) and the drawback item are
  shown on the export declaration. Part 1 Notes 6 and 8: the registrant proves the imported goods
  used and the waste; claims follow the order the goods were acquired in.
- SARS guide CE15 "An Overview of Manufacturing Rebate and Drawback Procedures" (20 March 2024,
  no binding legal effect) §4: a drawback application is lodged after the final product is
  exported, with proof of export, within six months of the date of export.
- SARS SC-DT-C-13 Refunds and Drawbacks External Policy (revision 22, effective 30 June 2025):
  §2(r)-(t) the time limits are those of sections 75(14) and 76(4) read with section 76B, there
  is no discretion to extend them and time-expired claims are rejected; §2.3.2 drawback claimants
  register with the Controller before exportation and claim first in, first out; §2.6.4-2.6.5
  claims under item 521.00 are submitted within 12 months from the issue of the ITAC permit.
"""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    ClaimStep,
    ClaimType,
    ClaimWindow,
    DeadlineAnchor,
    IncentiveProgram,
    ProgrammeKind,
)
from app.packs.incentives import declaration_required, flag_required

SCHEDULE_4 = "https://www.sars.gov.za/wp-content/uploads/Legal/SCEA1964/Legal-LPrim-CE-Sch4-Schedule-No-4.pdf"
SCHEDULE_5 = "https://www.sars.gov.za/legal-lprim-ce-sch5-schedule-no-5"
CE15 = (
    "https://www.sars.gov.za/legal-pub-guide-ce15-an-overview-of-manufacturing-rebate-and-"
    "drawback-procedures"
)
SC_DT_C_13 = "https://www.sars.gov.za/sc-dt-c-13-refunds-and-drawbacks-external-policy"

_NOTE_3 = "Schedule 4 Part 3, rebate item 470.00 Note 3"
_BROKER = "Customs broker (ZA)"


def _export_by(months: int, years_or_months: str, items: str, clause: str) -> ClaimWindow:
    return ClaimWindow(
        anchor=DeadlineAnchor.IMPORT_DATE,
        months=months,
        basis=f"exported within {years_or_months} from the date of entry ({_NOTE_3}{clause})",
        sources=(SCHEDULE_4,),
        verified=False,
        verify=f"{_BROKER}: confirm the goods under {items} are exported within "
        f"{years_or_months} from the date of entry ({_NOTE_3}{clause}) and whether an extension "
        "the Commissioner granted applies",
    )


# TODO(verify): the export periods of Schedule 4 Part 3 Note 3 (12 months, 3 years, 6 months
# from the date of entry), read in the SARS consolidated Schedule 4 of 2026-11-06.
REBATE_SCHEDULE_4 = IncentiveProgram(
    "SCHEDULE_4_REBATE",
    "Schedule 4 rebates",
    TradeDirection.IMPORT,
    rules=(declaration_required("import declaration"),),
    kind=ProgrammeKind.RELIEF,
    sources=(SCHEDULE_4, CE15),
    claim_types=(
        ClaimType(
            "ITEM_470_03_01",
            "Rebate item 470.03/00.00/01.00: goods under an ITAC permit for manufacture for export",
            "Schedule 4 Part 3, rebate item 470.03/00.00/01.00",
            windows=(_export_by(12, "12 months", "rebate item 470.03/00.00/01.00", "(a)(i)"),),
        ),
        ClaimType(
            "ITEM_470_03_02",
            "Rebate item 470.03/00.00/02.00: duty-free goods for manufacture for export",
            "Schedule 4 Part 3, rebate item 470.03/00.00/02.00",
            windows=(_export_by(12, "12 months", "rebate item 470.03/00.00/02.00", "(a)(i)"),),
        ),
        ClaimType(
            "ITEM_470_03_03",
            "Rebate item 470.03/00.00/03.00: goods under an ITAC permit for yachts for export",
            "Schedule 4 Part 3, rebate item 470.03/00.00/03.00",
            windows=(_export_by(36, "3 years", "rebate item 470.03/00.00/03.00", "(a)(ii)"),),
        ),
        ClaimType(
            "ITEM_470_02",
            "Rebate item 470.02: goods for repair, cleaning or reconditioning",
            "Schedule 4 Part 3, rebate item 470.02",
            windows=(_export_by(6, "6 months", "rebate item 470.02", "(b)"),),
        ),
        ClaimType(
            "OTHER_ITEM",
            "Another Schedule 4 rebate item",
            "Schedule 4, the rebate item's own conditions",
            notes=("Check the rebate item's own conditions; enter its deadline yourself.",),
        ),
    ),
    steps=(
        ClaimStep(
            "Register as a rebate user of the rebate item",
            "you",
            "With SARS; rebate items 470.03/00.00/01.00 and 03.00 also need an ITAC permit.",
        ),
        ClaimStep(
            "Import under the rebate item",
            "your customs broker",
            "The import declaration names the rebate item; the duty is not paid.",
        ),
        ClaimStep(
            "Process and export in time",
            "your customs broker",
            "Within the rebate item's period from the date of entry (Schedule 4 Part 3 Note 3).",
        ),
    ),
    records=(
        "Import declarations under the rebate item",
        "Proof that the goods were used as the rebate item requires and were exported "
        "(Schedule 4 Part 3, rebate item 470.00 Note 4)",
        "ITAC permit, where the rebate item needs one",
    ),
    notes=(
        "A relief, not a refund: the duty is not paid while the goods are used as the rebate item "
        "says, and becomes payable if they are not.",
        "The Commissioner may extend the export period in exceptional circumstances, if you apply "
        "before it ends (Schedule 4 Part 3, rebate item 470.00 Note 3).",
    ),
    verified=False,
    verify=f"{_BROKER}: confirm the Schedule 4 rebate items listed and their export periods "
    "against the current Schedule 4",
)

DRAWBACK_ITEM = "drawback_item_declared"

# TODO(verify): six months from the date of export to lodge a drawback (SARS guide CE15 §4, which
# has no binding legal effect); the Act's limits are ss.75(14) and 76(4) read with s.76B
# (SC-DT-C-13 §2(r)), which a broker checks: no source read shows they give six months.
DRAWBACK_SCHEDULE_5 = IncentiveProgram(
    "SCHEDULE_5_DRAWBACK",
    "Schedule 5 drawbacks",
    TradeDirection.EXPORT,
    rules=(
        declaration_required("export declaration"),
        flag_required(
            DRAWBACK_ITEM,
            "drawback_item_missing",
            "The export declaration doesn't show the drawback item and its customs procedure "
            "code (CPC), so SARS may refuse the drawback.",
            "Show the Schedule 5 drawback item and the CPC for the export on the export "
            "declaration.",
        ),
    ),
    declaration_fields=(DRAWBACK_ITEM,),
    kind=ProgrammeKind.DRAWBACK,
    sources=(SCHEDULE_5, CE15, SC_DT_C_13),
    windows=(
        ClaimWindow(
            anchor=DeadlineAnchor.EXPORT_DATE,
            months=6,
            basis="drawback applications lodged within six months of the date of export "
            "(SARS guide CE15 §4)",
            sources=(CE15, SC_DT_C_13),
            verified=False,
            verify=f"{_BROKER}: confirm the six months from the date of export to lodge a "
            "drawback (SARS guide CE15 §4) against sections 75(14), 76(4) and 76B of the Customs "
            "and Excise Act",
        ),
    ),
    steps=(
        ClaimStep(
            "Register for the drawback item",
            "you",
            "With the Controller where you do business, before you export (SC-DT-C-13 §2.3.2).",
        ),
        ClaimStep(
            "Declare the drawback item on the export",
            "your customs broker",
            "The export declaration shows the drawback item and its CPC (Schedule 5 Note 8).",
        ),
        ClaimStep(
            "Apply for the drawback",
            "you",
            "Electronically, after the goods are exported, with proof of export (SARS guide CE15).",
        ),
        ClaimStep("Pay the drawback", "customs", "SARS checks the claim and pays the drawback."),
    ),
    records=(
        "Proof of export",
        "Import declarations showing the duty paid on the materials (SC-DT-C-13 §2.3.2)",
        "Quantities of imported goods used in the exported goods, and the waste "
        "(Schedule 5 Part 1 Note 6)",
        "ITAC permit letter, for drawback item 521.00",
    ),
    notes=(
        "Claims follow the order the imported goods were acquired in, first in, first out, "
        "unless the Commissioner allows another method (Schedule 5 Part 1 Note 8).",
        "SARS can't extend the time to apply and rejects late claims (SC-DT-C-13 §2).",
        "Drawback item 521.00 claims are submitted within 12 months of the ITAC permit's issue "
        "(SC-DT-C-13 §2.6.4).",
    ),
    verified=False,
    verify=f"{_BROKER}: confirm the drawback steps, records and claim period against the current "
    "Schedule 5 and SC-DT-C-13",
)

PROGRAMMES = (REBATE_SCHEDULE_4, DRAWBACK_SCHEDULE_5)
