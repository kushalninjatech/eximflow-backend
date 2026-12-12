"""Value sets for live tracking, freight quotes and exception plans (ADR 0055-0057).

Lowest layer: imports nothing from the app. Every enum used in a column is mirrored by a CHECK
constraint in migration 0025 (ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class TrackingProviderName(StrEnum):
    TERMINAL49 = "terminal49"
    DCSA = "dcsa"
    FAKE = "fake"
    # --- #321 shipsgo
    SHIPSGO = "shipsgo"
    # --- end #321 shipsgo


class TrackingRefType(StrEnum):
    """What a subscription tracks: a container, a carrier booking or a bill of lading."""

    CONTAINER = "container"
    BOOKING = "booking"
    BILL_OF_LADING = "bill_of_lading"


class SubscriptionStatus(StrEnum):
    # Created by us; the worker hasn't registered it with the provider yet.
    PENDING = "pending"
    # Registered; the carrier hasn't published the shipment yet (provider retries on its own).
    AWAITING = "awaiting"
    ACTIVE = "active"
    FAILED = "failed"
    # Unsubscribe requested; the worker tells the provider, then marks it stopped.
    STOPPING = "stopping"
    STOPPED = "stopped"


# Subscriptions the poller (fallback) and webhooks keep working on.
LIVE_SUBSCRIPTION_STATUSES: Final = frozenset(
    {SubscriptionStatus.PENDING, SubscriptionStatus.AWAITING, SubscriptionStatus.ACTIVE}
)
# Subscriptions the worker has to act on.
WORKER_SUBSCRIPTION_STATUSES: Final = LIVE_SUBSCRIPTION_STATUSES | {SubscriptionStatus.STOPPING}


class DcsaEventType(StrEnum):
    """DCSA Track & Trace event types (stored lower case)."""

    TRANSPORT = "transport"
    EQUIPMENT = "equipment"
    SHIPMENT = "shipment"


class EventClassifier(StrEnum):
    """DCSA eventClassifierCode: planned, estimated, actual."""

    PLN = "PLN"
    EST = "EST"
    ACT = "ACT"


class TransportEventCode(StrEnum):
    ARRI = "ARRI"
    DEPA = "DEPA"


class EquipmentEventCode(StrEnum):
    """DCSA equipmentEventTypeCode."""

    LOAD = "LOAD"
    DISC = "DISC"
    GTIN = "GTIN"
    GTOT = "GTOT"
    STUF = "STUF"
    STRP = "STRP"
    PICK = "PICK"
    DROP = "DROP"
    INSP = "INSP"
    RSEA = "RSEA"
    RMVD = "RMVD"


class ShipmentEventCode(StrEnum):
    """DCSA shipmentEventTypeCode (the subset we store)."""

    RECE = "RECE"
    CONF = "CONF"
    ISSU = "ISSU"
    PENU = "PENU"
    REJE = "REJE"
    CANC = "CANC"


ALL_EVENT_CODES: Final = frozenset(
    {c.value for c in TransportEventCode}
    | {c.value for c in EquipmentEventCode}
    | {c.value for c in ShipmentEventCode}
)


class EmptyIndicator(StrEnum):
    LADEN = "LADEN"
    EMPTY = "EMPTY"


class LocationRole(StrEnum):
    """Where on the route an event happened, relative to the shipment's ports."""

    ORIGIN = "origin"
    TRANSSHIPMENT = "transshipment"
    DESTINATION = "destination"
    INLAND = "inland"
    UNKNOWN = "unknown"


class TrackingAlertKind(StrEnum):
    DEPARTED = "departed"
    ARRIVED = "arrived"
    ROLLED = "rolled"
    ETD_SLIP = "etd_slip"
    ETA_SLIP = "eta_slip"
    TRANSSHIPMENT_DELAY = "transshipment_delay"
    SAILED_BEFORE_CLEARANCE = "sailed_before_clearance"
    FREE_DAYS_EXPIRING = "free_days_expiring"
    FREE_DAYS_EXPIRED = "free_days_expired"


# Alerts that are worth a message to the buyer (drafted for approval).
BUYER_UPDATE_ALERTS: Final = frozenset(
    {
        TrackingAlertKind.DEPARTED,
        TrackingAlertKind.ARRIVED,
        TrackingAlertKind.ROLLED,
        TrackingAlertKind.ETA_SLIP,
        TrackingAlertKind.TRANSSHIPMENT_DELAY,
    }
)
# Alerts that need someone to act (a task for the shipment owner).
TASK_ALERTS: Final = frozenset(
    {
        TrackingAlertKind.ROLLED,
        TrackingAlertKind.ETD_SLIP,
        TrackingAlertKind.ETA_SLIP,
        TrackingAlertKind.TRANSSHIPMENT_DELAY,
        TrackingAlertKind.SAILED_BEFORE_CLEARANCE,
        TrackingAlertKind.FREE_DAYS_EXPIRING,
        TrackingAlertKind.FREE_DAYS_EXPIRED,
    }
)


