"""Every display string the API returns lives here, so wording is reviewable in one place.

Product voice (see the prototype's wording rules): never "agent"; say "AI",
"Suggested by AI", or the automation's job name. Verb-first actions.
Keys are stable; values are English and will move to i18n catalogues.
"""

from __future__ import annotations

from typing import Final

AUTOMATION_NAMES: Final[dict[str, str]] = {
    "smart_inbox": "Smart inbox",
    "document_reading": "Document reading",
    "document_check": "Document check",
    "document_drafting": "Document drafting",
    "follow_ups": "Follow-ups",
    "freight_quotes": "Freight quotes",
    "live_tracking": "Live tracking",
    "collections": "Collections",
}

LABELS: Final[dict[str, str]] = {
    "suggested_by_ai": "Suggested by AI",
    "read_by_ai": "Read by AI",
    "ai_analysis": "AI analysis",
    "not_stated": "Not stated",
    "sent_for_you": "Sent for you",
}

HEALTH: Final[dict[str, str]] = {
    "ok": "All systems working",
    "degraded": "Some systems are not responding",
}

REFERENCE: Final[dict[str, str]] = {
    "port_not_found": "We couldn't find a port with that UN/LOCODE.",
    "bad_cursor": "This page link is no longer valid. Reload the list.",
}


STAGE_LABELS: Final[dict[str, str]] = {
    "planning": "Planning",
    "booking": "Booking",
    "docs": "Documents",
    "customs": "Customs",
    "at_sea": "At sea",
    "arrived": "Arrived",
    "payment": "Payment",
    "closed": "Closed",
    "on_hold": "On hold",
    "cancelled": "Cancelled",
}

RISK_LABELS: Final[dict[str, str]] = {
    "blocking": "Blocking",
    "watch": "Watch",
    "on_track": "On track",
}

CUTOFF_LABELS: Final[dict[str, str]] = {
    "si": "SI cut-off",
    "vgm": "VGM cut-off",
    "dg": "DG cut-off",
    "cy": "Gate-in cut-off",
    "doc": "Documents cut-off",
}

MILESTONE_LABELS: Final[dict[str, str]] = {
    "CARGO_READY": "Cargo ready",
    "EMPTY_PICKUP": "Empty container picked up",
    "STUFFED": "Container stuffed",
    "SI_SUBMITTED": "Shipping instructions sent",
    "VGM_SUBMITTED": "VGM submitted",
    "DG_SUBMITTED": "DG declaration submitted",
    "DOCS_SUBMITTED": "Documents submitted",
    "GATE_IN": "Gated in at port",
    "CUSTOMS_CLEARED": "Cleared by customs",
    "LOADED": "Loaded on vessel",
    "SAILED": "Sailed",
    "TRANSHIPMENT": "Transhipment",
    "ARRIVED": "Arrived",
    "DISCHARGED": "Discharged",
    "IMPORT_CLEARED": "Cleared for import",
    "DELIVERED": "Delivered",
    "DOCS_TO_BANK": "Documents sent to bank",
    "PAYMENT_RECEIVED": "Payment received",
}

CALENDAR_LABELS: Final[dict[str, str]] = {
    "sailing": "Sails",
    "arrival": "Arrives",
    "task_due": "Task due",
}

# Activity lines for shipment domain events, keyed by event type.
SHIPMENT_EVENTS: Final[dict[str, str]] = {
    "shipment.created": "Shipment created",
    "shipment.updated": "Shipment details updated",
    "shipment.stage_changed": "Stage changed",
    "shipment.line_added": "Cargo line added",
    "shipment.line_updated": "Cargo line updated",
    "shipment.line_removed": "Cargo line removed",
    "shipment.booking_recorded": "Booking added",
    "shipment.booking_confirmed": "Booking confirmed",
    "shipment.booking_updated": "Booking updated",
    "shipment.cutoff_changed": "Cut-off changed",
    "shipment.milestone_recorded": "Milestone recorded",
    "shipment.container_added": "Container added",
    "shipment.container_updated": "Container updated",
    "shipment.container_content_added": "Cargo packed into a container",
    "shipment.task_added": "Task added",
    "shipment.task_updated": "Task updated",
    "shipment.risk_changed": "Risk changed",
    "shipment.risk_signals_updated": "Checks and payments updated",
    "shipment.cutoff_reminder": "Cut-off reminder",
}

