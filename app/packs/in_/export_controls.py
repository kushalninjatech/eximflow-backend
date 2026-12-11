"""India: SCOMET (Special Chemicals, Organisms, Materials, Equipment and Technologies) as the IN
pack's export-control regime (#348, ADR 0284). Declared as data only: `pack.py` does NOT list it
in `export_control_regimes`, because declaring a regime switches #116's checks on for every
Indian seller (ADR 0454 §2: order confirmation held until each line is decided, customs filing
checked). Wiring it is a follow-up ticket.

Read on 2026-12-11 on dgft.gov.in:
- Appendix 3 to Schedule 2 of ITC(HS), "Appendix 3 - SCOMET List", the version "Updated SCOMET
  List 2025 (as on 23.09.2025)". Categories 0 (nuclear), 1 (toxic chemical agents and other
  chemicals), 2 (micro-organisms, toxins), 3 (materials, materials processing equipment), 4
  (nuclear-related other equipment), 5 (aerospace systems), 6 (Munitions List), 7 (certain
  emerging technologies) and 8 (special materials and related equipment ... dual-use). Item codes
  are a category digit, a sub-category letter and three digits ("0A101", "1C001", "8A101"), with
  paragraphs after a dot ("6A001.a", "8C102.a").
- The DGFT notifications list: Notification 31/2025-26 of 23.09.2025, "Updation in SCOMET List
  2025 as on 23.09.2025", is the latest SCOMET list update; no later amendment found as of 30.11.2026.
- Licensing: Category 0 "The licensing authority for items in this category is the Department of
  Atomic Energy"; Category 6 Note 3, "an authorization from Department of Defence Production,
  Ministry of Defence would be required for export of items in the Munitions list" (DGFT for
  6A007 and 6A008 for non-military end use); DGFT for the rest.
- General authorisations named in the list itself: GAEC (chemicals and related equipment, 1C and
  others), GAET (telecommunication items, 8A5 Part 1), GAEIS (information security items, 8A5
  Part 2) and GAED (drones). The Handbook of Procedures chapter 10 was not read; other general
  authorisations (GAICT, ...) are left out until it is.
- No legend that controlled shipments must print was found in the list.
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.facts import ExportControlRegime, to_verify

READ_ON: Final = "read 2026-12-11"
SCOMET_LIST: Final = (
    "https://content.dgft.gov.in/Website/dgftprod/82cccea3-646e-435c-876f-88476c4ed5ca/"
    "Updated%20SCOMET%20List%202025%20(as%20on%2023.09.2025).docx.pdf "
    f"(Appendix 3 to Schedule 2 of ITC(HS), SCOMET List as on 23.09.2025; {READ_ON})"
)
DGFT_NOTIFICATIONS: Final = (
    "https://www.dgft.gov.in/CP/?opt=notification "
    f"(Notification 31/2025-26 of 23.09.2025, the latest SCOMET list update; {READ_ON})"
)

# A SCOMET item code: the category digit (0-8), a sub-category letter (A-H), three digits, then
# optional paragraphs (".a", ".b.1"). SCOMET has no "not listed" code (no EAR99 equivalent).
SCOMET_ITEM_PATTERN: Final = re.compile(r"[0-8][A-H]\d{3}(\.[a-z0-9]+)*$")

# TODO(verify): SCOMET as the India export-control regime: DGFT, Appendix 3 to Schedule 2 of
# ITC(HS) as on 23.09.2025, the item-code shape, no not-listed code, no legend, and the general
# authorisations GAEC, GAET, GAEIS and GAED.
SCOMET: Final = ExportControlRegime(
    code="SCOMET",
    name="Special Chemicals, Organisms, Materials, Equipment and Technologies",
    authority="DGFT",
    list_name="SCOMET List (Appendix 3 to Schedule 2 of ITC(HS))",
    list_version="SCOMET List as on 23.09.2025 (DGFT Notification 31/2025-26 of 23.09.2025)",
    code_pattern=SCOMET_ITEM_PATTERN,
    not_listed_code=None,
    general_licences=("GAEC", "GAET", "GAEIS", "GAED"),
    legend_treatment=None,
    notes=(
        "Category 0 (nuclear) is licensed by the Department of Atomic Energy under the Atomic "
        "Energy Act 1962.",
        "Category 6 (Munitions List) needs an authorisation from the Department of Defence "
        "Production, Ministry of Defence; 6A007 and 6A008 for non-military end use need a DGFT "
        "export authorisation.",
        "Category 1A chemicals (CWC Schedule 1) are prohibited for export; 1B chemicals go only "
        "to States party to the Chemical Weapons Convention, against an export authorisation.",
    ),
    provenance=to_verify(
        SCOMET_LIST,
        DGFT_NOTIFICATIONS,
        what=(
            "Export compliance (IN): SCOMET as the regime (DGFT, Appendix 3 as on 23.09.2025), "
            "the item-code shape, no not-listed code, no legend, the general authorisations "
            "named in the list (GAEC, GAET, GAEIS, GAED; Handbook of Procedures ch.10 not read) "
            "and the licensing notes for categories 0 and 6"
        ),
    ),
)

REGIMES: Final = (SCOMET,)
