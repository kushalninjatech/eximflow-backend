"""Value sets for rule packs, required documents, document checks and letters of credit.

Each mirrors a `CHECK` constraint in migration 0014 (ADR 0006: no Postgres enums). Lowest layer:
imports nothing from the app.
"""

from __future__ import annotations

from enum import StrEnum

GLOBAL_JURISDICTION = "_global"


class TransportMode(StrEnum):
    SEA = "sea"
    AIR = "air"
    ROAD = "road"
    RAIL = "rail"
    MULTIMODAL = "multimodal"


class IncotermCode(StrEnum):
    EXW = "EXW"
    FCA = "FCA"
    FAS = "FAS"
    FOB = "FOB"
    CFR = "CFR"
    CIF = "CIF"
    CPT = "CPT"
    CIP = "CIP"
    DAP = "DAP"
    DPU = "DPU"
    DDP = "DDP"


class PaymentMethod(StrEnum):
    ADVANCE = "advance"
    LC_SIGHT = "lc_sight"
    LC_USANCE = "lc_usance"
    DP = "dp"  # documents against payment (cash against documents)
    DA = "da"  # documents against acceptance
    OPEN_ACCOUNT = "open_account"
    MIXED = "mixed"


LC_PAYMENT_METHODS = frozenset({PaymentMethod.LC_SIGHT, PaymentMethod.LC_USANCE})


class ProductFlag(StrEnum):
    DANGEROUS_GOODS = "dangerous_goods"
    PERISHABLE = "perishable"
    ORGANIC = "organic"
    PLANT_ORIGIN = "plant_origin"
    ANIMAL_ORIGIN = "animal_origin"
    FOOD = "food"
    PHARMA_API = "pharma_api"
    CHILDRENS_PRODUCT = "childrens_product"
    METAL_SCRAP = "metal_scrap"
    TEMPERATURE_CONTROLLED = "temperature_controlled"


class PackingMaterial(StrEnum):
    WOOD = "wood"  # solid wood packaging (pallets, crates, dunnage): ISPM 15 applies
    NON_WOOD = "non_wood"
    MIXED = "mixed"


class RuleSide(StrEnum):
    """Which end of the lane a jurisdictional pack's rule speaks for (ADR 0003)."""

    ORIGIN = "origin"
    DESTINATION = "destination"
    ANY = "any"


class Provider(StrEnum):
    """Who provides a document. `seller` / `buyer` in rules resolve by trade direction."""

    US = "us"
    SUPPLIER = "supplier"
    BUYER = "buyer"
    FORWARDER = "forwarder"
    CARRIER = "carrier"
    BROKER = "broker"
    AUTHORITY = "authority"
    INSPECTION_AGENCY = "inspection_agency"
    INSURER = "insurer"
    BANK = "bank"


class RuleProvider(StrEnum):
    """What a rule may say about the provider: a party, or the seller/buyer of this trade."""

    SELLER = "seller"
    BUYER = "buyer"
    SUPPLIER = "supplier"
    FORWARDER = "forwarder"
    CARRIER = "carrier"
    BROKER = "broker"
    AUTHORITY = "authority"
    INSPECTION_AGENCY = "inspection_agency"
    INSURER = "insurer"
    BANK = "bank"
    US = "us"


class RequirementStage(StrEnum):
    """The checkpoint a document must be ready by. Named after the single stage line the shipment
    had before status tracks; `app.core.shipment_status.checkpoint` maps the tracks onto it."""

    PLANNING = "planning"
    BOOKING = "booking"
    DOCS = "docs"
    CUSTOMS = "customs"
    AT_SEA = "at_sea"
    ARRIVED = "arrived"
    PAYMENT = "payment"


STAGE_ORDER: tuple[RequirementStage, ...] = tuple(RequirementStage)


class RequirementLevel(StrEnum):
    MANDATORY = "mandatory"
    CONDITIONAL = "conditional"  # needed in some cases; the note says when


class DependencyKind(StrEnum):
    NEEDS_DATA = "needs_data"
    NEEDS_ISSUED = "needs_issued"
    NEEDS_COPY_ATTACHED = "needs_copy_attached"


class RulePackStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class RulePackVersionStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"


