"""India pack. The directory is `in_` because `in` is a Python keyword."""

from app.packs.in_.pack import PACK

__all__ = ["PACK"]


# --- #241 bank facilities: India's names for the facility kinds (ADR 0391).
from dataclasses import replace

PACK = replace(
    PACK,
    facility_labels=(
        ("pre_shipment", "Packing credit"),
        ("pre_shipment_fc", "PCFC"),
        ("bill_discounting", "Bill discounting"),
        ("bill_negotiation", "Bill negotiation"),
        ("overdraft", "Overdraft"),
        ("import_loan", "Import loan"),
        ("trade_loan", "Trade loan"),
    ),
)
# --- end #241
