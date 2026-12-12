"""The refund pre-check (#864): each open refund claim's declaration paired with its tax return
line and compared field by field. Pure: plain values in, rows out; no database.

Pairing: by declaration (shipping bill) number first, for every claim, then by invoice number for
the claims still unpaired; among equal candidates the lowest line number wins, and a line pairs at
most once. Comparing: numbers ignore punctuation and case, port codes case and spaces, dates are
exact, the tax differs only beyond the kind's tolerance, and a line reporting the export without
payment of tax differs from a declaration with tax paid. A field whose value in our records is
unknown is never a difference. Unpaired claims are missing from the return; unpaired lines with
tax paid are not in our records; unpaired lines without tax paid expect no refund and are left out.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from app.packs.tax_returns import TaxReturnField, TaxReturnKind
from app.schemas.tax_returns import (
    TaxReturnCheckCounts,
    TaxReturnCheckRow,
    TaxReturnFieldDiff,
    TaxReturnLineRead,
    TaxReturnMatchStatus,
)
from app.services.payments.certificates import normalise_ref


@dataclass(frozen=True, slots=True, kw_only=True)
class ClaimCandidate:
    """An open refund claim with what our records say about its declaration and invoice."""

    claim_id: uuid.UUID
    declaration_id: uuid.UUID | None
    shipment_id: uuid.UUID | None
    invoice_id: uuid.UUID | None
    declaration_number: str | None
    declaration_date: date | None
    port_code: str | None
    tax_paid: bool | None
    tax_amount: Decimal | None
    invoice_number: str | None
    invoice_date: date | None
    # The exporter's tax id declared on the declaration (#919), upper-cased; None when not.
    gstin: str | None = None


_ORDER: Final = {
    TaxReturnMatchStatus.MISMATCH: 0,
    TaxReturnMatchStatus.MISSING_FROM_RETURN: 1,
    TaxReturnMatchStatus.NO_RETURN_UPLOADED: 2,
    TaxReturnMatchStatus.NOT_IN_RECORDS: 3,
    TaxReturnMatchStatus.MATCHED: 4,
}


def _port(value: str | None) -> str | None:
    return "".join(value.split()).upper() or None if value is not None else None


def _amount(value: Decimal | None) -> str | None:
    return f"{value:.2f}" if value is not None else None


def _date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _pair(
    candidates: Sequence[ClaimCandidate],
    lines: Sequence[TaxReturnLineRead],
) -> dict[uuid.UUID, TaxReturnLineRead]:
    used: set[uuid.UUID] = set()
    paired: dict[uuid.UUID, TaxReturnLineRead] = {}
    ordered = sorted(lines, key=lambda ln: ln.line_no)

    def first(
        key: str | None, of: Callable[[TaxReturnLineRead], str | None]
    ) -> TaxReturnLineRead | None:
        if key is None:
            return None
        return next(
            (ln for ln in ordered if ln.id not in used and normalise_ref(of(ln)) == key), None
        )

    passes: tuple[
        tuple[Callable[[ClaimCandidate], str | None], Callable[[TaxReturnLineRead], str | None]],
        ...,
    ] = (
        (lambda c: c.declaration_number, lambda ln: ln.declaration_number),
        (lambda c: c.invoice_number, lambda ln: ln.invoice_number),
    )
    for ours, theirs in passes:
        for candidate in candidates:
            if candidate.claim_id in paired:
                continue
            line = first(normalise_ref(ours(candidate)), theirs)
            if line is not None:
                paired[candidate.claim_id] = line
                used.add(line.id)
    return paired


def _diffs(
    kind: TaxReturnKind, ours: ClaimCandidate, line: TaxReturnLineRead
) -> list[TaxReturnFieldDiff]:
    out: list[TaxReturnFieldDiff] = []

    def differ(field: TaxReturnField, theirs: str | None, mine: str | None) -> None:
        hint = kind.hint(field)
        out.append(
            TaxReturnFieldDiff(
                field=field,
                return_value=theirs,
                our_value=mine,
                refund_error=hint.refund_error,
                fix=hint.fix,
            )
        )

    if ours.declaration_number is not None and normalise_ref(
        ours.declaration_number
    ) != normalise_ref(line.declaration_number):
        differ(TaxReturnField.DECLARATION_NUMBER, line.declaration_number, ours.declaration_number)
    if ours.declaration_date is not None and ours.declaration_date != line.declaration_date:
        differ(
            TaxReturnField.DECLARATION_DATE,
            _date(line.declaration_date),
            _date(ours.declaration_date),
        )
    if ours.port_code is not None and _port(ours.port_code) != _port(line.port_code):
        differ(TaxReturnField.PORT_CODE, line.port_code, ours.port_code)
    if ours.invoice_number is not None and normalise_ref(ours.invoice_number) != normalise_ref(
        line.invoice_number
    ):
        differ(TaxReturnField.INVOICE_NUMBER, line.invoice_number, ours.invoice_number)
    if ours.invoice_date is not None and ours.invoice_date != line.invoice_date:
        differ(TaxReturnField.INVOICE_DATE, _date(line.invoice_date), _date(ours.invoice_date))
    if ours.tax_amount is not None and (
        line.tax_amount is None or abs(ours.tax_amount - line.tax_amount) > kind.tax_tolerance
    ):
        differ(TaxReturnField.TAX_AMOUNT, _amount(line.tax_amount), _amount(ours.tax_amount))
    if ours.tax_paid is True and not line.tax_paid:
        differ(TaxReturnField.TAX_PAID, "false", "true")
    return out


def match(
    kind: TaxReturnKind,
    candidates: Sequence[ClaimCandidate],
    lines: Sequence[TaxReturnLineRead],
) -> tuple[list[TaxReturnCheckRow], TaxReturnCheckCounts]:
    """One row per candidate and per unpaired line with tax paid, in the screen's order, and the
    count per status."""
    paired = _pair(candidates, lines)
    rows: list[TaxReturnCheckRow] = []
    for c in candidates:
        line = paired.get(c.claim_id)
        diffs = _diffs(kind, c, line) if line is not None else []
        if line is None:
            status = TaxReturnMatchStatus.MISSING_FROM_RETURN
        elif diffs:
            status = TaxReturnMatchStatus.MISMATCH
        else:
            status = TaxReturnMatchStatus.MATCHED
        rows.append(
            TaxReturnCheckRow(
                status=status,
                claim_id=c.claim_id,
                declaration_id=c.declaration_id,
                shipment_id=c.shipment_id,
                invoice_id=c.invoice_id,
                declaration_number=c.declaration_number
                or (line.declaration_number if line else None),
                declaration_date=c.declaration_date or (line.declaration_date if line else None),
                invoice_number=c.invoice_number or (line.invoice_number if line else None),
                line=line,
                diffs=diffs,
            )
        )
    used = {ln.id for ln in paired.values()}
    for line in sorted(lines, key=lambda ln: ln.line_no):
        if line.id in used or not line.tax_paid:
            continue
        rows.append(
            TaxReturnCheckRow(
                status=TaxReturnMatchStatus.NOT_IN_RECORDS,
                claim_id=None,
                declaration_id=None,
                shipment_id=None,
                invoice_id=None,
                declaration_number=line.declaration_number,
                declaration_date=line.declaration_date,
                invoice_number=line.invoice_number,
                line=line,
                diffs=[],
            )
        )
    return finish(rows)


def no_return(c: ClaimCandidate) -> TaxReturnCheckRow:
    """The row of a claim whose GSTIN has no upload for the period (#919)."""
    return TaxReturnCheckRow(
        status=TaxReturnMatchStatus.NO_RETURN_UPLOADED,
        claim_id=c.claim_id,
        declaration_id=c.declaration_id,
        shipment_id=c.shipment_id,
        invoice_id=c.invoice_id,
        declaration_number=c.declaration_number,
        declaration_date=c.declaration_date,
        invoice_number=c.invoice_number,
        line=None,
        diffs=[],
    )


def finish(rows: list[TaxReturnCheckRow]) -> tuple[list[TaxReturnCheckRow], TaxReturnCheckCounts]:
    """Sort rows into the screen's order and count them per status."""
    rows.sort(
        key=lambda r: (
            _ORDER[r.status],
            r.declaration_number is None,
            normalise_ref(r.declaration_number) or "",
            r.line.line_no if r.line is not None else 0,
        )
    )
    counts = TaxReturnCheckCounts(
        **{
            s.value: sum(1 for r in rows if r.status is s)
            for s in TaxReturnMatchStatus
            if s is not TaxReturnMatchStatus.NO_RETURN_UPLOADED
        }
    )
    return rows, counts


__all__ = ["ClaimCandidate", "finish", "match", "no_return"]