class RuleSuggestionStatus(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class RuleSuggestionSource(StrEnum):
    AI = "ai"
    FEEDBACK = "feedback"
    MANUAL = "manual"


class CheckOperator(StrEnum):
    EXACT = "exact"
    NORMALIZED_TEXT = "normalized_text"
    FUZZY_TEXT = "fuzzy_text"
    NUMERIC_TOLERANCE = "numeric_tolerance"
    AS_SET = "as_set"
    DATE_ORDER = "date_order"
    PRESENCE = "presence"
    LC_TERM = "lc_term"
    CONSISTENCY = "consistency"


class Severity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"


class DiscrepancyStatus(StrEnum):
    OPEN = "open"
    ACCEPTED = "accepted"  # the team accepts the risk and goes ahead
    DISMISSED = "dismissed"  # not a real problem (false positive)
    FIXED = "fixed"  # a later check no longer finds it


class CheckRunTrigger(StrEnum):
    MANUAL = "manual"
    DOCUMENT_RECEIVED = "document_received"
    PRE_PRESENTATION = "pre_presentation"
    SCHEDULED = "scheduled"


class RuleOrigin(StrEnum):
    """Where a tenant's rule pack or check rule came from."""

    STARTER = "starter"
    CUSTOM = "custom"


class LCStatus(StrEnum):
    DRAFT_RECEIVED = "draft_received"
    RECEIVED = "received"
    UNDER_REVIEW = "under_review"
    AMENDMENT_REQUESTED = "amendment_requested"
    ACCEPTED = "accepted"
    UTILIZED = "utilized"
    EXPIRED = "expired"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    # --- #349 import lc: an LC we apply for as applicant (ADR 0397)
    APPLICATION_DRAFT = "application_draft"
    APPLIED = "applied"
    ISSUED = "issued"


# An LC in one of these takes no more writes (edits, links, scrutiny, drawings), ADR 0099.
LC_ENDED_STATUSES = frozenset({LCStatus.EXPIRED, LCStatus.CLOSED, LCStatus.CANCELLED})


class LCAmendmentStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class ShipmentTerm(StrEnum):
    """43P / 43T values."""

    ALLOWED = "allowed"
    NOT_ALLOWED = "not_allowed"
    CONDITIONAL = "conditional"


class LCConditionKind(StrEnum):
    MUST_SHOW_FIELD = "must_show_field"
    DOCS_BEFORE_ISSUE_DATE = "docs_before_issue_date"
    THIRD_PARTY_DOCUMENTS = "third_party_documents"
    DISCREPANCY_FEE = "discrepancy_fee"
    LANGUAGE = "language"
    VESSEL_AGE = "vessel_age"
    QUANTITY_TOLERANCE = "quantity_tolerance"
    NOT_ACCEPTABLE = "not_acceptable"
    APPLICANT_CONTROLLED = "applicant_controlled"
    OTHER = "other"


# --- #128 destination requirements (ADR 0285)
class RequirementKind(StrEnum):
    """What a rule asks of a shipment: a document, a reference to record, a registration a party
    must hold, or a statement printed on documents."""

    DOCUMENT = "document"
    REFERENCE = "reference"
    REGISTRATION = "registration"
    STATEMENT = "statement"


class FactStatus(StrEnum):
    """Whether a rule's facts were checked against its source (`verified`) or not yet."""

    VERIFIED = "verified"
    TO_VERIFY = "to_verify"


# --- end #128


# --- #349 import lc (ADR 0397)
class LCRole(StrEnum):
    """Which side of the LC we are: the beneficiary (an export LC we receive) or the applicant (an
    import LC we apply for at our bank)."""

    BENEFICIARY = "beneficiary"
    APPLICANT = "applicant"


# Statuses only an applicant LC takes, and those only a beneficiary LC takes; the rest are shared.
LC_APPLICANT_ONLY_STATUSES = frozenset(
    {LCStatus.APPLICATION_DRAFT, LCStatus.APPLIED, LCStatus.ISSUED}
)
LC_BENEFICIARY_ONLY_STATUSES = frozenset(
    {LCStatus.DRAFT_RECEIVED, LCStatus.RECEIVED, LCStatus.UNDER_REVIEW, LCStatus.ACCEPTED}
)
# An applicant LC before the bank issued it: no LC number yet.
LC_APPLICATION_STATUSES = frozenset({LCStatus.APPLICATION_DRAFT, LCStatus.APPLIED})
# --- end #349


# --- #350 import lc presentations (ADR 0397 §9)
class LCPresentationReceivedStatus(StrEnum):
    """A supplier's presentation our bank notified us of under an import (applicant) LC."""

    RECEIVED = "received"
    UNDER_REVIEW = "under_review"
    ACCEPTED = "accepted"
    REFUSED = "refused"
    PAYABLE = "payable"
    PAID = "paid"
    CANCELLED = "cancelled"


# The reminder before the bank's waiver deadline.
LC_PRESENTATION_DECISION_TIMER = "lc_presentation_received.decision_due"
# What counts as drawn on the applicant LC, and as settled.
LC_PRESENTATION_DRAWN_STATUSES = frozenset(
    {
        LCPresentationReceivedStatus.ACCEPTED,
        LCPresentationReceivedStatus.PAYABLE,
        LCPresentationReceivedStatus.PAID,
    }
)
LC_PRESENTATION_SETTLED_STATUSES = frozenset({LCPresentationReceivedStatus.PAID})
# --- end #350
