"""Forward contracts, hermetic (ADR 0373): the gain or loss on a cancelled balance (sign and one
rounding per quote currency), the maturity timer's time, the request schemas, and the service's
validation codes before anything is written."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core import clock, copy
from app.core.constants import ActorType
from app.core.exceptions import UnprocessableError
from app.core.fx_constants import (
    CLOSED_FX_CONTRACT_STATUSES,
    OPEN_FX_CONTRACT_STATUSES,
    FxContractStatus,
    maturity_timer_key,
)
from app.core.numbering import DEFAULT_SERIES, render
from app.core.permissions import Permission
from app.core.subjects import SubjectType, spec_for
from app.core.tenancy import TenantContext
from app.schemas.fx_contract import FxContractCancel, FxContractCreate, FxContractUpdate
from app.services.fx_contract_service import (
    FxContractRepositories,
    FxContractService,
    cancellation_gain_loss,
    maturity_due_at,
)
from app.services.numbering_service import NumberingService
from app.services.timer_handlers import registry

# ---------------------------------------------------------------- gain or loss


def test_spot_above_the_forward_rate_is_a_loss() -> None:
    # The ticket's example: sold at 84.25, the market pays 85.10 today.
    loss = cancellation_gain_loss(Decimal("84.25"), Decimal("85.10"), Decimal("100000"), "INR")
    assert loss == Decimal("-85000.00")


def test_spot_below_the_forward_rate_is_a_gain() -> None:
    gain = cancellation_gain_loss(Decimal("84.25"), Decimal("83.75"), Decimal("100000"), "INR")
    assert gain == Decimal("50000.00")


def test_spot_equal_to_the_forward_rate_is_nothing() -> None:
    assert cancellation_gain_loss(Decimal("84.25"), Decimal("84.25"), Decimal("1"), "INR") == 0


@pytest.mark.parametrize(
    ("rate", "spot", "balance", "quote", "expected"),
    [
        # INR, 2 decimals: 0.123456 x 1,000.55 = 123.5239... -> 123.52
        ("84.123456", "84.000000", "1000.55", "INR", "123.52"),
        # Half up, away from zero, on both sides.
        ("1.000005", "1.000000", "1000", "USD", "0.01"),
        ("1.000000", "1.000005", "1000", "USD", "-0.01"),
        # JPY, no decimals: (150.5 - 149.25) x 1,000.50 = 1,250.625 -> 1,251
        ("150.500000", "149.250000", "1000.50", "JPY", "1251"),
        ("149.250000", "150.500000", "1000.50", "JPY", "-1251"),
        # KWD, 3 decimals: 0.001125 x 12,345.67 = 13.88887875 -> 13.889
        ("0.307125", "0.306000", "12345.67", "KWD", "13.889"),
        ("0.306000", "0.307125", "12345.67", "KWD", "-13.889"),
        # A JPY base sold for USD: (0.0067 - 0.00665) x 15,000,000 = 750
        ("0.006700", "0.006650", "15000000", "USD", "750.00"),
    ],
)
def test_gain_loss_rounds_once_to_the_quote_currency(
    rate: str, spot: str, balance: str, quote: str, expected: str
) -> None:
    result = cancellation_gain_loss(Decimal(rate), Decimal(spot), Decimal(balance), quote)
    assert result == Decimal(expected)
    assert str(result) == expected  # exactly the quote currency's minor units


def test_gain_loss_refuses_floats() -> None:
    with pytest.raises(TypeError):
        cancellation_gain_loss(84.25, Decimal("85.1"), Decimal(1), "INR")  # type: ignore[arg-type]


# ---------------------------------------------------------------- statuses, timer, series


def test_maturity_timer_fires_the_day_after_maturity_in_utc() -> None:
    assert maturity_due_at(date(2027, 3, 31)) == datetime(2027, 4, 1, tzinfo=UTC)
    assert maturity_due_at(date(2027, 12, 31)) == datetime(2028, 1, 1, tzinfo=UTC)
    contract_id = uuid.UUID(int=7)
    assert maturity_timer_key(contract_id) == f"fx_contract:{contract_id}:maturity"


def test_the_maturity_timer_has_a_handler() -> None:
    assert registry.get("fx_contract.maturity") is not None
    assert "fx_contract.maturity" in copy.TIMER_KIND_LABELS


def test_status_sets_and_labels() -> None:
    assert {s.value for s in FxContractStatus} == {
        "booked",
        "partly_utilised",
        "utilised",
        "rolled_over",
        "cancelled",
        "expired",
    }
    assert set(copy.FX_CONTRACT_STATUS_LABELS) == {s.value for s in FxContractStatus}
    assert not OPEN_FX_CONTRACT_STATUSES & CLOSED_FX_CONTRACT_STATUSES
    texts = [
        *copy.FX_CONTRACTS.values(),
        *copy.FX_CONTRACT_STATUS_LABELS.values(),
        *copy.FX_CONTRACT_EVENTS.values(),
    ]
    assert not [t for t in texts if "agent" in t.lower()]


def test_the_series_numbers_forwards_by_fiscal_year() -> None:
    template, _ = DEFAULT_SERIES["fx_contract"]
    assert render(template, 1, date(2026, 12, 3), 4) == "FWD/26-27/0001"
    assert render(template, 12, date(2026, 12, 3), 1) == "FWD/2026/0012"


def test_forwards_are_finance_records() -> None:
    spec = spec_for(SubjectType.FX_CONTRACT)
    assert (spec.read, spec.write) == (Permission.FINANCE_READ, Permission.FINANCE_WRITE)
    assert copy.SUBJECT_LABELS["fx_contract"] == "Forward contract"


# ---------------------------------------------------------------- schemas


def _create(**kw: Any) -> FxContractCreate:
    body: dict[str, Any] = {
        "bank_name": "Synthetic Bank",
        "base": "usd",
        "quote": "INR",
        "amount": "100000",
        "rate": "84.25",
        "maturity_date": "2027-03-31",
        **kw,
    }
    return FxContractCreate.model_validate(body)


def test_create_upper_cases_currencies_and_keeps_decimals() -> None:
    data = _create()
    assert (data.base, data.quote) == ("USD", "INR")
    assert data.amount == Decimal("100000")
    assert data.booked_on is None


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "0"},
        {"amount": "-1"},
        {"rate": "0"},
        {"rate": "-84.25"},
        {"amount": 100000.5},
        {"rate": "84.1234567"},
        {"amount": "1.12345"},
        {"bank_name": ""},
        {"status": "booked"},
        {"ref": "A", "bank_ref": "B"},
    ],
)
def test_create_refuses(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _create(**change)


def test_update_takes_only_notes_and_bank_fields() -> None:
    assert FxContractUpdate.model_validate({"notes": "x"}).model_fields_set == {"notes"}
    for field in ("amount", "rate", "base", "maturity_date", "status", "gain_loss"):
        with pytest.raises(ValidationError):
            FxContractUpdate.model_validate({field: "1"})


def test_cancel_needs_a_reason_and_a_positive_spot_rate() -> None:
    ok = FxContractCancel.model_validate({"reason": "Order cancelled", "spot_rate": "85.10"})
    assert ok.cancelled_on is None
    for body in ({"spot_rate": "85"}, {"reason": "x"}, {"reason": " ", "spot_rate": "85"}):
        with pytest.raises(ValidationError):
            FxContractCancel.model_validate(body)
    with pytest.raises(ValidationError):
        FxContractCancel.model_validate({"reason": "x", "spot_rate": "0"})


# ---------------------------------------------------------------- service validation


class _Unused:
    """Every repository call fails the test: validation must answer before any write."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected call: {name}")


def _service() -> FxContractService:
    unused = cast(Any, _Unused())
    return FxContractService(
        TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM),
        FxContractRepositories(contracts=unused, timers=unused, audit=unused, events=unused),
        cast(NumberingService, unused),
    )


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"maturity_date": "2026-11-30", "booked_on": "2026-12-01"}, "fx_contract_dates"),
        ({"maturity_date": "2026-11-30"}, "fx_contract_dates"),  # booked today (frozen)
        ({"base": "INR"}, "fx_contract_currencies"),
        ({"base": "US"}, "fx_contract_currencies"),
        ({"base": "ZZZ"}, "fx_contract_currencies"),
        ({"quote": "XAU"}, "fx_contract_currencies"),
        ({"base": "JPY", "quote": "USD", "amount": "10.5"}, "amount_precision"),
        ({"base": "KWD", "amount": "10.1234"}, "amount_precision"),
    ],
)
async def test_service_validation_codes(change: dict[str, Any], code: str) -> None:
    with (
        clock.frozen_at(datetime(2026, 12, 1, 10, 0, tzinfo=UTC)),
        pytest.raises(UnprocessableError) as raised,
    ):
        await _service().create(_create(**change))
    assert raised.value.details == {"code": code}
    assert raised.value.http_status == 422
