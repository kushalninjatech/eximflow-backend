"""Default pack for any country without a deep pack (ADR 0003)."""

from app.packs._global.pack import PACK

__all__ = ["PACK"]


# --- #241 bank facilities: the generic names of the facility kinds.
from dataclasses import replace

from app.packs.base import GENERIC_FACILITY_LABELS

PACK = replace(PACK, facility_labels=tuple(GENERIC_FACILITY_LABELS.items()))
# --- end #241


# --- #317 origin certificates: `_global` lists no certificate-of-origin forms (ADR 0359), so any
# named form is accepted; a country pack registers its own.
from app.packs.origin import GLOBAL_PACK, no_origin_forms, register_origin_forms  # noqa: E402

register_origin_forms(GLOBAL_PACK, no_origin_forms)
# --- end #317
