"""India pack. The directory is `in_` because `in` is a Python keyword."""

from app.packs.in_.pack import PACK

__all__ = ["PACK"]


# --- #241 bank facilities: India's names for the facility kinds.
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


# --- #645 certificates of origin: India's non-preferential and preferential forms (ADR 0713).
from app.packs.in_.origin_forms import india_origin_forms  # noqa: E402
from app.packs.origin import register_origin_forms  # noqa: E402

register_origin_forms("IN", india_origin_forms)
# --- end #645


# --- #679 pack documents: India's export value declaration (ADR 0710).
from app.packs.compose_forms import register_pack_documents  # noqa: E402
from app.packs.in_.compose_forms import PACK_DOCUMENTS  # noqa: E402

register_pack_documents("IN", PACK_DOCUMENTS)
# --- end #679


# --- #680 CB_AUTH and AD_LETTER: the letter of authority to the customs broker and the AD bank
# letters (ADR 0710).
from app.packs.in_.compose_forms import LETTERS  # noqa: E402

register_pack_documents("IN", LETTERS)
# --- end #680
