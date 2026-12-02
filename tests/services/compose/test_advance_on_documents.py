"""An advance received for the order (ADR 0121) on the documents drawn up for the shipment: the
commercial invoice shows it taken off the total and the balance due; the bill of exchange and the
bank covering letter draw only that balance (ISBP 745: an invoice may show a deduction for an
advance payment). Found by the core v1 acceptance test (step 7b)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.compose_constants import ComposeDocType
from app.services.compose.agreement import check_agreement, extract_fields, first_values
from app.services.compose.context import (
    ComposeContext,
    advance_deducted,
    amount_drawn,
    build_view,
    goods_total,
    shared_fields,
)
from app.services.compose.matrix import document_values
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context

# The sample shipment invoices USD 22,450.00 (two lines).
TOTAL = Decimal("22450.00")


def with_advance(doc_type: ComposeDocType, advance: str | None) -> ComposeContext:
    ctx = sample_context(doc_type)
    received = Decimal(advance) if advance is not None else None
    return ctx.model_copy(
        update={"master": ctx.master.model_copy(update={"advance_received": received})}
    )


def printed(ctx: ComposeContext) -> tuple[str, dict[str, list[str]]]:
    html = render(builtin(ctx.doc_type).source, build_view(ctx))
    return html, extract_fields(html)


@pytest.mark.parametrize(
    ("advance", "deducted", "drawn"),
    [
        (None, None, "22450.00"),
        ("0", None, "22450.00"),
        ("6000.00", "6000.00", "16450.00"),
        # Never more than the invoice: a bigger advance leaves nothing to draw on this one.
        ("30000.00", "22450.00", "0.00"),
    ],
)
def test_the_advance_deducted_and_the_amount_drawn(
    advance: str | None, deducted: str | None, drawn: str
) -> None:
    master = with_advance(ComposeDocType.CI, advance).master
    assert goods_total(master) == TOTAL
    assert advance_deducted(master) == (Decimal(deducted) if deducted else None)
    assert amount_drawn(master) == Decimal(drawn)


def test_the_invoice_shows_the_total_less_the_advance_and_the_balance_due() -> None:
    ctx = with_advance(ComposeDocType.CI, "6000.00")
    html, fields = printed(ctx)
    assert fields["invoice.amount"] == ["22,450.00"]
    assert fields["totals.advance_received"] == ["6,000.00"]
    assert fields["totals.amount_due"] == ["16,450.00"]
    assert "Less advance received USD" in html
    assert "Balance due USD" in html
    # The invoice total still agrees with master data byte for byte.
    assert check_agreement(shared_fields(ctx, build_view(ctx)), html) == []


def test_without_an_advance_the_invoice_prints_no_deduction() -> None:
    _, fields = printed(with_advance(ComposeDocType.CI, None))
    assert fields["invoice.amount"] == ["22,450.00"]
    assert "totals.advance_received" not in fields
    assert "totals.amount_due" not in fields


@pytest.mark.parametrize("doc_type", [ComposeDocType.DRAFT, ComposeDocType.LC_COVER])
def test_the_bill_and_the_covering_letter_draw_only_the_balance(doc_type: ComposeDocType) -> None:
    html, fields = printed(with_advance(doc_type, "6000.00"))
    assert fields["bill.amount"] == ["16,450.00"]
    assert "invoice.amount" not in fields
    assert "SIXTEEN THOUSAND FOUR HUNDRED FIFTY AND 00/100" in html
    assert "TWENTY-TWO THOUSAND" not in html


@pytest.mark.parametrize("doc_type", [ComposeDocType.DRAFT, ComposeDocType.LC_COVER])
def test_without_an_advance_the_bill_draws_the_invoice_value(doc_type: ComposeDocType) -> None:
    html, fields = printed(with_advance(doc_type, None))
    assert fields["invoice.amount"] == ["22,450.00"]
    assert "bill.amount" not in fields
    assert "TWENTY-TWO THOUSAND FOUR HUNDRED FIFTY AND 00/100" in html


def test_the_check_reads_the_balance_due_from_the_printed_invoice() -> None:
    _, fields = printed(with_advance(ComposeDocType.CI, "6000.00"))
    values = document_values(first_values(fields), "USD")
    assert values["invoice.amount"] == Decimal("22450.00")
    assert values["invoice.amount_due"] == Decimal("16450.00")
    _, plain = printed(with_advance(ComposeDocType.CI, None))
    assert "invoice.amount_due" not in document_values(first_values(plain), "USD")
