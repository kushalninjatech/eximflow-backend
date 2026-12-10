"""Billing value sets (ADR 0435). Each is mirrored by a CHECK constraint (migration 0570), never a
Postgres enum (ADR 0006)."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from app.core.ai_usage import Meter


class PlanInterval(StrEnum):
    MONTH = "month"
    YEAR = "year"


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"


class BillingProviderKey(StrEnum):
    """Who collects the money (ADR 0004: behind a port; `fake` until a provider is chosen)."""

    FAKE = "fake"
    STRIPE = "stripe"
    RAZORPAY = "razorpay"
    PADDLE = "paddle"


METER_PREFIX: Final = "meter:"
FEATURE_PREFIX: Final = "feature:"


class BillingEntitlementKey(StrEnum):
    """What a plan includes. `seats_included` and `meter:<m>` are quantities per month in
    `int_value` (NULL = unlimited / no allowance); `feature:<key>` members are flags in
    `bool_value`. One `meter:` member per `Meter` (a unit test compares the two), so a new meter
    fails loudly until it gets a key and the CHECK is widened by a migration."""

    SEATS_INCLUDED = "seats_included"
    METER_DOCUMENT_PAGES_READ = "meter:document_pages_read"
    METER_MESSAGES_ANALYSED = "meter:messages_analysed"
    METER_AI_DRAFTS = "meter:ai_drafts"
    METER_AUTONOMOUS_ACTIONS = "meter:autonomous_actions"
    METER_ASSISTANT_QUESTIONS = "meter:assistant_questions"
    METER_VOICE_MINUTES = "meter:voice_minutes"
    METER_AI_MANAGED_RECORDS = "meter:ai_managed_records"
    METER_EXTERNAL_AGENT_CALLS = "meter:external_agent_calls"
    METER_TRACKED_CONTAINERS = "meter:tracked_containers"
    # --- #707 early access plan: AI credits granted each month (ADR 0702), in `int_value`.
    MONTHLY_CREDIT_GRANT = "monthly_credit_grant"
    # --- end #707


def meter_entitlement(meter: Meter) -> BillingEntitlementKey:
    """The entitlement key holding a plan's monthly allowance on `meter`."""
    return BillingEntitlementKey(f"{METER_PREFIX}{meter.value}")


def is_feature(key: BillingEntitlementKey) -> bool:
    """Feature flags carry `bool_value`; every other key carries `int_value`."""
    return key.value.startswith(FEATURE_PREFIX)


# --- #707 early access plan
# The free plan every workspace is on during early access (not public, no trial, no price).
EARLY_ACCESS_PLAN: Final = "early_access"
# --- end #707
