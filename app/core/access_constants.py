"""Value sets for access and company setup (phase C0, ADR 0077-0079).

Pure data; every value set here is mirrored by a CHECK constraint in migration 0042 (ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class InvitationStatus(StrEnum):
    # Waiting for the outbox to hand it to the auth provider, which emails the invitee.
    PENDING = "pending"
    SENT = "sent"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"
    # The auth provider refused it (bad address, already a member...).
    FAILED = "failed"


OPEN_INVITATION_STATUSES: Final = frozenset({InvitationStatus.PENDING, InvitationStatus.SENT})


class AuthOutboxKind(StrEnum):
    """Outbox kinds carried out by the auth provider's organization API (ADR 0077)."""

    INVITE = "auth.invitation.create"
    REVOKE = "auth.invitation.revoke"
    REMOVE_MEMBER = "auth.membership.remove"
    # --- #410 application-level external invitations (ADR 0450)
    EXTERNAL_INVITE = "auth.external_invitation.create"
    EXTERNAL_REVOKE = "auth.external_invitation.revoke"


class BankAccountKind(StrEnum):
    CURRENT = "current"
    # Exchange Earners' Foreign Currency account (India) and its equivalents elsewhere: a foreign
    # currency account held at home. Generic name, country packs explain it.
    EEFC = "eefc"
    SAVINGS = "savings"
    FOREIGN_CURRENCY = "foreign_currency"
    OTHER = "other"


class BankVerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"


class BankVerificationMethod(StrEnum):
    """How the second person confirmed the account (PTY-07)."""

    CALL_BACK = "call_back"  # phoned a known number from master data, not from the message
    VIDEO_CALL = "video_call"
    IN_PERSON = "in_person"
    BANK_LETTER = "bank_letter"  # signed bank confirmation letter on file
    OTHER = "other"


class RegistrationStatus(StrEnum):
    """Computed from the validity dates (never stored)."""

    ACTIVE = "active"
    EXPIRING = "expiring"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"


class PartyGroupBy(StrEnum):
    ROLE = "role"
    COUNTRY = "country"
    STATUS = "status"


class PaymentTermKind(StrEnum):
    """One component of a structured payment term (SET-10, QUO-02, SO-02a)."""

    ADVANCE = "advance"  # cash in advance (TT), a percentage of the value
    LC_SIGHT = "lc_sight"
    LC_USANCE = "lc_usance"
    DP = "dp"  # documents against payment
    DA = "da"  # documents against acceptance
    OPEN_ACCOUNT = "open_account"
    MILESTONE = "milestone"


class PaymentTermTrigger(StrEnum):
    """What starts the clock of a term component's days."""

    ORDER = "order"
    BL_DATE = "bl_date"
    INVOICE_DATE = "invoice_date"
    SIGHT = "sight"
    ARRIVAL = "arrival"
    DELIVERY = "delivery"


# Timer kinds (ADR 0022 dispatcher).
REGISTRATION_EXPIRY_TIMER: Final = "registration.expiry"
# Days before a registration's expiry date when a reminder task is raised.
REGISTRATION_REMINDER_DAYS: Final = (60, 30, 7, 0)

# Risk flags raised on money approvals (ADR 0079); free strings on approvals.risk_flags.
RISK_BANK_UNVERIFIED: Final = "bank_unverified"
RISK_BANK_RECENTLY_CHANGED: Final = "bank_recently_changed"
RISK_BANK_MISSING: Final = "bank_missing"
RISK_LARGE_PAYMENT: Final = "large_payment"

PARTY_BANK_SUBJECT: Final = "party_bank_account"
