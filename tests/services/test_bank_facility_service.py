"""Bank facilities, the pure rules (ADR 0391): availability and utilisation, the due date from
the tenor, when the due timer fires, days to due, the pack's names for the kinds and the schemas'
input rules. Hermetic: no database. Synthetic data."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.money_constants import FacilityKind
from app.packs.base import GENERIC_FACILITY_LABELS
from app.packs.registry import get_pack
from app.schemas.bank_facility import BankFacilityCreate, BankFacilityUpdate, DrawdownCreate
from app.services.bank_facility_service import (
    days_to_due,
    default_due_on,
    facility_figures,
    timer_due_at,
)

D = Decimal


# ---------------------------------------------------------------- availability


def test_nothing_drawn_leaves_the_whole_limit_available() -> None:
    f = facility_figures(D("500000"), [])
    assert (f.drawn, f.available, f.utilised_pct) == (D(0), D("500000"), D("0.00"))


def test_drawn_is_the_sum_of_open_amounts() -> None:
    f = facility_figures(D("500000"), [D("120000"), D("30000.50")])
    assert f.drawn == D("150000.50")
    assert f.available == D("349999.50")
    assert f.utilised_pct == D("30.00")


def test_utilisation_matches_the_ticket_example() -> None:
    assert facility_figures(D("500000"), [D("120000")]).utilised_pct == D("24.00")


@pytest.mark.parametrize(
    ("limit", "drawn", "pct"),
    [
        ("3", "1", "33.33"),
        ("3", "2", "66.67"),  # half up
        ("8", "1", "12.50"),
        ("100000", "0.0049", "0.00"),
        ("100000", "0.005", "0.00"),
        ("1000", "0.05", "0.01"),
    ],
)
def test_utilisation_is_rounded_half_up_to_two_decimals(limit: str, drawn: str, pct: str) -> None:
    assert facility_figures(D(limit), [D(drawn)]).utilised_pct == D(pct)


def test_an_excess_shows_zero_available_and_utilisation_above_a_hundred() -> None:
    f = facility_figures(D("100000"), [D("100000"), D("10000")])
    assert (f.drawn, f.available, f.utilised_pct) == (D("110000"), D(0), D("110.00"))


def test_a_full_line_has_nothing_available() -> None:
    f = facility_figures(D("100000"), [D("60000"), D("40000")])
    assert (f.available, f.utilised_pct) == (D(0), D("100.00"))


def test_a_zero_limit_reads_as_unused_rather_than_dividing() -> None:
    assert facility_figures(D(0), [D("1")]).utilised_pct == D("0.00")


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("drawn_on", "tenor", "due"),
    [
        (date(2026, 12, 3), 180, date(2027, 6, 1)),  # the ticket's example
        (date(2026, 12, 31), 1, date(2027, 1, 1)),
        (date(2028, 2, 28), 1, date(2028, 2, 29)),  # leap day
        (date(2026, 12, 3), None, None),
        (date(2026, 12, 3), 0, None),
    ],
)
def test_due_on_defaults_from_the_tenor(
    drawn_on: date, tenor: int | None, due: date | None
) -> None:
    assert default_due_on(drawn_on, tenor) == due


def test_the_due_timer_fires_at_local_midnight_after_the_due_date() -> None:
    kolkata = timer_due_at(date(2027, 6, 1), ZoneInfo("Asia/Kolkata"))
    assert kolkata == datetime(2027, 6, 1, 18, 30, tzinfo=UTC)  # 00:00 on 2 June in IST
    utc = timer_due_at(date(2027, 6, 1), ZoneInfo("UTC"))
    assert utc == datetime(2027, 6, 2, 0, 0, tzinfo=UTC)
    la = timer_due_at(date(2027, 6, 1), ZoneInfo("America/Los_Angeles"))
    assert la == datetime(2027, 6, 2, 7, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("due", "status", "today", "expected"),
    [
        (date(2027, 6, 1), "outstanding", date(2026, 12, 3), 180),
        (date(2027, 6, 1), "outstanding", date(2027, 6, 1), 0),
        (date(2027, 6, 1), "overdue", date(2027, 6, 4), -3),
        (date(2027, 6, 1), "repaid", date(2026, 12, 3), None),
        (None, "outstanding", date(2026, 12, 3), None),
    ],
)
def test_days_to_due(due: date | None, status: str, today: date, expected: int | None) -> None:
    assert days_to_due(due, status, today) == expected


# ---------------------------------------------------------------- the pack's names


def test_india_names_the_kinds_locally() -> None:
    pack = get_pack("IN")
    assert pack.facility_label("pre_shipment") == "Packing credit"
    assert pack.facility_label("pre_shipment_fc") == "PCFC"


@pytest.mark.parametrize("country", ["US", "DE", "AE", "SG", "ZZ", None])
def test_other_countries_use_the_generic_english_labels(country: str | None) -> None:
    pack = get_pack(country)
    assert pack.facility_label("pre_shipment") == "Pre-shipment credit"
    assert pack.facility_label("pre_shipment_fc") == "Pre-shipment credit (foreign currency)"


def test_every_kind_has_a_generic_and_an_indian_label() -> None:
    kinds = {k.value for k in FacilityKind}
    assert set(GENERIC_FACILITY_LABELS) == kinds
    assert {k for k, _ in get_pack("IN").facility_labels} == kinds
    assert {k for k, _ in get_pack("_global").facility_labels} == kinds


def test_an_unknown_kind_reads_as_itself() -> None:
    assert get_pack("IN").facility_label("mystery") == "mystery"


# ---------------------------------------------------------------- schemas


def _create(**kw: object) -> dict[str, object]:
    return {
        "bank_id": "7b4f7f0c-6a4e-4d34-9a43-0f0f0f0f0f0f",
        "kind": "pre_shipment_fc",
        "name": "PCFC - USD",
        "currency": "usd",
        "limit_amount": "500000",
        **kw,
    }


def test_create_normalises_the_currency_and_keeps_money_exact() -> None:
    f = BankFacilityCreate.model_validate(_create(tenor_days=180, interest_rate_pct="7.25"))
    assert f.currency == "USD"
    assert f.limit_amount == D("500000")
    assert f.interest_rate_pct == D("7.25")


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "packing_credit"},  # the India name is the frontend's to map, not ours
        {"limit_amount": "0"},
        {"limit_amount": "-5"},
        {"limit_amount": "1.23456"},
        {"tenor_days": 0},
        {"interest_rate_pct": "100.5"},
        {"interest_rate_pct": "-1"},
        {"name": "   "},
        {"unknown_field": 1},
    ],
)
def test_create_refuses_bad_input(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        BankFacilityCreate.model_validate(_create(**overrides))


def test_money_is_never_a_float() -> None:
    with pytest.raises(ValidationError):
        BankFacilityCreate.model_validate(_create(limit_amount=500000.5))


def test_update_can_clear_optional_fields_but_not_required_ones() -> None:
    cleared = BankFacilityUpdate.model_validate({"tenor_days": None, "notes": None})
    assert cleared.model_fields_set == {"tenor_days", "notes"}
    for name in ("bank_id", "name", "currency", "limit_amount"):
        with pytest.raises(ValidationError):
            BankFacilityUpdate.model_validate({name: None})


def test_update_never_changes_the_kind() -> None:
    with pytest.raises(ValidationError):
        BankFacilityUpdate.model_validate({"kind": "overdraft"})


def test_a_drawdown_currency_is_upper_cased_and_blank_means_unsent() -> None:
    assert (
        DrawdownCreate.model_validate(
            {"amount": "10", "drawn_on": "2026-12-03", "currency": "eur"}
        ).currency
        == "EUR"
    )
    blank = DrawdownCreate.model_validate(
        {"amount": "10", "drawn_on": "2026-12-03", "currency": " "}
    )
    assert blank.currency is None
    assert blank.allow_excess is False