class FreeTimeKind(StrEnum):
    # Port storage until the full container leaves the terminal (provider's last free day).
    DEMURRAGE = "demurrage"
    # Combined free time at destination from the booking: until the empty container is returned.
    COMBINED = "combined"
    # --- #259 origin detention: empty picked up at the depot until the laden gate-in at the port.
    ORIGIN_DETENTION = "origin_detention"


# Free-time alerts: this many hours before the free time ends, and when it ends.
FREE_TIME_ALERT_HOURS: Final[tuple[int, ...]] = (48, 24, 0)


class TrackingTimerKind(StrEnum):
    FREE_TIME = "tracking.free_time"
    EXCEPTION_FOLLOW_UP = "exception.follow_up"


# ---------------------------------------------------------------- freight quotes


class FreightQuoteStatus(StrEnum):
    REQUESTED = "requested"
    RECEIVED = "received"
    SELECTED = "selected"
    BOOKING_REQUESTED = "booking_requested"
    REJECTED = "rejected"


class FreightQuoteSource(StrEnum):
    MANUAL = "manual"
    EMAIL = "email"
    AI = "ai"


class ChargeSide(StrEnum):
    """Which part of the landed cost a charge belongs to."""

    FREIGHT = "freight"
    ORIGIN = "origin"
    DESTINATION = "destination"


class ChargeBasis(StrEnum):
    PER_CONTAINER = "per_container"
    PER_BL = "per_bl"
    PER_SHIPMENT = "per_shipment"


class ChargeCode(StrEnum):
    """Common freight charges. Surcharges sit on the freight side; local charges at each end."""

    OCEAN = "OCEAN"
    BAF = "BAF"  # bunker adjustment
    CAF = "CAF"  # currency adjustment
    PSS = "PSS"  # peak season
    GRI = "GRI"  # general rate increase
    LSS = "LSS"  # low sulphur
    EBS = "EBS"  # emergency bunker
    WRS = "WRS"  # war risk
    ETS = "ETS"  # EU emissions
    THC = "THC"  # terminal handling
    DOC = "DOC"  # documentation / BL fee
    SEAL = "SEAL"
    ISPS = "ISPS"
    DO = "DO"  # delivery order
    CUSTOMS = "CUSTOMS"
    OTHER = "OTHER"


SURCHARGE_CODES: Final = frozenset(
    {
        ChargeCode.BAF,
        ChargeCode.CAF,
        ChargeCode.PSS,
        ChargeCode.GRI,
        ChargeCode.LSS,
        ChargeCode.EBS,
        ChargeCode.WRS,
        ChargeCode.ETS,
    }
)


class RecommendationTag(StrEnum):
    CHEAPEST = "cheapest"
    FASTEST = "fastest"
    MOST_FREE_DAYS = "most_free_days"
    BEST_VALUE = "best_value"


class QuoteExclusion(StrEnum):
    EXPIRED = "expired"
    NO_TOTAL = "no_total"
    MIXED_CURRENCY = "mixed_currency"
    OTHER_CURRENCY = "other_currency"
    NO_OCEAN_FREIGHT = "no_ocean_freight"
    NEEDS_REVIEW = "needs_review"


# ---------------------------------------------------------------- exception plans


class ExceptionKind(StrEnum):
    ROLLED_CONTAINER = "rolled_container"
    MISSED_CUTOFF = "missed_cutoff"
    TRANSSHIPMENT_DELAY = "transshipment_delay"
    ETA_SLIP = "eta_slip"


class ExceptionStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class RecoveryOptionKey(StrEnum):
    NEXT_SAILING = "next_sailing"
    REBOOK_OTHER_CARRIER = "rebook_other_carrier"
    PRIORITY_LOADING = "priority_loading"
    LATE_ACCEPTANCE = "late_acceptance"
    INFORM_BUYER = "inform_buyer"
    EXPEDITE_ON_ARRIVAL = "expedite_on_arrival"
    MONITOR = "monitor"


class BuyerImpact(StrEnum):
    NONE = "none"
    MINOR = "minor"
    MAJOR = "major"


class MessageRecipientRole(StrEnum):
    """Who a recovery message goes to; the party is resolved from master data, never from text."""

    CUSTOMER = "customer"
    BOOKED_CARRIER = "booked_carrier"
    QUOTE_PROVIDER = "quote_provider"
