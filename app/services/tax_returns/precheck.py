"""The refund pre-check as claim blockers (#881): the adapter `IncentiveService` is given to ask
whether a claim's uploaded tax return holds its refund back.

The check is reused, not reimplemented: `TaxReturnService.check` for the claim's entity, the kind
of the claim's pack that checks its programme, and the month of its invoice date (else of its
declaration date, as `TaxReturnRepository.open_refund_claims` picks claims), then the row of the
claim. One check per (entity, kind, period) per request: the last one is kept, and recomputed once
when it lacks the claim (a claim opened earlier in the same request).
"""

from __future__ import annotations

import uuid
from datetime import date

from app.core.exceptions import UnprocessableError
from app.models.payments import IncentiveClaim, Invoice
from app.packs.base import Blocker
from app.packs.registry import get_pack
from app.packs.tax_returns import TaxReturnKind
from app.schemas.tax_returns import TaxReturnCheckRead, TaxReturnCheckRow
from app.services.tax_returns.blockers import precheck_blocker
from app.services.tax_returns.service import TaxReturnService

type _Key = tuple[uuid.UUID, str, str]


def claim_kind(claim: IncentiveClaim) -> TaxReturnKind | None:
    """The tax return the claim's pack checks the claim's programme against, if any."""
    return next(
        (
            k
            for k in get_pack(claim.pack_code).tax_return_kinds
            if k.refund_programme == claim.programme_code
        ),
        None,
    )


def claim_period(claim: IncentiveClaim, invoice: Invoice | None) -> str | None:
    """`YYYY-MM` of the claim's own invoice date, else of its declaration date."""
    on: date | None = None
    if invoice is not None and invoice.id == claim.invoice_id:
        on = invoice.issue_date
    if on is None:
        on = claim.declaration_date
    return f"{on.year:04d}-{on.month:02d}" if on is not None else None


class RefundPrecheck:
    def __init__(self, checks: TaxReturnService) -> None:
        self._checks = checks
        self._memo: tuple[_Key, TaxReturnCheckRead] | None = None

    async def _check(self, key: _Key) -> TaxReturnCheckRead | None:
        entity_id, kind_code, period = key
        try:
            result = await self._checks.check(kind_code, period, entity_id)
        except UnprocessableError as err:
            # The entity's own pack doesn't read this return: nothing to check against.
            if (err.details or {}).get("code") == "tax_return_kind_unknown":
                return None
            raise
        self._memo = (key, result)
        return result

    async def _row(self, key: _Key, claim_id: uuid.UUID) -> TaxReturnCheckRow | None:
        def find(result: TaxReturnCheckRead) -> TaxReturnCheckRow | None:
            return next((r for r in result.rows if r.claim_id == claim_id), None)

        if self._memo is not None and self._memo[0] == key:
            row = find(self._memo[1])
            if row is not None:
                return row
        result = await self._check(key)
        return find(result) if result is not None else None

    async def blockers_for(
        self, claim: IncentiveClaim, invoice: Invoice | None
    ) -> tuple[Blocker, ...]:
        """`tax_return_mismatch` / `tax_return_missing` when an uploaded return disagrees with,
        or lacks, the claim's declaration; nothing otherwise (never on missing data)."""
        if claim.customs_declaration_id is None:
            return ()
        kind = claim_kind(claim)
        period = claim_period(claim, invoice)
        if kind is None or period is None:
            return ()
        row = await self._row((claim.entity_id, kind.code, period), claim.id)
        if row is None:
            return ()
        blocker = precheck_blocker(kind, period, row)
        return (blocker,) if blocker is not None else ()


__all__ = ["RefundPrecheck", "claim_kind", "claim_period"]
