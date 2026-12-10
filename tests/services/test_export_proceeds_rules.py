"""#865: the money and deadline rules of the export proceeds countdown (pure, no database)."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.core.alert_constants import PROCEEDS_NEAR_DAYS
from app.core.constants import TradeDirection
from app.core.export_proceeds_constants import (
    DueDateBasis,
    NextAction,
    ProceedsBand,
    ProceedsStepStatus,
)
from app.packs.base import CautionRule, RealisationRequestKind, RealisationScheme
from app.packs.registry import get_pack
from app.repositories.export_proceeds import InvoiceFact, RecordFact, RequestFact
from app.services import export_proceeds_rules as rules

TODAY = date(2026, 12, 11)
ENTITY = uuid.uuid4()


def _scheme() -> RealisationScheme:
    scheme = get_pack("IN").realisation_for(TradeDirection.EXPORT)
    assert scheme is not None
    return scheme


def _invoice(
    *,
    issued: date = date(2026, 10, 20),
    currency: str = "USD",
    total: str = "12000.00",
    outstanding: str = "12000.00",
    status: str = "open",
    ref: str = "EXP/26-27/0001",
) -> InvoiceFact:
    return InvoiceFact(
        id=uuid.uuid4(),
        ref=ref,
        shipment_id=uuid.uuid4(),
        entity_id=ENTITY,
        customer_id=uuid.uuid4(),
        customer_name="Nordhafen Trading GmbH (synthetic)",
        issue_date=issued,
        currency=currency,
        total_amount=Decimal(total),
        outstanding_amount=Decimal(outstanding),
        status=status,
    )


def _record(
    invoice: InvoiceFact,
    *,
    amount: str = "12000.00",
    stage: str = "payment_received",
    status: str = "open",
    deadline: date | None = date(2027, 7, 20),
) -> RecordFact:
    return RecordFact(
        id=uuid.uuid4(),
        invoice_id=invoice.id,
        payment_id=uuid.uuid4(),
        pack_code="IN",
        currency=invoice.currency,
        amount=Decimal(amount),
        realised_on=date(2026, 11, 25),
        current_stage=stage,
        status=status,
        deadline=deadline,
        certificate_id=None,
    )


def _request(
    kind: str, status: str, invoices: list[InvoiceFact], extended: date | None = None
) -> RequestFact:
    return RequestFact(
        id=uuid.uuid4(),
        ref=f"RRQ/26-27/{uuid.uuid4().hex[:4]}",
        kind=kind,
        status=status,
        extended_deadline=extended,
        invoice_ids=tuple(i.id for i in invoices),
    )


def _reason(
    kind: RealisationRequestKind,
    number: str,
    on: date | None,
    refs: list[str],
    due: date | None,
) -> str:
    return f"{kind.value} {number} {on} {','.join(refs)} {due}"


# ----------------------------------------------------------------------------- bands


@pytest.mark.parametrize(
    ("days_left", "band"),
    [
        (PROCEEDS_NEAR_DAYS + 1, ProceedsBand.OK),
        (PROCEEDS_NEAR_DAYS, ProceedsBand.DUE_SOON),
        (0, ProceedsBand.DUE_SOON),
        (-1, ProceedsBand.OVERDUE),
        (None, ProceedsBand.NO_DUE_DATE),
    ],
)
def test_band_boundaries(days_left: int | None, band: ProceedsBand) -> None:
    assert PROCEEDS_NEAR_DAYS == 30
    assert rules.band_for(days_left, None) is band
    caution = CautionRule(label="x", after_days_overdue=90, sources=("s",))
    assert rules.band_for(days_left, caution) is band
    # Caution only strictly past the pack's number of days overdue.
    assert rules.band_for(-90, caution) is ProceedsBand.OVERDUE
    assert rules.band_for(-91, caution) is ProceedsBand.CAUTION


def test_no_caution_number_means_overdue_never_caution() -> None:
    caution = CautionRule(label="RBI caution list", after_days_overdue=None, sources=("s",))
    for days in (-1, -365, -3650, -100_000):
        assert rules.band_for(days, caution) is ProceedsBand.OVERDUE
    in_rule = _scheme().caution
    assert in_rule is not None
    assert in_rule.after_days_overdue is None
    assert rules.band_for(-276, in_rule) is ProceedsBand.OVERDUE


# ------------------------------------------------------------------------- due dates


def test_due_date_precedence() -> None:
    scheme = _scheme()
    inv = _invoice(issued=date(2026, 10, 20))
    # 3. The invoice-date fallback: 9 months for USD from 2026-10-01.
    due = rules.invoice_due_date(scheme, inv, [], [])
    assert due == rules.DueDate(date(2027, 7, 20), DueDateBasis.INVOICE_DATE)
    # 2. An open record's deadline wins (the earliest of them); complete ones don't count.
    early = _record(inv, deadline=date(2027, 6, 1))
    late = _record(inv, deadline=date(2027, 8, 1))
    done = _record(inv, status="complete", deadline=date(2027, 1, 1))
    due = rules.invoice_due_date(scheme, inv, [late, early, done], [])
    assert due == rules.DueDate(date(2027, 6, 1), DueDateBasis.REALISATION_RECORD)
    # 1. The latest approved extension covering the invoice wins over both.
    approved = _request("extension", "approved", [inv], date(2027, 12, 31))
    older = _request("extension", "approved", [inv], date(2027, 10, 1))
    pending = _request("extension", "sent", [inv])
    other = _request("extension", "approved", [_invoice()], date(2028, 6, 1))
    due = rules.invoice_due_date(scheme, inv, [early], [older, approved, pending, other])
    assert due == rules.DueDate(date(2027, 12, 31), DueDateBasis.EXTENSION)
    # The row takes the earliest due date of the invoices not yet fully realised.
    paid = _invoice(issued=date(2026, 1, 5), outstanding="0")
    paid_done = _record(paid, status="complete", deadline=None)
    row, per = rules.row_due_date(scheme, [inv, paid], [paid_done], [], closed=False)
    assert row == rules.DueDate(date(2027, 7, 20), DueDateBasis.INVOICE_DATE)
    assert per[paid.id] is not None
    # A closed row keeps its last due date (all invoices).
    row, _ = rules.row_due_date(scheme, [paid], [paid_done], [], closed=True)
    assert row is not None
    assert row.basis is DueDateBasis.INVOICE_DATE
    # No invoice: no due date.
    assert rules.row_due_date(scheme, [], [], [], closed=False)[0] is None


def test_inr_invoice_uses_the_inr_period() -> None:
    scheme = _scheme()
    issued = date(2026, 10, 20)
    assert rules.fallback_due_date(scheme, issued, "INR") == date(2027, 10, 20)
    assert rules.fallback_due_date(scheme, issued, "USD") == date(2027, 7, 20)
    # Before the 2026 regulations: 9 months (the spec's example, due 2026-03-10).
    assert rules.fallback_due_date(scheme, date(2025, 6, 10), "USD") == date(2026, 3, 10)
    inr = _invoice(issued=issued, currency="INR")
    due = rules.invoice_due_date(scheme, inr, [], [])
    assert due == rules.DueDate(date(2027, 10, 20), DueDateBasis.INVOICE_DATE)
    # A pack without a period has no fallback.
    bare = dataclasses.replace(scheme, periods=(), deadline_months=None)
    assert rules.fallback_due_date(bare, issued, "USD") is None


# ----------------------------------------------------------------------------- steps


def _reach(records: list[RecordFact], irm: bool = False) -> dict[uuid.UUID, int]:
    scheme = _scheme()
    return {r.id: rules.record_reach(r, scheme, irm_mapped=irm) for r in records}


def test_steps_follow_the_pack_and_the_irm_rule() -> None:
    scheme = _scheme()
    codes = [s.step for s in rules.steps_for(scheme, [], [], {})]
    assert codes == [
        "shipping_bill",
        "invoice",
        "payment_received",
        "bank_advice",
        "ebrc_filed",
        "ebrc_issued",
    ]
    # No invoice: invoice missing, the rest not yet.
    steps = {s.step: s.status for s in rules.steps_for(scheme, [], [], {})}
    assert steps["invoice"] is ProceedsStepStatus.MISSING
    assert steps["payment_received"] is ProceedsStepStatus.NOT_YET
    assert rules.missing_step(rules.steps_for(scheme, [], [], {}), closed=False) == "invoice"
    # Unpaid: payment missing, later stages not yet.
    inv = _invoice()
    steps = {s.step: s.status for s in rules.steps_for(scheme, [inv], [], {})}
    assert (steps["payment_received"], steps["bank_advice"]) == (
        ProceedsStepStatus.MISSING,
        ProceedsStepStatus.NOT_YET,
    )
    # Paid in full, no IRM: bank advice missing.
    paid = dataclasses.replace(inv, outstanding_amount=Decimal(0))
    rec = _record(paid)
    steps = {s.step: s.status for s in rules.steps_for(scheme, [paid], [rec], _reach([rec]))}
    assert (steps["payment_received"], steps["bank_advice"]) == (
        ProceedsStepStatus.DONE,
        ProceedsStepStatus.MISSING,
    )
    # A mapped IRM proves stage 1, not later ones.
    steps = {
        s.step: s.status for s in rules.steps_for(scheme, [paid], [rec], _reach([rec], irm=True))
    }
    assert (steps["bank_advice"], steps["ebrc_filed"]) == (
        ProceedsStepStatus.DONE,
        ProceedsStepStatus.MISSING,
    )
    # Part paid: payment partial; one of two records at e-BRC filed -> partial.
    part = dataclasses.replace(inv, outstanding_amount=Decimal("2000.00"))
    a = _record(part, amount="5000", stage="ebrc_filed")
    b = _record(part, amount="5000")
    steps = {s.step: s.status for s in rules.steps_for(scheme, [part], [a, b], _reach([a, b]))}
    assert steps["payment_received"] is ProceedsStepStatus.PARTIAL
    assert steps["bank_advice"] is ProceedsStepStatus.PARTIAL
    # IRM rule needs a remittance scheme and two stages.
    assert rules.irm_rule_applies(scheme, True) is True
    assert rules.irm_rule_applies(scheme, False) is False
    one_stage = dataclasses.replace(scheme, stages=scheme.stages[:1], certificate=None)
    assert rules.irm_rule_applies(one_stage, True) is False


def test_closed_and_next_action() -> None:
    scheme = _scheme()
    inv = _invoice(outstanding="0")
    done = _record(inv, status="complete", stage="ebrc_issued")
    assert rules.is_closed([inv], [done]) is True
    assert rules.is_closed([], []) is False
    steps = rules.steps_for(scheme, [inv], [done], _reach([done]))
    assert rules.missing_step(steps, closed=True) is None
    act = rules.next_action(
        scheme,
        steps,
        closed=True,
        band=ProceedsBand.OK,
        extension_live=False,
        has_remittance_scheme=True,
    )
    assert act == (NextAction.NONE, None)

    def action(
        invoices: list[InvoiceFact],
        records: list[RecordFact],
        band: ProceedsBand,
        *,
        live: bool = False,
        irm: bool = False,
    ) -> tuple[NextAction, str | None]:
        steps = rules.steps_for(scheme, invoices, records, _reach(records, irm))
        return rules.next_action(
            scheme,
            steps,
            closed=False,
            band=band,
            extension_live=live,
            has_remittance_scheme=True,
        )

    open_inv = _invoice()
    assert action([], [], ProceedsBand.NO_DUE_DATE) == (NextAction.ADD_INVOICE, None)
    assert action([open_inv], [], ProceedsBand.OK) == (NextAction.COLLECT_PAYMENT, None)
    assert action([open_inv], [], ProceedsBand.OVERDUE) == (NextAction.REQUEST_EXTENSION, None)
    assert action([open_inv], [], ProceedsBand.CAUTION) == (NextAction.REQUEST_EXTENSION, None)
    assert action([open_inv], [], ProceedsBand.OVERDUE, live=True) == (
        NextAction.COLLECT_PAYMENT,
        None,
    )
    paid = _invoice(outstanding="0")
    rec = _record(paid)
    assert action([paid], [rec], ProceedsBand.OK) == (NextAction.GET_BANK_ADVICE, None)
    assert action([paid], [rec], ProceedsBand.OK, irm=True) == (
        NextAction.COMPLETE_STAGE,
        "ebrc_filed",
    )


# ----------------------------------------------------------------------------- drafts


def _drafts(
    invoices: list[InvoiceFact],
    records: list[RecordFact],
    band: ProceedsBand,
    requests: list[RequestFact] | None = None,
    *,
    closed: bool = False,
) -> list[rules.Draft]:
    scheme = _scheme()
    _, per = rules.row_due_date(scheme, invoices, records, requests or [], closed=closed)
    return rules.drafts_for(
        scheme,
        shipping_bill_number="4410275",
        shipping_bill_date=date(2025, 6, 12),
        invoices=invoices,
        records=records,
        requests=requests or [],
        due_dates=per,
        band=band,
        closed=closed,
        today=TODAY,
        reason=_reason,
    )


def test_no_drafts_when_ok_or_fully_paid() -> None:
    inv = _invoice()
    assert _drafts([inv], [], ProceedsBand.OK) == []
    assert _drafts([inv], [], ProceedsBand.NO_DUE_DATE) == []
    paid = _invoice(outstanding="0", status="paid")
    assert _drafts([paid], [_record(paid)], ProceedsBand.OVERDUE) == []
    assert _drafts([inv], [], ProceedsBand.OVERDUE, closed=True) == []


def test_overdue_row_drafts_one_extension_and_one_write_off_per_currency() -> None:
    old = _invoice(
        issued=date(2025, 6, 10), total="18355.00", outstanding="18355.00", ref="EXP/25-26/0042"
    )
    eur = _invoice(
        issued=date(2025, 7, 1),
        currency="EUR",
        total="500",
        outstanding="300",
        status="partially_paid",
        ref="EXP/25-26/0050",
    )
    eur_rec = _record(eur, amount="200", deadline=date(2026, 4, 1))
    drafts = _drafts([old, eur], [eur_rec], ProceedsBand.OVERDUE)
    assert [(d.kind.value, d.currency) for d in drafts] == [
        ("extension", "EUR"),
        ("write_off", "EUR"),
        ("extension", "USD"),
        ("write_off", "USD"),
    ]
    usd_ext = drafts[2].body
    assert usd_ext.invoice_ids == [old.id]
    assert usd_ext.realisation_ids == []
    # max(due 2026-03-10, today 2026-12-11) + 90 days.
    assert usd_ext.requested_date == date(2027, 3, 11)
    assert usd_ext.amount is None
    assert "4410275" in usd_ext.reason
    assert "2026-03-10" in usd_ext.reason
    usd_wo = drafts[3].body
    assert (usd_wo.amount, usd_wo.requested_date, usd_wo.realisation_ids) == (
        Decimal("18355.00"),
        None,
        [],
    )
    eur_ext = drafts[0].body
    assert eur_ext.realisation_ids == [eur_rec.id]
    assert drafts[1].body.amount == Decimal("300")
    # A live extension over the USD invoice hides only that kind for that currency.
    live = _request("extension", "draft", [old])
    kinds = [
        (d.kind.value, d.currency)
        for d in _drafts([old, eur], [eur_rec], ProceedsBand.OVERDUE, [live])
    ]
    assert ("extension", "USD") not in kinds
    assert ("write_off", "USD") in kinds
    # A decided or withdrawn one doesn't.
    for status in ("approved", "rejected"):
        gone = _request(
            "extension", status, [old], date(2026, 6, 1) if status == "approved" else None
        )
        kinds = [
            (d.kind.value, d.currency) for d in _drafts([old], [], ProceedsBand.OVERDUE, [gone])
        ]
        assert ("extension", "USD") in kinds


def test_requested_date_is_after_every_current_deadline() -> None:
    soon = _invoice(issued=date(2026, 3, 20), outstanding="100")
    later = _invoice(issued=date(2026, 11, 30), outstanding="100")
    rec = _record(later, amount="1", deadline=date(2027, 9, 1))
    (ext, _wo) = _drafts([soon, later], [rec], ProceedsBand.DUE_SOON)
    assert ext.body.requested_date is not None
    assert ext.body.requested_date > date(2027, 9, 1)


def test_a_closed_row_keeps_its_latest_due_date() -> None:
    scheme = _scheme()
    early = _invoice(issued=date(2026, 1, 5), outstanding="0")
    late = _invoice(issued=date(2026, 10, 20), outstanding="0")
    done = [
        _record(early, status="complete", deadline=None),
        _record(late, status="complete", deadline=None),
    ]
    row, _ = rules.row_due_date(scheme, [early, late], done, [], closed=True)
    assert row == rules.DueDate(date(2027, 7, 20), DueDateBasis.INVOICE_DATE)


def test_money_fully_received_is_not_overdue_while_proof_is_pending() -> None:
    scheme = _scheme()
    # Issued 2025-06-10 (due 2026-03-10), paid in full, bank advice and e-BRC still pending.
    paid = _invoice(issued=date(2025, 6, 10), outstanding="0", status="paid")
    rec = _record(paid, deadline=date(2026, 3, 10))
    due, per = rules.row_due_date(scheme, [paid], [rec], [], closed=False)
    assert due is None
    assert per[paid.id] == rules.DueDate(date(2026, 3, 10), DueDateBasis.REALISATION_RECORD)
    assert rules.row_band(None, scheme.caution, [paid], closed=False) is ProceedsBand.OK
    steps = {s.step: s.status for s in rules.steps_for(scheme, [paid], [rec], _reach([rec]))}
    assert (steps["payment_received"], steps["bank_advice"]) == (
        ProceedsStepStatus.DONE,
        ProceedsStepStatus.MISSING,
    )
    # With another invoice still owed, the row's date and band come from that one only.
    owed = _invoice(issued=date(2026, 10, 20))
    due, _ = rules.row_due_date(scheme, [paid, owed], [rec], [], closed=False)
    assert due == rules.DueDate(date(2027, 7, 20), DueDateBasis.INVOICE_DATE)
    assert rules.row_band(232, scheme.caution, [paid, owed], closed=False) is ProceedsBand.OK
    assert rules.row_band(-1, scheme.caution, [paid, owed], closed=False) is ProceedsBand.OVERDUE
    # No drafts: nothing outstanding to extend or write off.
    assert _drafts([paid], [rec], ProceedsBand.OK) == []


def test_reason_copy_dates_and_invoice_plural() -> None:
    from app.services.export_proceeds_service import _reason

    one = _reason(
        RealisationRequestKind.EXTENSION, "4410275", date(2025, 6, 12), ["A/1"], date(2026, 3, 10)
    )
    assert "shipping bill 4410275 dated 12 Jun 2025 (invoice A/1)" in one
    assert "due on 10 Mar 2026" in one
    two = _reason(RealisationRequestKind.WRITE_OFF, "4410275", None, ["A/1", "A/2"], None)
    assert "(invoices A/1, A/2)" in two
    assert "(date not recorded)" in two
