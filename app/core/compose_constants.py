"""Document drafting ("Document drafting") and chasing ("Follow-ups"): fixed value sets.

Pure data. Each enum that is stored is mirrored by a CHECK constraint in migration 0024 (ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class ComposeDocType(StrEnum):
    """Documents EximFlow drafts from master data (BUILD_PROMPT §8.5). Values are
    `document_types.code`s; LC_COVER is added by migration 0024."""

    PI = "PI"
    CI = "CI"
    PL = "PL"
    SI = "SI"
    VGM = "VGM"
    COO = "COO"  # certificate of origin application data sheet
    DGD = "DGD"  # dangerous goods declaration data
    INS = "INS"  # insurance declaration
    # The covering letter to our bank: a presentation under an LC, or a collection instruction
    # (D/P, D/A, CAD) — one concept, one type (ADR 0095).
    LC_COVER = "LC_COVER"
    # Bill of exchange / draft (the registry's `DRAFT` type, ADR 0095).
    DRAFT = "DRAFT"
    QUOTATION = "QUOTATION"  # our offer to a buyer (migration 0051, ADR 0089)
    SUPPLIER_PO = "SUPPLIER_PO"  # our purchase order to a supplier (migration 0051, ADR 0089)
    # The statements a letter of credit (46A/47A) or the buyer asks the beneficiary to certify
    # (migration 0063, ADR 0124).
    BC = "BC"
    # Shipment advice to the buyer: vessel, transport document, containers, dates, values
    # (migration 0063, ADR 0124; the registry code the LC parser already uses).
    SHIPPING_ADVICE = "SHIPPING_ADVICE"
    # The LC terms we ask the buyer to open, from a sales order (migration 0072, ADR 0137).
    LC_TERMS = "LC_TERMS"
    # Certificate of analysis: an inspection's results against its spec (migration 0071, ADR 0135).
    COA = "COA"
    # --- #274 load plan: what goes into which container (migration 0436, ADR 0356)
    CLP = "CLP"
    # --- #324 labels: shipping marks and package labels from the packing list (migration 0441,
    # ADR 0360)
    LABELS = "LABELS"
    # --- end #324
    # --- #646 customs invoice and SLI (migration 0715, ADR 0710)
    CUSTOMS_INV = "CUSTOMS_INV"
    SLI = "SLI"
    # --- end #646
    # --- #678 shipper declarations (migration 0716, ADR 0710)
    NON_HAZ = "NON_HAZ"
    NWPD = "NWPD"
    # --- end #678 shipper declarations
    # --- #679 pack documents: India's export value declaration (migration 0717, ADR 0710)
    EVD = "EVD"
    # --- end #679
    # --- #291 rrq letter (migration 0465, ADR 0375)
    REALISATION_REQUEST = "REALISATION_REQUEST"
    # --- end #291 rrq letter
    # --- #680 CB_AUTH and AD_LETTER (migration 0718, ADR 0710): India's pack documents
    CB_AUTH = "CB_AUTH"
    AD_LETTER = "AD_LETTER"
    # --- end #680


# Documents that are drafted for a sales order alone (no shipment yet).
SALES_ORDER_TYPES: Final = frozenset({ComposeDocType.PI, ComposeDocType.LC_TERMS})
# Documents drafted from a quotation or a purchase order (ADR 0089).
QUOTATION_TYPES: Final = frozenset({ComposeDocType.QUOTATION})
PURCHASE_ORDER_TYPES: Final = frozenset({ComposeDocType.SUPPLIER_PO})
# --- #291 rrq letter: drafted from a realisation request (ADR 0375)
REALISATION_REQUEST_TYPES: Final = frozenset({ComposeDocType.REALISATION_REQUEST})
# --- end #291 rrq letter
# Documents drafted from an inspection (ADR 0135).
INSPECTION_TYPES: Final = frozenset({ComposeDocType.COA})
# Documents whose shared fields must agree with master data byte for byte (BUILD_PROMPT §16 M5).
AGREEMENT_TYPES: Final = frozenset(
    {
        ComposeDocType.PI,
        ComposeDocType.CI,
        ComposeDocType.PL,
        ComposeDocType.QUOTATION,
        ComposeDocType.SUPPLIER_PO,
        ComposeDocType.COA,
    }
)
# Documents that print what we pay suppliers: only roles that may see costs read them (ADR 0025).
COST_DOC_TYPES: Final = frozenset({ComposeDocType.SUPPLIER_PO})
# Every document type a generated document of the core set prints (CORE_PRODUCT_CHECKLIST §4.7).
CORE_SHIPMENT_TYPES: Final = (
    ComposeDocType.CI,
    ComposeDocType.PL,
    ComposeDocType.SI,
    ComposeDocType.VGM,
    ComposeDocType.DRAFT,
    ComposeDocType.LC_COVER,
    ComposeDocType.BC,
    ComposeDocType.SHIPPING_ADVICE,
    ComposeDocType.COO,
)
# Exports besides the PDF (BUILD_PROMPT §8.5): Word and Excel for invoices and packing lists.
OFFICE_EXPORT_TYPES: Final = frozenset({ComposeDocType.CI, ComposeDocType.PL})


class ExportFormat(StrEnum):
    DOCX = "docx"
    XLSX = "xlsx"


class GeneratedStatus(StrEnum):
    """A generated document's way to being issued."""

    # Waiting for a person (or a policy) to finalise it.
    PROPOSED = "proposed"
    # A blocking discrepancy must be fixed (or accepted) before it can be approved.
    BLOCKED = "blocked"
    ISSUED = "issued"
    REJECTED = "rejected"
    # A newer version was generated.
    SUPERSEDED = "superseded"


