"""The alerts feed (ADR 0700): one list of what needs attention, per record.

Alerts are computed on read from existing records by registered sources; only what a person did
to one (snooze, assign) is stored, under the alert's deterministic key. The full list of kinds is
declared here, including kinds whose sources land in later tickets, so those need no migration.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class AlertKind(StrEnum):
    PROCEEDS_DEADLINE_PASSED = "proceeds_deadline_passed"
    PROCEEDS_DEADLINE_NEAR = "proceeds_deadline_near"
    LOT_EXPIRING_UNALLOCATED = "lot_expiring_unallocated"
    REGISTRATION_EXPIRING = "registration_expiring"
    # Sources land in #668 (money and LC kinds).
    EBRC_MISSING = "ebrc_missing"
    LC_SHIPMENT_DATE_NEAR = "lc_shipment_date_near"
    LC_PRESENTATION_CLOSING = "lc_presentation_closing"
    LC_AMENDMENT_PENDING = "lc_amendment_pending"
    FORWARD_COVER_MATURING = "forward_cover_maturing"
    INCENTIVE_NOT_CREDITED = "incentive_not_credited"
    # Sources land in #669 (quotation margin and documents).
    QUOTATION_BELOW_MARGIN_FLOOR = "quotation_below_margin_floor"
    DOCUMENTS_INCOMPLETE = "documents_incomplete"
    # Sources land in #661 (scrips and incentives).
    SCRIP_EXPIRING = "scrip_expiring"
    INCENTIVE_UNCLAIMED = "incentive_unclaimed"
    # --- #885 caution alert: unrealised proceeds near the regulator's limit (migration 0886).
    PROCEEDS_CAUTION_RISK = "proceeds_caution_risk"
    # --- end #885


# "{kind}:{subject_type}:{subject_id}"
ALERT_KEY_PATTERN: Final = r"^[a-z_]{3,40}:[a-z_]{3,40}:[0-9a-f-]{36}$"
MAX_PER_SOURCE: Final = 200
SNOOZE_MAX_DAYS: Final = 90
# A snooze must reach past this many minutes from now (as follow-ups do).
SNOOZE_MIN_MINUTES: Final = 59
# Days from today within which a proceeds deadline is "near".
PROCEEDS_NEAR_DAYS: Final = 30
# A registration expiring within this many days is a warning (further out: information).
REGISTRATION_WARNING_DAYS: Final = 30


def alert_key(kind: AlertKind | str, subject_type: str, subject_id: object) -> str:
    kind_value = kind.value if isinstance(kind, AlertKind) else kind
    return f"{kind_value}:{subject_type}:{subject_id}"
