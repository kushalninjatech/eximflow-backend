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


# --- #301 job work: `_global` sets no return period and needs no job-work document (ADR 0414);
# a country pack states its own (India: 1 year for inputs, 3 for capital goods, in a pack ticket).
PACK = replace(PACK, job_work_return_days=(), job_work_document_types=())
# --- end #301
