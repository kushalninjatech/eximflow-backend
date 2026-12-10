"""Billing value sets (ADR 0435): the entitlement keys cover every AI meter, and the frozen copies
in migration 0570 match the StrEnums the models CHECK against."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from app.core.ai_usage import Meter
from app.core.billing_constants import (
    FEATURE_PREFIX,
    METER_PREFIX,
    BillingEntitlementKey,
    BillingProviderKey,
    PlanInterval,
    SubscriptionStatus,
    is_feature,
    meter_entitlement,
)

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "0570_billing.py"


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0570", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ac4_entitlement_keys_cover_every_meter() -> None:
    meter_keys = {k.value for k in BillingEntitlementKey if k.value.startswith(METER_PREFIX)}
    assert meter_keys == {f"{METER_PREFIX}{m.value}" for m in Meter}
    assert len(meter_keys) == 9
    other = {k.value for k in BillingEntitlementKey} - meter_keys
    # Seats, and feature flags when they come; nothing else.
    assert {k for k in other if not k.startswith(FEATURE_PREFIX)} == {
        "seats_included",
        "monthly_credit_grant",  # #707: AI credits per month (migration 0705)
    }


@pytest.mark.parametrize("meter", list(Meter))
def test_meter_entitlement_maps_each_meter(meter: Meter) -> None:
    key = meter_entitlement(meter)
    assert key.value == f"meter:{meter.value}"
    assert not is_feature(key)


def test_seats_are_a_quantity_not_a_flag() -> None:
    assert not is_feature(BillingEntitlementKey.SEATS_INCLUDED)


def test_value_sets_match_the_contract() -> None:
    assert {v.value for v in PlanInterval} == {"month", "year"}
    assert {v.value for v in SubscriptionStatus} == {"trialing", "active", "past_due", "cancelled"}
    assert {v.value for v in BillingProviderKey} == {"fake", "stripe", "razorpay", "paddle"}


def test_migration_frozen_copies_match_the_enums() -> None:
    m = _migration()
    assert m.revision == "0570"
    assert tuple(m.INTERVALS) == tuple(v.value for v in PlanInterval)
    assert tuple(m.STATUSES) == tuple(v.value for v in SubscriptionStatus)
    assert tuple(m.PROVIDERS) == tuple(v.value for v in BillingProviderKey)
    # #707: migration 0705 adds `monthly_credit_grant` after 0570.
    assert (*m.ENTITLEMENT_KEYS, "monthly_credit_grant") == tuple(
        v.value for v in BillingEntitlementKey
    )


def test_migration_seed_is_valid_for_the_enums() -> None:
    m = _migration()
    codes = {p[0] for p in m.PLANS}
    assert codes == {"starter", "growth", "scale"}
    assert {p[3] for p in m.PLANS} == {PlanInterval.MONTH.value}
    assert {(code, currency) for code, currency, *_ in m.PRICES} == {
        (c, cur) for c in codes for cur in ("USD", "INR")
    }
    for code in codes:
        keys = {key for plan, key, _ in m.ENTITLEMENTS if plan == code}
        assert keys == {k.value for k in BillingEntitlementKey if not is_feature(k)} - {
            "monthly_credit_grant"  # #707: the Early access plan's key (migration 0705)
        }


def test_seed_rows_are_marked_placeholder() -> None:
    m = _migration()
    seed_rows = [
        line for line in MIGRATION.read_text().splitlines() if line.strip().startswith('("')
    ]
    assert len(seed_rows) == len(m.PLANS) + len(m.PRICES) + len(m.ENTITLEMENTS) == 39
    assert all(line.endswith("),  # placeholder: owner sets real prices") for line in seed_rows)
