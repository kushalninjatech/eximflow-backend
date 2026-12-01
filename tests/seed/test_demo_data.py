"""The demo catalogue is consistent and synthetic (ADR 0064); the scripted AI answers per task."""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest

from app.clients.llm.base import LLMRequest
from app.core.constants import Role
from app.seed.demo import PROGRESS
from app.seed.demo_ai import DemoAI, classification, requirement
from app.seed.demo_data import (
    BL_SHIPMENT,
    CARRIER_PREFIX,
    LANES,
    PARTIES,
    PRODUCTS,
    RFQS,
    SHIPMENTS,
    USERS,
)
from app.seed.walkthrough import _quarter
from app.validators.container import container_check_digit


def test_shipments_are_exp_0384_to_0425_once_each() -> None:
    numbers = [s.number for s in SHIPMENTS]
    assert numbers == list(range(384, 426))
    assert {s.ref for s in SHIPMENTS} >= {"EXP-0384", "EXP-0409", "EXP-0425"}
    assert next(s for s in SHIPMENTS if s.number == BL_SHIPMENT).from_order


def test_every_lane_and_party_reference_resolves() -> None:
    keys = {p.key for p in PARTIES}
    products = {p.key for p in PRODUCTS}
    for lane in LANES.values():
        assert lane.customer in keys
        assert lane.carrier in CARRIER_PREFIX
        assert lane.product in products
        assert lane.supplier is None or lane.supplier in keys
    assert {s.lane for s in SHIPMENTS} == set(LANES)
    for customer, product, *_ in RFQS:
        assert customer in keys
        assert product in products


def test_every_role_has_a_user_and_names_are_unique() -> None:
    assert {u.role for u in USERS} == set(Role)
    assert len({u.subject for u in USERS}) == len(USERS)
    assert len({p.legal_name for p in PARTIES}) == len(PARTIES)


def test_only_reserved_domains_and_synthetic_names() -> None:
    for p in PARTIES:
        assert p.domain.endswith(".example"), p.domain
        for c in p.contacts:
            assert c.email is None or c.email.endswith(".example")
    for u in USERS:
        assert u.email.endswith(".example")


def test_progress_covers_the_board_and_invoices_are_on_ordered_shipments() -> None:
    progress = Counter(s.progress for s in SHIPMENTS)
    for step in PROGRESS:
        assert progress[step] >= 1, step
    assert progress["on_hold"] >= 1
    assert set(progress) <= {*PROGRESS, "on_hold"}
    for s in SHIPMENTS:
        if s.invoice_days is not None:
            assert s.from_order, s.ref
        if s.due_days is not None:
            assert s.invoice_days is not None
            assert s.due_days >= s.invoice_days


def test_dg_products_carry_un_numbers() -> None:
    dg = [p for p in PRODUCTS if p.is_dg]
    assert {p.attributes["imdg_class"] for p in dg} == {"3"}
    assert {p.attributes["un_number"] for p in dg} == {"UN1090", "UN1173"}


def test_carrier_prefixes_make_valid_container_numbers() -> None:
    for prefix in CARRIER_PREFIX.values():
        first_ten = f"{prefix}U123456"
        assert 0 <= container_check_digit(first_ten) <= 9


def _request(task: str) -> LLMRequest:
    return LLMRequest(task=task, model="m", system="", messages=(), max_tokens=10, timeout_s=5)


def test_demo_ai_answers_queued_then_standing_then_refuses() -> None:
    ai = DemoAI()
    ai.push("intake_classify", {"a": 1}, {"a": 2})
    ai.always("intake_classify", {"a": 0})
    assert [ai.respond(_request("intake_classify")) for _ in range(3)] == [
        {"a": 1},
        {"a": 2},
        {"a": 0},
    ]
    assert ai.respond(_request("name_equivalence"))["equivalent"] is False  # type: ignore[index]
    with pytest.raises(LookupError):
        ai.respond(_request("requirement_extract"))
    ai.push("requirement_extract", {"x": 1})
    ai.clear()
    with pytest.raises(LookupError):
        ai.respond(_request("requirement_extract"))


def test_canned_reader_outputs_validate() -> None:
    from app.ai.schemas.intake import IntakeClassification, RequirementExtraction

    IntakeClassification.model_validate(classification("rfq", "RFQ", ["quote"]))
    RequirementExtraction.model_validate(
        requirement(
            product="Cumin",
            quantity="25000",
            unit="KG",
            incoterm="CFR",
            place="Jebel Ali",
            country="AE",
            port_place="Jebel Ali",
            payment="30 days",
            payment_days=30,
            method="open_account",
            documents=[],
        )
    )


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 8, 28), (date(2026, 7, 1), date(2026, 9, 30), "Q3")),
        (date(2026, 12, 1), (date(2026, 10, 1), date(2026, 12, 31), "Q4")),
        (date(2027, 1, 5), (date(2027, 1, 1), date(2027, 3, 31), "Q1")),
    ],
)
def test_quarter(day: date, expected: tuple[date, date, str]) -> None:
    assert _quarter(day) == expected