# --- #1045 out of date = what a reissue acts on
def reissuable(*, out_of_date: bool, status: str, is_current: bool) -> bool:
    """Whether a reissue acts on a generated document (ADR 0711): issued, still the current
    version of its document, and its source data changed. A set item's `out_of_date` flag and
    `reissue_document_set` both use this one test, so the count shown is the count reissued."""
    return out_of_date and status == GeneratedStatus.ISSUED.value and is_current


# --- end #1045


class FollowUpKind(StrEnum):
    CUTOFF = "cutoff"  # a carrier cut-off is close (SI, VGM, DG, gate-in, documents)
    COMMITMENT = "commitment"  # someone promised something by a date (intake)
    MISSING_DOCUMENT = "missing_document"  # a required document has not arrived


class FollowUpStatus(StrEnum):
    OPEN = "open"
    SNOOZED = "snoozed"
    STOPPED = "stopped"
    RESOLVED = "resolved"


OPEN_FOLLOW_UP_STATUSES: Final = frozenset({FollowUpStatus.OPEN, FollowUpStatus.SNOOZED})


class EscalationStep(StrEnum):
    """BUILD_PROMPT §8.7: reminder -> firmer reminder -> notify owner -> suggest a call."""

    REMINDER = "reminder"
    FIRMER = "firmer"
    NOTIFY_OWNER = "notify_owner"
    SUGGEST_CALL = "suggest_call"


ESCALATION_LADDER: Final = (
    EscalationStep.REMINDER,
    EscalationStep.FIRMER,
    EscalationStep.NOTIFY_OWNER,
    EscalationStep.SUGGEST_CALL,
)


class Tone(StrEnum):
    WARM = "warm"
    NEUTRAL = "neutral"
    FIRM = "firm"
    URGENT = "urgent"


class FollowUpStepOutcome(StrEnum):
    """What one run of the follow-up workflow did."""

    DRAFTED = "drafted"  # a reminder went to Approvals (or ran under a policy)
    OWNER_NOTIFIED = "owner_notified"
    CALL_SUGGESTED = "call_suggested"
    DEFERRED = "deferred"  # quiet hours at the recipient
    NO_RECIPIENT = "no_recipient"  # nobody to write to: the owner is told instead
    SKIPPED = "skipped"  # already resolved, stopped or snoozed


class FollowUpTimer(StrEnum):
    """Timer kinds the follow-ups workflow registers (`app/services/timer_handlers.py`)."""

    STEP = "follow_up.step"
    COMMITMENT_DUE = "follow_up.commitment_due"
    MISSING_DOCUMENTS = "follow_up.missing_documents"


# --- #649 out-of-date documents (ADR 0711)
# Timer kind: recompute whether issued documents still match master data.
COMPOSE_STALENESS_TIMER: Final = "compose.staleness_check"
# Top-level `master` keys that change without the source data changing: never compared.
STALENESS_IGNORED: Final = ("letterhead_lines", "declarations", "labels")
# The most paths kept in `generated_documents.changed_fields`.
MAX_CHANGED_FIELDS: Final = 50
# --- end #649
