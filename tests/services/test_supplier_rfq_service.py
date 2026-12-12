"""Supplier RFQ rules that need no database (#235): the status table, the price and currency
checks with their error codes, supplier de-duplication, the request schemas, and that the registries
the feature extends list it exactly."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core import copy
from app.core.exceptions import UnprocessableError
from app.core.numbering import DEFAULT_SERIES, NumberingReset
from app.core.order_constants import (
    SUPPLIER_RFQ_LOCKED,
    SUPPLIER_RFQ_TRANSITIONS,
    SupplierRfqStatus,
)
from app.core.subjects import SUBJECTS, TASK_SUBJECTS, SubjectType
from app.schemas.supplier_rfq import (
    SupplierRfqCreate,
    SupplierRfqQuoteIn,
    SupplierRfqTransition,
    SupplierRfqUpdate,
)
from app.services.supplier_rfq_service import (
    check_price,
    is_locked,
    transition_allowed,
    unique_in_order,
)

S = SupplierRfqStatus


@pytest.mark.parametrize(
    ("status", "to", "allowed"),
    [
        ("draft", "sent", True),
        ("draft", "cancelled", True),
        ("draft", "quoted", False),
        ("draft", "awarded", False),
        ("sent", "quoted", True),
        ("sent", "cancelled", True),
        ("sent", "awarded", False),
        ("quoted", "awarded", True),
        ("quoted", "cancelled", True),
        ("quoted", "closed", False),
        ("awarded", "closed", True),
        ("awarded", "cancelled", True),
        ("closed", "cancelled", False),
        ("closed", "draft", False),
        ("cancelled", "closed", False),
        ("cancelled", "sent", False),
    ],
)
def test_the_status_table(status: str, to: str, allowed: bool) -> None:
    assert transition_allowed(status, to) is allowed


def test_every_status_has_a_row_and_terminal_ones_go_nowhere() -> None:
    assert set(SUPPLIER_RFQ_TRANSITIONS) == set(S)
    assert SUPPLIER_RFQ_TRANSITIONS[S.CLOSED] == frozenset()
    assert SUPPLIER_RFQ_TRANSITIONS[S.CANCELLED] == frozenset()
    # A request never moves back.
    order = [S.DRAFT, S.SENT, S.QUOTED, S.AWARDED, S.CLOSED]
    for status, nexts in SUPPLIER_RFQ_TRANSITIONS.items():
        for to in nexts - {S.CANCELLED}:
            assert order.index(to) > order.index(status)


@pytest.mark.parametrize(
    ("status", "locked"),
    [
        ("draft", False),
        ("sent", False),
        ("quoted", False),
        ("awarded", True),
        ("closed", True),
        ("cancelled", True),
    ],
)
def test_locked_statuses(status: str, locked: bool) -> None:
    assert is_locked(status) is locked
    assert (SupplierRfqStatus(status) in SUPPLIER_RFQ_LOCKED) is locked


def test_suppliers_are_listed_once_in_the_order_given() -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert unique_in_order([b, a, b, c, a]) == [b, a, c]
    assert unique_in_order([]) == []


@pytest.mark.parametrize("price", ["0", "0.0000", "-0.0001", "-12"])
def test_a_price_must_be_above_zero(price: str) -> None:
    with pytest.raises(UnprocessableError) as raised:
        check_price(Decimal(price), "USD")
    assert raised.value.details == {"code": "amount_positive"}


@pytest.mark.parametrize("currency", ["ZZZ", "XAU", "XXX", "US", "dollars", "", "12A", "  "])
def test_a_currency_must_be_a_known_tradeable_code(currency: str) -> None:
    with pytest.raises(UnprocessableError) as raised:
        check_price(Decimal("1.5"), currency)
    assert raised.value.details == {"code": "unknown_currency"}


@pytest.mark.parametrize(("raw", "normalised"), [("usd", "USD"), (" eur ", "EUR"), ("INR", "INR")])
def test_a_currency_is_normalised(raw: str, normalised: str) -> None:
    assert check_price(Decimal("0.99"), raw) == normalised


def test_the_price_check_answers_before_the_currency_check() -> None:
    with pytest.raises(UnprocessableError) as raised:
        check_price(Decimal(0), "ZZZ")
    assert raised.value.details == {"code": "amount_positive"}


# ---------------------------------------------------------------- schemas


def _create(**kw: object) -> dict[str, object]:
    return {
        "product_id": str(uuid.uuid4()),
        "quantity": "16000",
        "unit": "kgm",
        "supplier_ids": [str(uuid.uuid4())],
        **kw,
    }


def test_create_defaults_and_normalisation() -> None:
    made = SupplierRfqCreate.model_validate(_create())
    assert made.send is False
    assert made.needed_by is None
    assert made.unit == "KGM"
    assert made.quantity == Decimal(16000)


@pytest.mark.parametrize(
    "bad",
    [
        {"quantity": "0"},
        {"quantity": "-3"},
        {"quantity": 12.5},  # a JSON float isn't exact
        {"quantity": "1.00001"},
        {"supplier_ids": []},
        {"supplier_ids": [str(uuid.uuid4())] * 21},
        {"unit": "KILOGRAMS"},
        {"needed_by": "soon"},
        {"surprise": True},
    ],
)
def test_create_refuses_bad_input(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SupplierRfqCreate.model_validate(_create(**bad))


def test_update_tells_unsent_from_null() -> None:
    sent = SupplierRfqUpdate.model_validate({"needed_by": None})
    assert "needed_by" in sent.model_fields_set
    assert sent.needed_by is None
    assert SupplierRfqUpdate.model_validate({}).model_fields_set == set()
    with pytest.raises(ValidationError):
        SupplierRfqUpdate.model_validate({"supplier_ids": []})


def test_quote_in_takes_any_price_so_the_service_can_name_the_error() -> None:
    quote = SupplierRfqQuoteIn.model_validate(
        {"supplier_id": str(uuid.uuid4()), "unit_price": "-1", "currency": "ZZZ"}
    )
    assert quote.unit_price == Decimal(-1)
    assert quote.currency == "ZZZ"
    with pytest.raises(ValidationError):
        SupplierRfqQuoteIn.model_validate(
            {"supplier_id": str(uuid.uuid4()), "unit_price": 0.99, "currency": "USD"}
        )
    with pytest.raises(ValidationError):
        SupplierRfqQuoteIn.model_validate(
            {
                "supplier_id": str(uuid.uuid4()),
                "unit_price": "1",
                "currency": "USD",
                "lead_time_days": -1,
            }
        )


def test_transition_targets_are_cancelled_or_closed_only() -> None:
    assert SupplierRfqTransition.model_validate({"to": "closed"}).reason is None
    for to in ("draft", "sent", "quoted", "awarded"):
        with pytest.raises(ValidationError):
            SupplierRfqTransition.model_validate({"to": to})
    with pytest.raises(ValidationError):
        SupplierRfqTransition.model_validate({"to": "cancelled", "reason": "x" * 501})


# ---------------------------------------------------------------- registries


def test_the_supplier_series_is_its_own_and_not_the_enquiry_one() -> None:
    template, reset = DEFAULT_SERIES["supplier_rfq"]
    assert template == "RFQ-{yy}-{seq:4}"
    assert reset is NumberingReset.CALENDAR_YEAR
    assert DEFAULT_SERIES["rfq"][0] == "RFQ-{seq:4}"


def test_supplier_rfq_is_a_record_subject_with_tasks_and_trade_permissions() -> None:
    spec = SUBJECTS[SubjectType.SUPPLIER_RFQ]
    assert (spec.read.value, spec.write.value) == ("trade:read", "trade:write")
    assert SubjectType.SUPPLIER_RFQ in TASK_SUBJECTS
    assert SubjectType.SUPPLIER_RFQ.value == "supplier_rfq"


def test_events_and_messages_have_copy() -> None:
    assert set(copy.SUPPLIER_RFQ_EVENTS) == {
        "supplier_rfq.created",
        "supplier_rfq.updated",
        "supplier_rfq.sent",
        "supplier_rfq.quote_added",
        "supplier_rfq.awarded",
        "supplier_rfq.cancelled",
        "supplier_rfq.closed",
    }
    for key in ("amount_positive", "unknown_currency", "supplier_not_invited", "rfq_not_draft"):
        assert copy.SUPPLIER_RFQS[key]
    text = " ".join(copy.SUPPLIER_RFQS.values()) + " ".join(copy.SUPPLIER_RFQ_EVENTS.values())
    assert "agent" not in text.lower()


def test_the_message_body_fills_from_master_data() -> None:
    body = copy.SUPPLIER_RFQS["message_body"].format(
        name="Li Wei",
        ref="RFQ-26-0001",
        product="Sorbitol 70%",
        quantity="16000",
        unit="KGM",
        needed=copy.SUPPLIER_RFQS["message_needed"].format(date="2027-01-15"),
    )
    assert "Dear Li Wei" in body
    assert "16000 KGM of Sorbitol 70%" in body
    assert "We need it by 2027-01-15." in body
    assert "RFQ-26-0001" in body
