"""Refund pre-check rows as claim blockers (#881): the pure message builder, and the adapter's
kind / period rules and per-request memo. Hermetic: synthetic rows, a fake check service."""

from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.models.payments import IncentiveClaim, Invoice
from app.packs.base import BlockerAction
from app.packs.in_.gstr1 import IN_GSTR1
from app.packs.tax_returns import TaxReturnField
from app.schemas.tax_returns import (
    TaxReturnCheckCounts,
    TaxReturnCheckRead,
    TaxReturnCheckRow,
    TaxReturnFieldDiff,
    TaxReturnMatchStatus,
)
from app.services.tax_returns.blockers import MESSAGE_MAX, MISMATCH, MISSING, precheck_blocker
from app.services.tax_returns.precheck import RefundPrecheck
from app.services.tax_returns.service import TaxReturnService

PERIOD = "2026-11"
NAME = "GSTR-1 (Table 6A exports)"


def diff(field: TaxReturnField) -> TaxReturnFieldDiff:
    hint = IN_GSTR1.hint(field)
    return TaxReturnFieldDiff(
        field=field,
        return_value="theirs",
        our_value="ours",
        refund_error=hint.refund_error,
        fix=hint.fix,
    )


def row(
    status: TaxReturnMatchStatus,
    *,
    diffs: list[TaxReturnFieldDiff] | None = None,
    claim_id: uuid.UUID | None = None,
    number: str | None = "7805555",
) -> TaxReturnCheckRow:
    return TaxReturnCheckRow(
        status=status,
        claim_id=claim_id or uuid.uuid4(),
        declaration_id=uuid.uuid4(),
        shipment_id=uuid.uuid4(),
        invoice_id=uuid.uuid4(),
        declaration_number=number,
        declaration_date=date(2026, 11, 7),
        invoice_number="EXP/26-27/041",
        line=None,
        diffs=diffs or [],
    )


# ---------------------------------------------------------------- AC1: the message builder


def test_mismatch_lists_fixes_in_field_order() -> None:
    # Given out of order: the message follows `TaxReturnField` order.
    got = precheck_blocker(
        IN_GSTR1,
        PERIOD,
        row(
            TaxReturnMatchStatus.MISMATCH,
            diffs=[diff(TaxReturnField.INVOICE_NUMBER), diff(TaxReturnField.PORT_CODE)],
        ),
    )
    assert got is not None
    assert (got.code, got.action) == (MISMATCH, BlockerAction.NONE)
    port = IN_GSTR1.hint(TaxReturnField.PORT_CODE).fix
    invoice = IN_GSTR1.hint(TaxReturnField.INVOICE_NUMBER).fix
    assert got.message == (
        f"{NAME} for {PERIOD} doesn't match this export declaration, so the refund will be held. "
        f"{port} {invoice} (refund error SB005)"
    )
    assert got.message.index(port) < got.message.index(invoice)
    # The ticket's §7 example: one invoice-number difference.
    [only] = [diff(TaxReturnField.INVOICE_NUMBER)]
    single = precheck_blocker(IN_GSTR1, PERIOD, row(TaxReturnMatchStatus.MISMATCH, diffs=[only]))
    assert single is not None
    assert single.message == (
        "GSTR-1 (Table 6A exports) for 2026-11 doesn't match this export declaration, so the "
        "refund will be held. Amend the invoice number in GSTR-1 Table 9A in your next return, "
        "or correct the invoice here if ours is wrong. (refund error SB005)"
    )


def test_missing_blocker() -> None:
    got = precheck_blocker(IN_GSTR1, PERIOD, row(TaxReturnMatchStatus.MISSING_FROM_RETURN))
    assert got is not None
    assert (got.code, got.action) == (MISSING, BlockerAction.NONE)
    assert got.message == (
        "GSTR-1 (Table 6A exports) for 2026-11 has no line for declaration 7805555, so the "
        "refund will be held. Report the export in that return, or amend it in a later one."
    )
    unnumbered = precheck_blocker(
        IN_GSTR1, PERIOD, row(TaxReturnMatchStatus.MISSING_FROM_RETURN, number=None)
    )
    assert unnumbered is not None
    assert "declaration -," in unnumbered.message


OTHER = (
    TaxReturnMatchStatus.MATCHED,
    TaxReturnMatchStatus.NOT_IN_RECORDS,
    TaxReturnMatchStatus.NO_RETURN_UPLOADED,
)


@pytest.mark.parametrize("status", OTHER, ids=[s.value for s in OTHER])
def test_no_blocker_for_other_statuses(status: TaxReturnMatchStatus) -> None:
    assert precheck_blocker(IN_GSTR1, PERIOD, row(status)) is None


