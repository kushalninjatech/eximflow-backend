"""Default pack for any country without a deep pack (ADR 0003)."""

from app.packs._global.pack import PACK

__all__ = ["PACK"]


# --- #241 bank facilities: the generic names of the facility kinds (ADR 0391).
from dataclasses import replace

from app.packs.base import GENERIC_FACILITY_LABELS

PACK = replace(PACK, facility_labels=tuple(GENERIC_FACILITY_LABELS.items()))
# --- end #241
