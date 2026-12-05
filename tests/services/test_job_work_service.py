"""Job work (#301, ADR 0414): the pure rules: the material balance and its loss warning, issue
totals, the charge and cost roll-up, status after receipts, transitions, the return period and the
pack hooks' `_global` defaults. Synthetic data only."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.order_constants import (
    JOB_WORK_TRANSITIONS,
    JobWorkBalanceResult,
    JobWorkLineKind,
    JobWorkStatus,
)
from app.models.job_work import JobWorkConsumption, JobWorkIssue
from app.packs.registry import get_pack
from app.schemas.job_work import JobWorkBalance, JobWorkReceiptCreate, JobWorkTransition
from app.services.job_work_service import (
    IssueFact,
    Settlement,
    _makes_lot,
    after_receipt,
    balance_of,
    charge_for,
    due_back,
    issue_totals,
    loss_pct,
    material_cost,
    pct_text,
    transition_allowed,
    unit_cost_of,
)

D = Decimal
GREY = uuid.uuid4()
DYE = uuid.uuid4()


def _balance(
    issues: list[IssueFact], settlements: list[Settlement], allowed: str = "3"
) -> JobWorkBalance:
    return balance_of(
        issues,
        settlements,
        allowed_loss_pct=D(allowed),
        received_output=D("4700"),
        expected_output=D("4850"),
        output_unit="MTR",
        names={GREY: "Grey fabric", DYE: "Dye"},
    )


# ---------------------------------------------------------------- AC3: the balance


def test_ac3_balance_of_the_ticket_example_warns_above_the_allowed_loss() -> None:
    """Sent 5,000 KGM grey fabric; 4,700 MTR dyed came back using 4,750 KGM with 190 KGM lost,
    plus 60 KGM scrap: loss 3.8% is above the allowed 3%."""
    issue = IssueFact(uuid.uuid4(), GREY, "KGM", D("5000"))
    b = balance_of(
        [issue],
        [
            Settlement(issue.id, JobWorkLineKind.OUTPUT, D("4750"), D("190")),
            Settlement(issue.id, JobWorkLineKind.SCRAP, D("60")),
        ],
        allowed_loss_pct=D("3"),
        received_output=D("4700"),
        expected_output=D("4850"),
        output_unit="MTR",
        names={GREY: "Grey fabric"},
    )
    assert b.unit == "KGM"
    assert (b.sent, b.consumed, b.scrap, b.returned, b.loss, b.open) == (
        D("5000"),
        D("4750"),
        D("60"),
        D("0"),
        D("190"),
        D("0"),
    )
    assert b.loss_pct == D("3.8000")
    assert b.result is JobWorkBalanceResult.WARN
    assert b.message == "Loss 3.8% is above the allowed 3%"
    assert (b.received_output, b.expected_output, b.output_unit) == (D("4700"), D("4850"), "MTR")
    [m] = b.materials
    assert m.result is JobWorkBalanceResult.WARN
    assert m.product_name == "Grey fabric"


def test_ac3_loss_at_the_allowed_percentage_is_ok() -> None:
    issue = IssueFact(uuid.uuid4(), GREY, "KGM", D("1000"))
    b = _balance([issue], [Settlement(issue.id, JobWorkLineKind.OUTPUT, D("970"), D("30"))])
    assert b.loss_pct == D("3.0000")
    assert b.result is JobWorkBalanceResult.OK
    assert b.message is None


def test_ac3_open_material_is_still_at_the_job_worker_not_lost() -> None:
    issue = IssueFact(uuid.uuid4(), GREY, "KGM", D("1000"))
    b = _balance([issue], [Settlement(issue.id, JobWorkLineKind.OUTPUT, D("400"), D("5"))])
    assert b.open == D("595")
    assert b.loss == D("5")
    assert b.result is JobWorkBalanceResult.OK


def test_ac3_returned_material_counts_as_returned() -> None:
    issue = IssueFact(uuid.uuid4(), GREY, "KGM", D("100"))
    b = _balance([issue], [Settlement(issue.id, JobWorkLineKind.RETURNED_MATERIAL, D("100"))])
    assert b.returned == D("100")
    assert b.open == D("0")


def test_ac3_materials_in_different_units_are_never_added_up() -> None:
    fabric = IssueFact(uuid.uuid4(), GREY, "KGM", D("1000"))
    dye = IssueFact(uuid.uuid4(), DYE, "LTR", D("50"))
    b = balance_of(
        [fabric, dye],
        [
            Settlement(fabric.id, JobWorkLineKind.OUTPUT, D("990"), D("10")),
            Settlement(dye.id, JobWorkLineKind.OUTPUT, D("40"), D("10")),
        ],
        allowed_loss_pct=D("3"),
        received_output=D("0"),
        expected_output=D("1"),
        output_unit="MTR",
        names={GREY: "Grey fabric", DYE: "Dye"},
    )
    assert b.unit is None
    assert b.sent is None
    assert b.loss is None
    assert b.loss_pct is None
    by_product = {m.product_id: m for m in b.materials}
    assert by_product[GREY].loss_pct == D("1.0000")
    assert by_product[GREY].result is JobWorkBalanceResult.OK
    assert by_product[DYE].loss_pct == D("20.0000")
    assert b.result is JobWorkBalanceResult.WARN
    assert b.message is not None
    assert "Dye (LTR): 20%" in b.message


def test_ac3_two_issues_of_one_material_add_up() -> None:
    a = IssueFact(uuid.uuid4(), GREY, "KGM", D("300"))
    c = IssueFact(uuid.uuid4(), GREY, "KGM", D("700"))
    b = _balance(
        [a, c],
        [
            Settlement(a.id, JobWorkLineKind.OUTPUT, D("290"), D("10")),
            Settlement(c.id, JobWorkLineKind.OUTPUT, D("680"), D("20")),
        ],
    )
    [m] = b.materials
    assert (m.sent, m.loss, m.loss_pct) == (D("1000"), D("30"), D("3.0000"))


def test_ac3_nothing_sent_is_ok_with_empty_totals() -> None:
    b = _balance([], [])
    assert b.materials == []
    assert b.sent is None
    assert b.result is JobWorkBalanceResult.OK


def test_issue_totals_split_by_kind() -> None:
    i = uuid.uuid4()
    t = issue_totals(
        [
            Settlement(i, JobWorkLineKind.OUTPUT, D("10"), D("1")),
            Settlement(i, JobWorkLineKind.SCRAP, D("2")),
            Settlement(i, JobWorkLineKind.RETURNED_MATERIAL, D("3"), D("0.5")),
        ]
    )[i]
    assert (t.consumed, t.scrap, t.returned, t.loss, t.settled) == (
        D("10"),
        D("2"),
        D("3"),
        D("1.5"),
        D("16.5"),
    )


@pytest.mark.parametrize(
    ("loss", "sent", "pct"),
    [("0", "0", "0"), ("1", "3", "33.3333"), ("190", "5000", "3.8000"), ("2", "3", "66.6667")],
)
def test_loss_pct_rounds_to_four_places(loss: str, sent: str, pct: str) -> None:
    assert loss_pct(D(loss), D(sent)) == D(pct)


@pytest.mark.parametrize(("value", "text"), [("3.8000", "3.8"), ("3", "3"), ("33.3333", "33.33")])
def test_pct_text(value: str, text: str) -> None:
    assert pct_text(D(value)) == text


# ---------------------------------------------------------------- AC2: cost and status


def test_ac2_charge_per_unit_and_lump_sum_share() -> None:
    assert charge_for(D("2.5"), "per_unit", quantity=D("100"), order_quantity=D("400")) == D(
        "250.0"
    )
    assert charge_for(D("1000"), "lump_sum", quantity=D("100"), order_quantity=D("400")) == D("250")
    assert charge_for(None, None, quantity=D("100"), order_quantity=D("400")) == D(0)


def _issue(**kw: object) -> JobWorkIssue:
    base: dict[str, object] = {
        "quantity": D("50"),
        "unit": "XBG",
        "lot_quantity": D("1250"),
        "lot_unit": "KGM",
        "unit_cost": D("2"),
        "cost_currency": "USD",
    }
    base.update(kw)
    return JobWorkIssue(**base)


def test_ac2_material_cost_uses_the_lot_cost_copied_at_issue() -> None:
    # 50 bags = 1,250 kg at USD 2/kg: 10 bags settled cost USD 500.
    assert material_cost(_issue(), D("10")) == (D("500"), "USD")


def test_ac2_material_without_a_lot_cost_has_no_cost() -> None:
    assert material_cost(_issue(unit_cost=None, cost_currency=None), D("10")) is None
    assert material_cost(_issue(lot_quantity=None), D("10")) is None


def test_ac2_unit_cost_rounds_half_up_to_four_places() -> None:
    assert unit_cost_of(D("1000"), D("3")) == D("333.3333")
    assert unit_cost_of(D("2"), D("3")) == D("0.6667")


@pytest.mark.parametrize(
    ("status", "received", "expected", "to"),
    [
        ("issued", "100", "100", JobWorkStatus.COMPLETED),
        ("in_process", "120", "100", JobWorkStatus.COMPLETED),
        ("issued", "40", "100", JobWorkStatus.PARTLY_RECEIVED),
        ("partly_received", "99", "100", JobWorkStatus.PARTLY_RECEIVED),
        # Only scrap or returned material: the status stays.
        ("in_process", "0", "100", JobWorkStatus.IN_PROCESS),
    ],
)
def test_ac2_status_after_a_receipt(
    status: str, received: str, expected: str, to: JobWorkStatus
) -> None:
    assert after_receipt(status, D(received), D(expected)) is to


def test_ac2_lump_sum_shares_never_exceed_the_lump_sum() -> None:
    # 400 lump sum over 100 expected: 60 then 60 more is 240 + 160, not 240 + 240.
    first = charge_for(D("400"), "lump_sum", quantity=D("60"), order_quantity=D("100"))
    second = charge_for(
        D("400"), "lump_sum", quantity=D("60"), order_quantity=D("100"), already=D("60")
    )
    assert (first, second) == (D("240"), D("160"))
    assert first + second == D("400")
    # Output past the expected quantity carries no further charge.
    assert charge_for(
        D("400"), "lump_sum", quantity=D("10"), order_quantity=D("100"), already=D("120")
    ) == D(0)
    # Per-unit charges are not capped.
    assert charge_for(
        D("2"), "per_unit", quantity=D("10"), order_quantity=D("100"), already=D("120")
    ) == D("20")


@pytest.mark.parametrize(
    ("status", "received", "expected", "to"),
    [
        # The output is in but material is still at the job worker: not completed yet.
        ("issued", "100", "100", JobWorkStatus.PARTLY_RECEIVED),
        ("partly_received", "120", "100", JobWorkStatus.PARTLY_RECEIVED),
        ("issued", "40", "100", JobWorkStatus.PARTLY_RECEIVED),
        ("in_process", "0", "100", JobWorkStatus.IN_PROCESS),
    ],
)
def test_ac2_open_material_keeps_the_order_from_completing(
    status: str, received: str, expected: str, to: JobWorkStatus
) -> None:
    assert after_receipt(status, D(received), D(expected), material_open=True) is to


def test_ac2_which_lines_make_a_lot() -> None:
    lot_issue = JobWorkIssue(id=uuid.uuid4(), lot_id=uuid.uuid4())
    loose_issue = JobWorkIssue(id=uuid.uuid4(), lot_id=None)
    issues = {lot_issue.id: lot_issue, loose_issue.id: loose_issue}
    from_lot = [JobWorkConsumption(issue_id=lot_issue.id)]
    loose = [JobWorkConsumption(issue_id=loose_issue.id)]
    assert _makes_lot(JobWorkLineKind.OUTPUT, False, loose, issues)
    assert _makes_lot(JobWorkLineKind.RETURNED_MATERIAL, False, from_lot, issues)
    assert not _makes_lot(JobWorkLineKind.RETURNED_MATERIAL, False, loose, issues)
    assert _makes_lot(JobWorkLineKind.SCRAP, True, loose, issues)
    assert not _makes_lot(JobWorkLineKind.SCRAP, False, from_lot, issues)


def test_ac2_every_receipt_line_names_the_issues_it_settles() -> None:
    line: dict[str, object] = {
        "kind": "output",
        "product_id": str(uuid.uuid4()),
        "quantity": "1",
        "unit": "MTR",
    }
    with pytest.raises(ValidationError):
        JobWorkReceiptCreate.model_validate(
            {"received_on": "2026-12-01", "lines": [{**line, "consumptions": []}]}
        )
    with pytest.raises(ValidationError):
        JobWorkReceiptCreate.model_validate({"received_on": "2026-12-01", "lines": [line]})


# ---------------------------------------------------------------- AC4: transitions


@pytest.mark.parametrize(
    ("status", "to", "ok"),
    [
        ("draft", "issued", True),
        ("draft", "cancelled", True),
        ("issued", "in_process", True),
        ("issued", "cancelled", True),
        ("in_process", "cancelled", True),
        ("partly_received", "completed", True),
        ("draft", "completed", False),
        ("in_process", "completed", False),
        ("partly_received", "cancelled", False),
        ("completed", "cancelled", False),
        ("cancelled", "issued", False),
    ],
)
def test_ac4_transition_table(status: str, to: str, ok: bool) -> None:
    assert transition_allowed(status, to) is ok


def test_ac4_terminal_statuses_go_nowhere() -> None:
    assert JOB_WORK_TRANSITIONS[JobWorkStatus.COMPLETED] == frozenset()
    assert JOB_WORK_TRANSITIONS[JobWorkStatus.CANCELLED] == frozenset()
    assert set(JOB_WORK_TRANSITIONS) == set(JobWorkStatus)


def test_ac4_partly_received_is_reached_only_by_receipts() -> None:
    with pytest.raises(ValidationError):
        JobWorkTransition.model_validate({"to": "partly_received"})


# ---------------------------------------------------------------- AC6: the return period hook


def test_ac6_due_back_adds_the_pack_period() -> None:
    assert due_back(date(2026, 1, 10), 365) == date(2027, 1, 10)
    assert due_back(date(2026, 1, 10), None) is None


def test_ac6_global_pack_sets_no_return_period_and_no_documents() -> None:
    pack = get_pack(None)
    assert pack.job_work_return_period("input") is None
    assert pack.job_work_return_period("capital_goods") is None
    assert pack.job_work_documents() == []


def test_ac6_a_pack_with_periods_answers_per_goods_class() -> None:
    pack = replace(
        get_pack(None),
        job_work_return_days=(("input", 365), ("capital_goods", 1095)),
        job_work_document_types=("JOB_WORK_CHALLAN",),
    )
    assert pack.job_work_return_period("input") == 365
    assert pack.job_work_return_period("capital_goods") == 1095
    assert pack.job_work_documents() == ["JOB_WORK_CHALLAN"]
