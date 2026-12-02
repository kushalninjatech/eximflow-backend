"""Product quality (ADRs 0133-0135): specifications, certificates and SDS, approved suppliers,
inspections and certificates of analysis. Fixed value sets; each stored one is mirrored by a CHECK
constraint in migration 0071 (ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class SpecStatus(StrEnum):
    """A specification version's life. Only drafts change; an active or superseded version is
    frozen because inspections were judged against it."""

    DRAFT = "draft"
    ACTIVE = "active"
    # A newer version took over; it still applies to dates inside its own period.
    SUPERSEDED = "superseded"


FROZEN_SPEC_STATUSES: Final = frozenset({SpecStatus.ACTIVE, SpecStatus.SUPERSEDED})


class ParameterKind(StrEnum):
    # A number compared with limits (assay, moisture, residue...).
    NUMERIC = "numeric"
    # A text compared with accepted answers (appearance "Complies", identification "Positive").
    TEXT = "text"


class CertificateType(StrEnum):
    """Kinds of product certificate and safety data sheet (PRD-03f)."""

    HALAL = "halal"
    KOSHER = "kosher"
    GMP = "gmp"
    ISO = "iso"
    ORGANIC = "organic"
    REACH_REGISTRATION = "reach_registration"
    FDA_REGISTRATION = "fda_registration"
    KC = "kc"
    CE = "ce"
    SDS = "sds"
    OTHER = "other"


# The registry document type a certificate's file carries (`documents.document_type_code`).
CERTIFICATE_DOCUMENT_TYPES: Final[dict[CertificateType, str]] = {
    CertificateType.HALAL: "HALAL",
    CertificateType.KOSHER: "KOSHER_CERT",
    CertificateType.GMP: "GMP_CERT",
    CertificateType.ISO: "ISO_CERT",
    CertificateType.ORGANIC: "ORGANIC_CERT",
    CertificateType.REACH_REGISTRATION: "REACH_CONF",
    CertificateType.FDA_REGISTRATION: "FDA_REG",
    CertificateType.KC: "KC_CERT",
    CertificateType.CE: "CE_DOC",
    CertificateType.SDS: "MSDS",
    CertificateType.OTHER: "OTHER",
}

# The document codes rule packs ask for that a valid product certificate of this type stands for
# on a shipment's checklist (ADR 0134 §4). Per-consignment certificates (organic certificate of
# inspection, health certificates) are never satisfied by a product's certificate. Safety data
# sheets: the starter rule packs say `SDS`, the document registry `MSDS`; both are covered.
REQUIREMENT_CODES: Final[dict[CertificateType, tuple[str, ...]]] = {
    CertificateType.HALAL: ("HALAL",),
    CertificateType.KOSHER: ("KOSHER_CERT",),
    CertificateType.GMP: ("GMP_CERT",),
    CertificateType.ISO: ("ISO_CERT",),
    CertificateType.ORGANIC: ("ORGANIC_CERT",),
    CertificateType.REACH_REGISTRATION: ("REACH_CONF",),
    CertificateType.FDA_REGISTRATION: ("FDA_REG",),
    CertificateType.KC: ("KC_CERT",),
    CertificateType.CE: ("CE_DOC",),
    CertificateType.SDS: ("SDS", "MSDS"),
    CertificateType.OTHER: (),
}


class CertificateStatus(StrEnum):
    """Computed from the validity dates (never stored), like company registrations."""

    ACTIVE = "active"
    EXPIRING = "expiring"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"


# A certificate expiring within this many days shows as `expiring`.
CERTIFICATE_EXPIRING_WITHIN_DAYS: Final = 30
# Days before a certificate's expiry date when a reminder task is raised (tenant's 09:00).
CERTIFICATE_REMINDER_DAYS: Final = (60, 30, 7, 0)
# Timer kind (ADR 0022 dispatcher).
CERTIFICATE_EXPIRY_TIMER: Final = "product_certificate.expiry"


class SupplierApproval(StrEnum):
    """Where a supplier stands for one product (PRD-03g)."""

    PENDING = "pending"
    APPROVED = "approved"
    # Approved with conditions (a trial lot, a corrective action open).
    CONDITIONAL = "conditional"
    SUSPENDED = "suspended"
    REJECTED = "rejected"


# Statuses from which a supplier may be bought from.
USABLE_SUPPLIER_STATUSES: Final = frozenset(
    {SupplierApproval.APPROVED, SupplierApproval.CONDITIONAL}
)


class InspectionType(StrEnum):
    # Goods received from a supplier (against a purchase order line).
    INCOMING = "incoming"
    # Our goods before they ship (against a shipment line).
    PRE_SHIPMENT = "pre_shipment"
    # A production batch or a lot in stock.
    PRODUCTION = "production"
    # Stock tested again (shelf life, a complaint).
    RETEST = "retest"


class ResultsSource(StrEnum):
    """Who produced the results."""

    INTERNAL_LAB = "internal_lab"
    THIRD_PARTY = "third_party"
    SUPPLIER_COA = "supplier_coa"


class InspectionStatus(StrEnum):
    # Results being entered; nothing locked.
    DRAFT = "draft"
    # Results locked and the outcome stored.
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class InspectionOutcome(StrEnum):
    """Computed deterministically from the results and the spec version (ADR 0133 §3)."""

    PASS = "pass"  # noqa: S105 - an outcome, not a password
    FAIL = "fail"
    # A required parameter has no result, or a result can't be judged.
    INCOMPLETE = "incomplete"


class Disposition(StrEnum):
    """A person's decision on the goods once the outcome is known."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
    ON_HOLD = "on_hold"


class ResultOutcome(StrEnum):
    PASS = "pass"  # noqa: S105 - an outcome, not a password
    FAIL = "fail"
    # No limits or accepted answers: reported, not judged.
    REPORTED = "reported"
    # Can't be judged (unreadable value, units that don't convert, a detection limit that
    # straddles the limit); a person decides.
    NOT_EVALUATED = "not_evaluated"


class ResultSource(StrEnum):
    # Typed by a person.
    MANUAL = "manual"
    # Taken from a received document's fields (entered or confirmed by a person there).
    DOCUMENT = "document"
    # Read by AI from a received document (evidence on the document's field); needs a person.
    AI = "ai"


INSPECTION_SUBJECT: Final = "inspection"
CERTIFICATE_SUBJECT: Final = "product_certificate"
# Numbering series (ADR 0052 lazy defaults).
INSPECTION_SERIES: Final = "inspection"
COA_SERIES: Final = "certificate_of_analysis"
