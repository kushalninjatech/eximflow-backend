"""Value sets for locations, legal entities, party merging, KYC files and credit limits
(P1-W1 masters-ext, ADRs 0130-0132).

Pure data; every value set stored in a column is mirrored by a CHECK constraint in migration 0070
(ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class LocationKind(StrEnum):
    HEAD_OFFICE = "head_office"
    BRANCH = "branch"
    # Factory, mill, processing unit.
    PLANT = "plant"
    WAREHOUSE = "warehouse"
    OTHER = "other"


class KycDocumentKind(StrEnum):
    TRADE_LICENCE = "trade_licence"
    COMPANY_REGISTRATION = "company_registration"
    TAX_REGISTRATION = "tax_registration"
    IMPORT_EXPORT_LICENCE = "import_export_licence"
    BANK_LETTER = "bank_letter"
    BENEFICIAL_OWNERSHIP = "beneficial_ownership"
    IDENTITY_DOCUMENT = "identity_document"
    ADDRESS_PROOF = "address_proof"
    SANCTIONS_DECLARATION = "sanctions_declaration"
    CREDIT_REPORT = "credit_report"
    OTHER = "other"


# Kinds whose validity always ends: they need an expiry date (ADR 0131).
KYC_EXPIRING_KINDS: Final = frozenset(
    {
        KycDocumentKind.TRADE_LICENCE,
        KycDocumentKind.IMPORT_EXPORT_LICENCE,
        KycDocumentKind.IDENTITY_DOCUMENT,
    }
)


class KycStatus(StrEnum):
    """A KYC file's state on a date (computed from its expiry, never stored)."""

    VALID = "valid"
    EXPIRING = "expiring"
    EXPIRED = "expired"


class PartyKycStatus(StrEnum):
    """The worst state of a party's live KYC files; `none` without any."""

    NONE = "none"
    VALID = "valid"
    EXPIRING = "expiring"
    EXPIRED = "expired"


KYC_EXPIRY_TIMER: Final = "party_kyc.expiry"
# Days before the expiry date on which a reminder fires (09:00 workspace time).
KYC_REMINDER_DAYS: Final = (60, 30, 7, 0)
KYC_EXPIRING_WITHIN_DAYS: Final = 30


class CreditLimitSource(StrEnum):
    INTERNAL = "internal"
    # A credit insurer's (ECGC, Euler Hermes, Coface...) limit on the buyer.
    CREDIT_INSURER = "credit_insurer"


class CreditLimitState(StrEnum):
    ACTIVE = "active"
    UPCOMING = "upcoming"
    EXPIRED = "expired"


class ExposureStatus(StrEnum):
    NO_LIMIT = "no_limit"
    WITHIN_LIMIT = "within_limit"
    OVER_LIMIT = "over_limit"
    # Something couldn't be converted to the base currency: treated as over (safer for money).
    UNKNOWN = "unknown"


class CreditHoldStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class CreditHoldReason(StrEnum):
    OVER_LIMIT = "over_limit"
    FX_RATE_MISSING = "fx_rate_missing"


class CreditDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class MergeFieldChoice(StrEnum):
    SOURCE = "source"
    TARGET = "target"


# Party fields a merge lets the person choose (the rest are unioned or kept).
MERGE_FIELDS: Final = (
    "legal_name",
    "display_name",
    "country",
    "website",
    "default_currency",
    "payment_terms_days",
    "preferred_channel",
    "language",
    "notes",
    "default_incoterm",
    "default_incoterm_place",
    "payment_term_id",
)
