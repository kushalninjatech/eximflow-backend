"""European Union customs union pack, with member-state overrides (ADR 0003)."""

from app.packs.eu.pack import PACK, for_member_state

__all__ = ["PACK", "for_member_state"]


# --- #685 REX statements: statements on origin for the EU's FTA partners (ADR 0713).
from app.packs.eu.origin_forms import eu_origin_forms
from app.packs.origin import register_origin_forms

register_origin_forms("EU", eu_origin_forms)
# --- end #685