def test_message_is_capped() -> None:
    every = [diff(f) for f in TaxReturnField]
    got = precheck_blocker(IN_GSTR1, PERIOD, row(TaxReturnMatchStatus.MISMATCH, diffs=every))
    assert got is not None
    assert len(got.message) <= MESSAGE_MAX
    assert got.message.startswith(f"{NAME} for {PERIOD} doesn't match")
    missing = precheck_blocker(
        IN_GSTR1, PERIOD, row(TaxReturnMatchStatus.MISSING_FROM_RETURN, number="9" * 600)
    )
    assert missing is not None
    assert len(missing.message) <= MESSAGE_MAX


# ---------------------------------------------------------------- the adapter


class FakeChecks:
    """`TaxReturnService.check` returning prepared rows; counts its calls."""

    def __init__(self, *results: list[TaxReturnCheckRow]) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, str, uuid.UUID | None]] = []

    async def check(
        self, kind_code: str, period: str, entity_id: uuid.UUID | None, tax_id: str | None = None
    ) -> TaxReturnCheckRead:
        self.calls.append((kind_code, period, entity_id))
        rows = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        assert entity_id is not None
        return TaxReturnCheckRead(
            kind_code=kind_code,
            period=period,
            entity_id=entity_id,
            tax_id=None,
            upload=None,
            counts=TaxReturnCheckCounts(
                matched=0, mismatch=0, missing_from_return=0, not_in_records=0
            ),
            rows=rows,
        )


def claim(**kw: Any) -> IncentiveClaim:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "entity_id": uuid.uuid4(),
        "pack_code": "IN",
        "programme_code": "IGST_REFUND",
        "customs_declaration_id": uuid.uuid4(),
        "invoice_id": None,
        "declaration_date": date(2026, 11, 7),
        **kw,
    }
    return cast(IncentiveClaim, SimpleNamespace(**values))


def invoice(issue_date: date | None, invoice_id: uuid.UUID | None = None) -> Invoice:
    return cast(Invoice, SimpleNamespace(id=invoice_id or uuid.uuid4(), issue_date=issue_date))


def adapter(fake: FakeChecks) -> RefundPrecheck:
    return RefundPrecheck(cast(TaxReturnService, fake))


async def test_adapter_period_kind_and_memo() -> None:
    a = claim()
    b = claim(entity_id=a.entity_id)
    fake = FakeChecks(
        [
            row(TaxReturnMatchStatus.MISSING_FROM_RETURN, claim_id=a.id),
            row(TaxReturnMatchStatus.MATCHED, claim_id=b.id),
        ]
    )
    precheck = adapter(fake)
    [blocker] = await precheck.blockers_for(a, None)
    assert blocker.code == MISSING
    assert await precheck.blockers_for(b, None) == ()
    # One check for both claims of the entity, kind and period (the declaration's month).
    assert fake.calls == [("IN_GSTR1", "2026-11", a.entity_id)]
    # The claim's own invoice date wins; an invoice that isn't the claim's doesn't.
    inv_id = uuid.uuid4()
    c = claim(invoice_id=inv_id, declaration_date=date(2026, 12, 2))
    await precheck.blockers_for(c, invoice(date(2026, 11, 28), inv_id))
    assert fake.calls[-1] == ("IN_GSTR1", "2026-11", c.entity_id)
    await precheck.blockers_for(c, invoice(date(2026, 10, 1)))
    assert fake.calls[-1] == ("IN_GSTR1", "2026-12", c.entity_id)


async def test_adapter_recomputes_once_for_a_new_claim() -> None:
    a = claim()
    late = claim(entity_id=a.entity_id)
    fake = FakeChecks(
        [row(TaxReturnMatchStatus.MATCHED, claim_id=a.id)],
        [
            row(TaxReturnMatchStatus.MATCHED, claim_id=a.id),
            row(
                TaxReturnMatchStatus.MISMATCH,
                claim_id=late.id,
                diffs=[diff(TaxReturnField.PORT_CODE)],
            ),
        ],
    )
    precheck = adapter(fake)
    assert await precheck.blockers_for(a, None) == ()
    [blocker] = await precheck.blockers_for(late, None)
    assert blocker.code == MISMATCH
    assert len(fake.calls) == 2
    # The replaced memo serves both now.
    assert await precheck.blockers_for(a, None) == ()
    assert len(fake.calls) == 2


async def test_adapter_skips_without_data() -> None:
    fake = FakeChecks([])
    precheck = adapter(fake)
    assert await precheck.blockers_for(claim(customs_declaration_id=None), None) == ()
    assert await precheck.blockers_for(claim(programme_code="RODTEP"), None) == ()
    assert await precheck.blockers_for(claim(pack_code="_global"), None) == ()
    assert await precheck.blockers_for(claim(declaration_date=None), None) == ()
    assert fake.calls == []
    # A claim with no row (another period's upload, a cancelled declaration): nothing.
    assert await precheck.blockers_for(claim(), None) == ()
    assert len(fake.calls) == 1
