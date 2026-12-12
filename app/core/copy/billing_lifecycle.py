"""#187 billing lifecycle: the workspace subscription's state machine (ADR 0435)."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import TIMER_KIND_LABELS

BILLING_LIFECYCLE: Final[dict[str, str]] = {
    "transition_invalid": "The subscription is {status}, so it can't be {action} now.",
    "transition_invalid_none": "This workspace has no subscription yet, so it can't be {action}.",
    "plan_not_found": "We couldn't find the plan {plan}.",
    "price_missing": "The plan {plan} has no price in {currency} yet.",
    "period_invalid": "A billing period ends after it starts, both with a time zone.",
    "audit_summary": "Subscription {transition}: {plan} ({status})",
    # Past participles for "can't be {action}".
    "action_start_trial": "started on a trial",
    "action_activate": "activated",
    "action_renew": "renewed",
    "action_payment_failed": "marked as payment failed",
    "action_payment_succeeded": "marked as paid",
    "action_cancel_at_period_end": "set to cancel at the period end",
    "action_cancel_now": "cancelled",
    "action_trial_end": "moved on from its trial",
    "action_grace_end": "ended after its grace days",
    "action_period_end": "ended at its period end",
    "action_change_plan": "moved to another plan",
    "action_reactivate": "reactivated",
    "action_start_early_access": "put on Early access",
    "action_record_early_access_period": "given an Early access month",
}

TIMER_KIND_LABELS.update(
    {
        "billing.trial_end": "a subscription trial ending",
        "billing.period_end": "a subscription period ending",
        "billing.grace_end": "a past-due subscription's grace days ending",
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
