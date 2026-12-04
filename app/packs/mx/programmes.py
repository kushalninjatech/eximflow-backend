"""Mexico: PROSEC, the sectoral promotion programmes (ticket #151). IMMEX and the IVA/IEPS
certification live in `immex.py`.

Read 2026-12-04: the Decreto por el que se establecen diversos Programas de Promoción Sectorial
(DOF 02-08-2002) in the Secretaría de Economía's compilation on economia.gob.mx, which carries the
amendments of 31-12-2002 and 10-07-2003 only; and the decree of DOF 23-04-2026 that amends its
art. 5 (sector tariff lines), on the Internet Archive's copy of the DOF page (dof.gob.mx did not
resolve). Arts. 3 (the sectors), 4 (the preferential rate), 7 (yearly validity), 8 (annual
report) and 10 (other uses) were read in the compilation; later amendments to them were not read.
"""

from __future__ import annotations

from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import IncentiveProgram, ProgrammeKind

DECRETO_PROSEC: Final = "https://www.economia.gob.mx/files/transparencia/D33.pdf"
DECRETO_2026: Final = "https://dof.gob.mx/nota_detalle_popup.php?codigo=5785818"
DECRETO_2026_COPY: Final = (
    "https://web.archive.org/web/20261001143324/https://dof.gob.mx/nota_detalle_popup.php?"
    "codigo=5785818"
)

PROSEC: Final = IncentiveProgram(
    "PROSEC",
    "PROSEC sectoral promotion programmes",
    TradeDirection.IMPORT,
    kind=ProgrammeKind.RELIEF,
    sources=(DECRETO_PROSEC, DECRETO_2026, DECRETO_2026_COPY),
    notes=(
        "Producers authorised by the Secretaría de Economía under a sector's programme import the "
        "goods listed for that sector at the programme's preferential general import duty rate, "
        "when they use them to make the sector's goods (Decreto PROSEC arts. 4 and 5).",
        "Authorisation lasts a year and renews automatically once the annual report is filed "
        "(art. 7).",
        "Annual report of the previous year's operations to the Secretaría de Economía by the "
        "last working day of April; without it the programme is suspended, and if it is still "
        "missing on the last working day of June the programme ends (art. 8).",
        "Goods imported under the programme are used only to make the sector's goods, unless the "
        "general import duty is paid with inflation adjustment and surcharges (art. 10).",
    ),
    verified=False,
    verify=(
        "Customs broker (agente aduanal), Mexico: confirm the Decreto PROSEC's preferential import "
        "rate for authorised producers (arts. 4-5, as amended up to DOF 23-04-2026), the yearly "
        "validity renewed on the annual report (art. 7), the report due by the last working day "
        "of April with suspension and cancellation by the last working day of June (art. 8), and "
        "the duty owed on other uses (art. 10), against the current consolidated decree."
    ),
)