SHIPMENT: Final[dict[str, str]] = {
    "not_found": "Shipment not found.",
    "line_not_found": "Cargo line not found.",
    "booking_not_found": "Booking not found.",
    "container_not_found": "Container not found.",
    "task_not_found": "Task not found.",
    "party_not_found": "We couldn't find that party in your workspace.",
    "product_not_found": "We couldn't find that product in your workspace.",
    "user_not_found": "That person isn't a member of your workspace.",
    "reason_required": "Give a reason for putting this shipment on hold or cancelling it.",
    "closed": "This shipment is closed or cancelled and can't be changed.",
    "currency_mismatch": "All cargo lines on a shipment must use the same currency.",
    "container_check_digit": "That container number's check digit is wrong (ISO 6346).",
    "line_has_contents": "This cargo line is packed in a container. Remove it from the container first.",
    "booking_cancelled": "This booking is cancelled or rejected and can't be confirmed.",
    "window_too_long": "Pick a window of at most 180 days.",
    "window_order": "The end of the window must be after its start.",
    "bad_week": "Give the week as YYYY-Www, like 2026-W49.",
    "view_not_found": "Saved view not found.",
    "team_view_permission": "Only workspace admins can change team views.",
    "group_customer_unknown": "Unknown customer",
}

RISK_REASONS: Final[dict[str, str]] = {
    "blocking_discrepancies": "{count} blocking document mismatch(es) open",
    "payment_overdue": "Payment is overdue",
    "cutoff_passed": "{label} passed without being done",
    "cutoff_imminent": "{label} in {hours} h",
    "cutoff_soon": "{label} in {hours} h",
    "no_booking_near_etd": "No confirmed booking and ETD is in {days} day(s)",
    "no_booking_etd_passed": "No confirmed booking and the planned ETD has passed",
    "overdue_tasks": "{count} overdue task(s)",
}

REMINDERS: Final[dict[str, str]] = {
    "task_title": "{label} for {ref} in {hours} h",
    "task_detail": "{label} is at {at} UTC. Make sure it is done in time.",
}


def illegal_transition(from_stage: str, to_stage: str) -> str:
    return (
        f"A shipment can't move from {STAGE_LABELS.get(from_stage, from_stage)}"
        f" to {STAGE_LABELS.get(to_stage, to_stage)}."
    )


_REQUIREMENT_LABELS: Final[dict[str, str]] = {
    "cargo_lines": "at least one cargo line",
    "confirmed_booking": "a confirmed booking",
    "reason": "a reason",
}


def requirement_label(code: str) -> str:
    if code.startswith("milestone:"):
        milestone = code.split(":", 1)[1]
        return f'the milestone "{MILESTONE_LABELS.get(milestone, milestone)}"'
    return _REQUIREMENT_LABELS.get(code, code)


def guard_failed(from_stage: str, to_stage: str, missing: tuple[str, ...]) -> str:
    needs = ", ".join(requirement_label(m) for m in missing)
    return f"To move to {STAGE_LABELS.get(to_stage, to_stage)} this shipment needs {needs}."


def all_strings() -> list[str]:
    return [
        *AUTOMATION_NAMES.values(),
        *LABELS.values(),
        *HEALTH.values(),
        *REFERENCE.values(),
        *STAGE_LABELS.values(),
        *RISK_LABELS.values(),
        *CUTOFF_LABELS.values(),
        *MILESTONE_LABELS.values(),
        *CALENDAR_LABELS.values(),
        *SHIPMENT_EVENTS.values(),
        *SHIPMENT.values(),
        *RISK_REASONS.values(),
        *REMINDERS.values(),
        *_REQUIREMENT_LABELS.values(),
    ]
