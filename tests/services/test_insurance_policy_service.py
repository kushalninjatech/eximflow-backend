"""Insurance policies, hermetic (ADR 0354): the computed status (boundaries, tenant time zone),
the request schemas, and the service's validation codes before anything is written."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core import clock, copy
from app.core.constants import ActorType
from app.core.exceptions import UnprocessableError
from app.core.insurance_constants import PolicyKind, PolicyStatus, compute_status
from app.core.tenancy import TenantContext
from app.models.insurance import InsurancePolicy
from app.repositories.insurance import InsurancePolicyRepository, PolicyUsage
from app.schemas.insurance import (
    InsurancePolicyCreate,
    InsurancePolicyUpdate,
    MarineTerms,
    Money,
)
from app.services.insurance_policy_service import (
    InsurancePolicyService,
    InsuranceRepositories,
)

# ---------------------------------------------------------------- AC4: computed status

FROM, TO = date(2026, 4, 1), date(2027, 3, 31)


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 3, 31), PolicyStatus.UPCOMING),
        (date(2026, 4, 1), PolicyStatus.ACTIVE),
        (date(2026, 12, 1), PolicyStatus.ACTIVE),
        # 31 days to go is still active; 30 days to go is expiring (the boundary).
        (date(2027, 2, 28), PolicyStatus.ACTIVE),
        (date(2027, 3, 1), PolicyStatus.EXPIRING),
        (date(2027, 3, 30), PolicyStatus.EXPIRING),
        (date(2027, 3, 31), PolicyStatus.EXPIRING),
        (date(2027, 4, 1), PolicyStatus.EXPIRED),
    ],
)
def test_ac4_computed_status(today: date, expected: PolicyStatus) -> None:
    assert compute_status(today, FROM, TO) is expected


def test_ac4_a_policy_starting_inside_the_window_is_upcoming_before_it_starts() -> None:
    # Starts in 10 days and ends in 20: upcoming wins over expiring until it starts.
    assert compute_status(date(2026, 1, 1), date(2026, 1, 11), date(2026, 1, 21)) is (
        PolicyStatus.UPCOMING
    )
    assert compute_status(date(2026, 1, 11), date(2026, 1, 11), date(2026, 1, 21)) is (
        PolicyStatus.EXPIRING
    )


class _Policies:
    """Just what `get` needs: one policy, no usage, no limits."""

    def __init__(self, policy: InsurancePolicy) -> None:
        self.policy = policy

    async def get_one(self, policy_id: uuid.UUID, *, lock: bool = False) -> InsurancePolicy:
        return self.policy

    async def usage(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, PolicyUsage]:
        return {i: PolicyUsage() for i in ids}

    async def limits(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Any]]:
        return {}


class _Tenants:
    def __init__(self, zone: str) -> None:
        self.zone = zone

    async def get(self, tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(timezone=self.zone)


class _Unused:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected call: {name}")


def _ctx() -> TenantContext:
    return TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)


def _stored(valid_from: date, valid_to: date) -> InsurancePolicy:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return InsurancePolicy(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        kind="marine_open",
        policy_no="MOC-1",
        insurer_name="Synthetic Marine Insurance",
        currency="USD",
        valid_from=valid_from,
        valid_to=valid_to,
        marine=_marine().model_dump(mode="json"),
        version=1,
        created_at=now,
        updated_at=now,
    )


def _reading(policy: InsurancePolicy, zone: str) -> InsurancePolicyService:
    unused = cast(Any, _Unused())
    return InsurancePolicyService(
        _ctx(),
        InsuranceRepositories(
            policies=cast(InsurancePolicyRepository, _Policies(policy)),
            tenants=cast(Any, _Tenants(zone)),
            audit=unused,
            events=unused,
        ),
    )


@pytest.mark.parametrize(
    ("zone", "expected"),
    [
        # 2026-12-31 23:30 UTC is already 2027-01-01 in Auckland: the policy starting then is
        # active there and upcoming in UTC and New York.
        ("Pacific/Auckland", PolicyStatus.ACTIVE),
        ("UTC", PolicyStatus.UPCOMING),
        ("America/New_York", PolicyStatus.UPCOMING),
        ("Not/AZone", PolicyStatus.UPCOMING),
    ],
)
async def test_ac4_status_uses_the_tenants_time_zone(zone: str, expected: PolicyStatus) -> None:
    policy = _stored(date(2027, 1, 1), date(2028, 1, 1))
    with clock.frozen_at(datetime(2026, 12, 31, 23, 30, tzinfo=UTC)):
        read = await _reading(policy, zone).get(policy.id)
    assert read.status is expected
    assert read.declared_total == Money(amount=Decimal(0), currency="USD")
    assert (read.declarations_count, read.open_claims_count) == (0, 0)


# ---------------------------------------------------------------- schemas


def _marine(**kw: Any) -> MarineTerms:
    body: dict[str, Any] = {
        "clauses": ["icc_a", "war", "strikes"],
        "modes": ["sea"],
        "per_shipment_limit": {"amount": "500000.00", "currency": "USD"},
        "annual_limit": {"amount": "10000000.00", "currency": "USD"},
        "rate_pct": "0.0750",
        "min_premium": {"amount": "25.00", "currency": "USD"},
        "deductible": {"kind": "percent", "amount": None, "percent": "0.5"},
        "declare_within_days": 0,
        "notice_days": 3,
        **kw,
    }
    return MarineTerms.model_validate(body)


def _create(**kw: Any) -> InsurancePolicyCreate:
    body: dict[str, Any] = {
        "kind": "marine_open",
        "policy_no": "MOC-2026-001",
        "insurer_name": "Synthetic Marine Insurance",
        "currency": "usd",
        "valid_from": "2026-04-01",
        "valid_to": "2027-03-31",
        "marine": _marine().model_dump(mode="json"),
        **kw,
    }
    return InsurancePolicyCreate.model_validate(body)


def test_marine_terms_default_the_uplift_and_serialise_exactly() -> None:
    terms = _marine()
    dumped = terms.model_dump(mode="json")
    assert terms.uplift_pct == Decimal(10)
    assert dumped["uplift_pct"] == "10.0000"
    assert dumped["rate_pct"] == "0.0750"
    assert dumped["per_shipment_limit"] == {"amount": "500000.00", "currency": "USD"}
    assert dumped["deductible"] == {"kind": "percent", "amount": None, "percent": "0.5000"}


def test_money_is_written_at_the_currencys_minor_unit() -> None:
    assert Money(amount=Decimal("5"), currency="JPY").model_dump(mode="json")["amount"] == "5"
    assert Money(amount=Decimal("5"), currency="KWD").model_dump(mode="json")["amount"] == "5.000"


@pytest.mark.parametrize(
    "change",
    [
        {"clauses": []},
        {"clauses": ["icc_a", "icc_a"]},
        {"clauses": ["icc_z"]},
        {"modes": []},
        {"modes": ["teleport"]},
        {"per_shipment_limit": {"amount": "0", "currency": "USD"}},
        {"per_shipment_limit": {"amount": 5.5, "currency": "USD"}},
        {"annual_limit": {"amount": "-1", "currency": "USD"}},
        {"rate_pct": "100.0001"},
        {"rate_pct": "-0.1"},
        {"rate_pct": "0.00001"},
        {"uplift_pct": "101"},
        {"declare_within_days": -1},
        {"notice_days": -1},
        {"deductible": {"kind": "amount", "amount": None, "percent": None}},
        {"deductible": {"kind": "amount", "amount": "5", "percent": "1"}},
        {"deductible": {"kind": "percent", "amount": "5", "percent": "1"}},
        {"deductible": {"kind": "percent", "amount": None, "percent": "101"}},
        {"surprise": 1},
    ],
)
def test_marine_terms_refuse(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _marine(**change)


@pytest.mark.parametrize("pct", ["0", "0.99", "100.0001", "-5"])
def test_credit_insured_percentage_runs_from_one_to_one_hundred(pct: str) -> None:
    with pytest.raises(ValidationError):
        _create(
            kind="credit",
            marine=None,
            credit={
                "insured_pct": pct,
                "max_credit_days": 90,
                "notification_days": 30,
                "waiting_days": 60,
            },
        )


def test_credit_terms_refuse_two_limits_for_one_buyer_and_zero_credit_days() -> None:
    buyer = str(uuid.uuid4())
    limit = {"party_id": buyer, "limit": {"amount": "1", "currency": "USD"}}
    base: dict[str, Any] = {
        "insured_pct": "90",
        "max_credit_days": 90,
        "notification_days": 30,
        "waiting_days": 60,
    }
    with pytest.raises(ValidationError):
        _create(kind="credit", marine=None, credit={**base, "buyer_limits": [limit, limit]})
    with pytest.raises(ValidationError):
        _create(kind="credit", marine=None, credit={**base, "max_credit_days": 0})


def test_create_upper_cases_the_currency_and_defaults_a_buyer_limit_to_pending() -> None:
    data = _create(
        kind="credit",
        marine=None,
        credit={
            "insured_pct": "90",
            "max_credit_days": 90,
            "notification_days": 30,
            "waiting_days": 60,
            "buyer_limits": [
                {
                    "party_id": str(uuid.uuid4()),
                    "limit": {"amount": "1", "currency": "USD"},
                }
            ],
        },
    )
    assert data.currency == "USD"
    assert data.credit is not None
    assert data.credit.buyer_limits[0].status.value == "pending"


def test_update_cant_change_the_kind_or_blank_a_required_field() -> None:
    assert InsurancePolicyUpdate.model_validate({"notes": "x"}).model_fields_set == {"notes"}
    with pytest.raises(ValidationError):
        InsurancePolicyUpdate.model_validate({"kind": "credit"})
    for field in ("policy_no", "insurer_name", "currency", "valid_from", "valid_to"):
        with pytest.raises(ValidationError):
            InsurancePolicyUpdate.model_validate({field: None})


# ---------------------------------------------------------------- AC2: service validation


def _service() -> InsurancePolicyService:
    unused = cast(Any, _Unused())
    return InsurancePolicyService(
        _ctx(),
        InsuranceRepositories(policies=unused, tenants=unused, audit=unused, events=unused),
    )


_CREDIT: dict[str, Any] = {
    "insured_pct": "90",
    "max_credit_days": 90,
    "notification_days": 30,
    "waiting_days": 60,
}
_USD = {"amount": "1000.00", "currency": "USD"}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"marine": None}, "policy_terms_mismatch"),
        ({"kind": "marine_single", "marine": None}, "policy_terms_mismatch"),
        ({"kind": "credit", "marine": None}, "policy_terms_mismatch"),
        ({"kind": "credit", "credit": _CREDIT}, "policy_terms_mismatch"),
        ({"credit": _CREDIT}, "policy_terms_mismatch"),
        ({"currency": "EUR"}, "policy_currency_mismatch"),
        (
            {
                "kind": "credit",
                "marine": None,
                "credit": {**_CREDIT, "discretionary_limit": {**_USD, "currency": "EUR"}},
            },
            "policy_currency_mismatch",
        ),
        (
            {
                "kind": "credit",
                "marine": None,
                "credit": {
                    **_CREDIT,
                    "buyer_limits": [
                        {"party_id": str(uuid.uuid4()), "limit": {**_USD, "currency": "GBP"}}
                    ],
                },
            },
            "policy_currency_mismatch",
        ),
        ({"currency": "ZZZ"}, "policy_currency_invalid"),
        ({"currency": "XAU"}, "policy_currency_invalid"),
        ({"valid_to": "2026-03-31"}, "policy_dates"),
        ({"currency": "JPY", "marine": None}, "policy_terms_mismatch"),
        (
            {
                "marine": {
                    **_marine().model_dump(mode="json"),
                    "min_premium": {"amount": "25.005", "currency": "USD"},
                }
            },
            "amount_precision",
        ),
        (
            {
                "marine": {
                    **_marine().model_dump(mode="json"),
                    "deductible": {"kind": "amount", "amount": "1.005", "percent": None},
                }
            },
            "amount_precision",
        ),
        ({"insurer_name": None}, "insurer_required"),
    ],
)
async def test_ac2_terms_and_currency_validation(change: dict[str, Any], code: str) -> None:
    with pytest.raises(UnprocessableError) as raised:
        await _service().create(_create(**change))
    assert raised.value.details == {"code": code}
    assert raised.value.http_status == 422
    assert raised.value.message == copy.INSURANCE_POLICIES[code].format(
        currency=change.get("currency", "USD").upper()
    )


def test_ac2_every_error_code_has_copy_without_the_word_agent() -> None:
    for text in (*copy.INSURANCE_POLICIES.values(), *copy.INSURANCE_POLICY_EVENTS.values()):
        assert "agent" not in text.lower()
    assert copy.SUBJECT_LABELS["insurance_policy"] == "Insurance policy"


def test_policy_kinds_match_the_table_check() -> None:
    assert {k.value for k in PolicyKind} == {"marine_open", "marine_single", "credit"}
