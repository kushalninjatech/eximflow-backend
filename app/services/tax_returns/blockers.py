"""The claim blockers a refund pre-check row raises (#881). Pure: a check row in, a blocker out.

A `mismatch` row lists the pack's fix for each differing field, in `TaxReturnField` order, with
the refund error it is likely to cause when the pack knows one; a `missing_from_return` row names
the declaration. Every other status (matched, not in records, no return uploaded) raises nothing:
a claim is never blocked on missing data.
"""

from __future__ import annotations

from typing import Final

from app.core.copy.tax_return_blockers import TAX_RETURN_BLOCKERS
from app.packs.base import Blocker
from app.packs.tax_returns import TaxReturnField, TaxReturnKind
from app.schemas.tax_returns import TaxReturnCheckRow, TaxReturnMatchStatus

MISMATCH: Final = "tax_return_mismatch"
MISSING: Final = "tax_return_missing"
MESSAGE_MAX: Final = 500
_ORDER: Final = {field: i for i, field in enumerate(TaxReturnField)}


def _capped(message: str) -> str:
    return message if len(message) <= MESSAGE_MAX else message[: MESSAGE_MAX - 1].rstrip() + "…"


def precheck_blocker(kind: TaxReturnKind, period: str, row: TaxReturnCheckRow) -> Blocker | None:
    """The blocker of one claim's check row, or None when the row holds no refund back."""
    if row.status is TaxReturnMatchStatus.MISMATCH:
        diffs = sorted(row.diffs, key=lambda d: _ORDER[d.field])
        fixes = " ".join(
            d.fix + (f" (refund error {d.refund_error})" if d.refund_error else "") for d in diffs
        )
        message = TAX_RETURN_BLOCKERS["mismatch"].format(name=kind.name, period=period, fixes=fixes)
        return Blocker(MISMATCH, _capped(message.strip()))
    if row.status is TaxReturnMatchStatus.MISSING_FROM_RETURN:
        message = TAX_RETURN_BLOCKERS["missing"].format(
            name=kind.name, period=period, number=row.declaration_number or "-"
        )
        return Blocker(MISSING, _capped(message))
    return None


__all__ = ["MESSAGE_MAX", "MISMATCH", "MISSING", "precheck_blocker"]
