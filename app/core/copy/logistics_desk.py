"""#81 logistics desk (ADR 0456 "Desks: items, candidates and handoffs")

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

# Open item titles; `{at}` is a time in the port's own zone ("Fri 12 Dec 14:00 (Nhava Sheva)").
DESK_LOGISTICS_ITEMS: Final[dict[str, str]] = {
    "no_booking_near_etd": "No booking yet; ETD {at}",
    "booking_window": "No booking yet; book from {at} (10 days before ETD)",
    "booking_unconfirmed": "Booking not confirmed by the carrier yet",
    "booking_confirmation_to_apply": "Booking confirmation differs from the shipment",
    "si_cutoff": "SI cut-off {at}; SI not sent",
    "vgm_cutoff": "VGM cut-off {at}; VGM not declared",
    "docs_cutoff": "Documents cut-off {at}; {count} required documents open",
    "gate_in_cutoff": "Gate-in cut-off {at}; container not gated in",
    "cargo_ready_unknown": "Cargo-ready date not known",
    "cargo_ready_late": "Cargo ready {ready}, after the cut-off {at}",
    "tracking_alert_open": "Tracking alert open",
    "exception_open": "Shipment exception open: {kind}",
    "container_rolled": "Booking rolled to another sailing; new ETD {at}",
}
DESK_LOGISTICS_EXCEPTION_KINDS: Final[dict[str, str]] = {
    "rolled_container": "rolled container",
    "missed_cutoff": "missed cut-off",
    "transshipment_delay": "transshipment delay",
    "eta_slip": "ETA slip",
}
# What each candidate does, as the selector and the Next steps list show it.
DESK_LOGISTICS_LABELS: Final[dict[str, str]] = {
    "ask_quotes": "Ask a person to get freight quotes",
    "select_quote": "Choose the cheapest freight quote from {party}",
    "remind_booking": "Remind {party} to confirm the booking",
    "apply_etd": "Propose the ETD from the booking confirmation",
    "apply_voyage": "Propose the voyage from the booking confirmation",
    "ask_vessel": "Ask a person to check the vessel on the booking confirmation",
    "send_si": "Send SI to {party}",
    "ask_si": "Ask a person to prepare and send the SI",
    "remind_vgm": "Remind {party} to declare the VGM",
    "ask_vgm": "Ask a person to declare the VGM",
    "ask_docs": "Ask a person to finish the required documents",
    "remind_gate_in": "Remind {party} to gate in the container",
    "ask_gate_in": "Ask a person to arrange the gate-in",
    "remind_cargo_ready": "Ask {party} for the cargo-ready date",
    "ask_cargo_ready": "Ask a person to record the cargo-ready date",
    "ask_cargo_late": "Ask a person to plan around the late cargo",
    "buyer_update": "Send a buyer update to {party}",
    "risk_refresh": "Refresh the shipment's risk",
    "ask_alert": "Ask a person to look at the tracking alert",
    "ask_exception": "Ask a person to choose a recovery plan",
    "remind_rolled": "Ask {party} to confirm the new sailing and cut-offs",
    "ask_late": "Ask a person: the cut-off has passed",
    "ask_booking": "Ask a person to get the booking confirmed",
    "wait_window": "Wait until 10 days before ETD",
}
# Task titles for questions to a person (`AskPerson`).
DESK_LOGISTICS_TASKS: Final[dict[str, str]] = {
    "ask_quotes": "Get freight quotes for {ref}",
    "ask_vessel": "Check the vessel on the booking confirmation for {ref}",
    "ask_si": "Prepare and send the shipping instructions for {ref}",
    "ask_vgm": "Declare the VGM for {ref}",
    "ask_docs": "Finish the required documents for {ref}",
    "ask_gate_in": "Arrange the gate-in for {ref}",
    "ask_cargo_ready": "Record the cargo-ready date for {ref}",
    "ask_cargo_late": "Cargo for {ref} is ready after the cut-off: plan the sailing",
    "ask_alert": "Look at the tracking alert on {ref}",
    "ask_exception": "Choose a recovery plan for {ref}",
    "ask_late": "The cut-off for {ref} has passed: decide what to do",
    "ask_booking": "Get the booking for {ref} confirmed",
}
# Message templates (our own wording; recipients come from master data).
DESK_LOGISTICS_MESSAGES: Final[dict[str, dict[str, str]]] = {
    "remind_booking": {
        "subject": "{ref}: booking confirmation",
        "body": "Hello,\n\nCould you confirm the booking for shipment {ref}? The first cut-off "
        "is {at}.\n\nThank you.",
    },
    "send_si": {
        "subject": "{ref}: shipping instructions",
        "body": "Hello,\n\nPlease find attached the shipping instructions for shipment {ref}. "
        "The SI cut-off is {at}.\n\nThank you.",
    },
    "remind_vgm": {
        "subject": "{ref}: VGM declaration",
        "body": "Hello,\n\nCould you send the VGM for shipment {ref}? The VGM cut-off is {at}."
        "\n\nThank you.",
    },
    "remind_gate_in": {
        "subject": "{ref}: gate-in",
        "body": "Hello,\n\nCould you confirm the container for shipment {ref} will be gated in "
        "before the cut-off, {at}?\n\nThank you.",
    },
    "remind_cargo_ready": {
        "subject": "{ref}: cargo-ready date",
        "body": "Hello,\n\nCould you tell us the date the cargo for {ref} will be ready? The "
        "first cut-off is {at}.\n\nThank you.",
    },
    "buyer_update": {
        "subject": "{ref}: shipment update",
        "body": "Hello,\n\nAn update on shipment {ref}: {news}. We will keep you informed."
        "\n\nKind regards.",
    },
    "remind_rolled": {
        "subject": "{ref}: new sailing",
        "body": "Hello,\n\nThe booking for shipment {ref} was rolled to another sailing (new ETD "
        "{at}). Could you confirm the new vessel and cut-offs?\n\nThank you.",
    },
}
DESK_LOGISTICS_NEWS: Final[dict[str, str]] = {
    "container_rolled": "the booking was rolled to another sailing; the new ETD is {at}",
    "cargo_ready_late": "the cargo will be ready after the cut-off, so the sailing may change",
    "exception_open": "there is a delay we are working on, and we will confirm the new plan",
}
DESK_LOGISTICS_REASONING: Final[dict[str, dict[str, str]]] = {
    "select_quote": {
        "trigger": "Shipment {ref} has no booking and sails within 10 days.",
        "reasoning": "This is the cheapest freight quote received for the shipment.",
        "if_approved": "The quote from {party} is chosen and a booking request is drafted.",
    },
    "remind_booking": {
        "trigger": "The booking for {ref} is not confirmed yet.",
        "reasoning": "The first cut-off is {at}; the forwarder confirms the booking.",
        "if_approved": "{party} gets a templated reminder to confirm the booking.",
    },
    "apply_etd": {
        "trigger": "The booking confirmation for {ref} was read.",
        "reasoning": "It gives a sailing date that differs from the shipment's ETD.",
        "if_approved": "The shipment's ETD is set to {value}.",
    },
    "apply_voyage": {
        "trigger": "The booking confirmation for {ref} was read.",
        "reasoning": "It gives a voyage number that differs from the booking.",
        "if_approved": "The booking's voyage is set to {value}.",
    },
    "send_si": {
        "trigger": "The SI cut-off for {ref} is {at} and the SI was not sent.",
        "reasoning": "The forwarder needs the shipping instructions before the cut-off.",
        "if_approved": "The shipping instructions are sent to {party}.",
    },
    "remind_vgm": {
        "trigger": "The VGM cut-off for {ref} is {at} and no VGM is declared.",
        "reasoning": "Without a VGM the container can't be loaded.",
        "if_approved": "{party} gets a templated reminder to declare the VGM.",
    },
    "remind_gate_in": {
        "trigger": "The gate-in cut-off for {ref} is {at} and the container isn't gated in.",
        "reasoning": "A container gated in late misses the sailing.",
        "if_approved": "{party} gets a templated reminder about the gate-in.",
    },
    "remind_cargo_ready": {
        "trigger": "Shipment {ref} has no cargo-ready date.",
        "reasoning": "The cut-offs can only be planned with the cargo-ready date.",
        "if_approved": "{party} gets a templated request for the cargo-ready date.",
    },
    "buyer_update": {
        "trigger": "Something changed on shipment {ref}.",
        "reasoning": "The buyer should hear about it from us first.",
        "if_approved": "{party} gets a templated shipment update.",
    },
    "remind_rolled": {
        "trigger": "The booking for {ref} was rolled to another sailing.",
        "reasoning": "The new vessel and cut-offs must be confirmed by the forwarder.",
        "if_approved": "{party} gets a templated request to confirm the new sailing.",
    },
}
# A time on the port's clock; without the port's own zone, the zone used is named instead.
DESK_LOGISTICS_PORT_CLOCK: Final[dict[str, str]] = {
    "exact": "{time} ({port})",
    "approximate": "{time} ({zone} time; the port's own zone is unknown)",
}
DESK_LOGISTICS_WEEKDAYS: Final = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
DESK_LOGISTICS_MONTHS: Final = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)  # fmt: skip
