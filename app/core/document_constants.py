"""Value sets for documents, the document type catalogue and the canonical field registry.

Each mirrors a `CHECK` constraint in migration 0013 (ADR 0006: no Postgres enums). Adding a value
is a plain migration that replaces the constraint.
"""

from __future__ import annotations

from enum import StrEnum


class DocumentCategory(StrEnum):
    COMMERCIAL = "commercial"
    TRANSPORT = "transport"
    ORIGIN = "origin"
    REGULATORY = "regulatory"
    CUSTOMS = "customs"
    FINANCIAL = "financial"
    INSURANCE = "insurance"
    INSPECTION = "inspection"
    INTERNAL = "internal"


class DocumentSource(StrEnum):
    """Where a document came from (schema_v0 `doc_source`)."""

    GENERATED = "generated"  # drafted by EximFlow from master data
    RECEIVED = "received"  # a third party sent it (upload, email, WhatsApp)
    EXTRACTED = "extracted"  # derived from another document (e.g. an LC text inside an email)
    MANUAL = "manual"  # a person uploaded their own file


# What a person may choose when uploading; the other sources are set by the system.
UPLOAD_SOURCES = frozenset({DocumentSource.RECEIVED, DocumentSource.MANUAL})


class DocumentStatus(StrEnum):
    """A document's place in the shipment's paperwork (schema_v0 `doc_status`)."""

    NOT_STARTED = "not_started"
    REQUESTED = "requested"
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    DISCREPANCY = "discrepancy"
    APPROVED = "approved"
    ISSUED = "issued"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NOT_REQUIRED = "not_required"


class RenderStatus(StrEnum):
    """Page images + text layer, produced once per file by the render task."""

    PENDING = "pending"
    RENDERING = "rendering"
    READY = "ready"
    FAILED = "failed"


class FieldDataType(StrEnum):
    TEXT = "text"
    NUMBER = "number"
    DATE = "date"
    MONEY = "money"
    LIST = "list"
    ADDRESS = "address"
    CODE = "code"
    BOOLEAN = "boolean"


class FieldNormalizer(StrEnum):
    """Deterministic normalisers named by the registry (`app/core/field_normalizers.py`)."""

    UPPER = "upper"
    UPPER_STRIP_PUNCT = "upper_strip_punct"
    UPPER_STRIP_SPACE = "upper_strip_space"
    UPPER_COLLAPSE_WS = "upper_collapse_ws"
    ADDRESS_NORM = "address_norm"
    DIGITS_ONLY = "digits_only"
    ISO_DATE = "iso_date"
    MONEY = "money"
    DECIMAL = "decimal"
    PERCENT = "percent"
    INT = "int"
    UNIT_AWARE = "unit_aware"
    UNIT_TO_KG = "unit_to_kg"
    UNIT_TO_CBM = "unit_to_cbm"
    COUNTRY_TO_ISO2 = "country_to_iso2"
    PORT_TO_UNLOCODE = "port_to_unlocode"
    CURRENCY = "currency"
    ISO6346_LIST = "iso6346_list"
    UPPER_LIST = "upper_list"
    BOOLEAN = "boolean"


class FieldGroup(StrEnum):
    """How the Document review screen groups fields, in display order."""

    PARTIES = "parties"
    REFERENCES = "references"
    COMMERCIAL = "commercial"
    GOODS = "goods"
    LINES = "lines"
    TRANSPORT = "transport"
    EQUIPMENT = "equipment"
    DANGEROUS_GOODS = "dangerous_goods"
    CERTIFICATE = "certificate"
    INSURANCE = "insurance"
    LETTER_OF_CREDIT = "letter_of_credit"
    PAYMENT = "payment"
    CUSTOMS = "customs"


class FieldStatus(StrEnum):
    """Per extracted field (BUILD_PROMPT §8.2 step 6)."""

    AUTO_ACCEPTED = "auto_accepted"
    NEEDS_REVIEW = "needs_review"
    CONFIRMED = "confirmed"
    CORRECTED = "corrected"


# A person has looked at these; AI re-extraction never overwrites them.
HUMAN_FIELD_STATUSES = frozenset({FieldStatus.CONFIRMED, FieldStatus.CORRECTED})


class EvidenceSource(StrEnum):
    """Where the quoted span was read from."""

    OCR = "ocr"
    TEXT = "text"  # the PDF's embedded text layer
    VISION = "vision"  # a vision model reading the page image


class FieldFeedbackKind(StrEnum):
    """A reviewer's action on a field (BUILD_PROMPT §9.4)."""

    CONFIRM = "confirm"
    CORRECT = "correct"


# The catch-all type: uploads of it never supersede each other automatically.
OTHER_DOCUMENT_TYPE = "OTHER"
GLOBAL_PACK = "_global"
