"""AI onboarding import (ADR 0724): batches of old documents and exports, their files, and the
records proposed from them. Values mirror the table CHECKs of migration 0736."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from app.core.integration_constants import ImportField


class OnboardingImportStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class SourceKind(StrEnum):
    """What a file is, decided from its type and content when it is uploaded."""

    PDF = "pdf"
    IMAGE = "image"
    SPREADSHEET = "spreadsheet"
    TALLY_XML = "tally_xml"
    UNSUPPORTED = "unsupported"


class FileStatus(StrEnum):
    QUEUED = "queued"
    READING = "reading"
    READ = "read"
    # Nothing was read automatically; a person handles the file (copy: `file_reason.<reason>`).
    NEEDS_MANUAL = "needs_manual"
    FAILED = "failed"


class FileReason(StrEnum):
    """Why a file needs a person or failed (one message each in `copy.ONBOARDING_IMPORT`)."""

    AI_OFF = "ai_off"
    BUDGET_REACHED = "budget_reached"
    NO_TEXT = "no_text"
    RENDER_FAILED = "render_failed"
    TOO_LARGE = "too_large"
    TOO_MANY_PAGES = "too_many_pages"
    UNSUPPORTED_TYPE = "unsupported_type"
    VIRUS_FOUND = "virus_found"
    EMPTY = "empty"
    SPREADSHEET_KIND_UNCLEAR = "spreadsheet_kind_unclear"
    SPREADSHEET_UNREADABLE = "spreadsheet_unreadable"
    TALLY_UNREADABLE = "tally_unreadable"
    READ_FAILED = "read_failed"
    NOT_SUPPORTED_YET = "not_supported_yet"


class ProposalKind(StrEnum):
    PARTY = "party"
    PRODUCT = "product"
    COMPANY_REGISTRATION = "company_registration"
    COMPANY_BANK_ACCOUNT = "company_bank_account"
    NUMBERING_SERIES = "numbering_series"


class ProposalStatus(StrEnum):
    """`raw` (one per file and record) → consolidation → `proposed` (raw rows it folded in become
    `merged`) → a person: `created`, `linked` (an existing record is the same) or `rejected`."""

    RAW = "raw"
    PROPOSED = "proposed"
    MERGED = "merged"
    CREATED = "created"
    LINKED = "linked"
    REJECTED = "rejected"


class ProposalSource(StrEnum):
    AI = "ai"
    RULES = "rules"
    TALLY = "tally"


READ_FILE_TASK: Final = "eximflow.onboarding.read_file"
CONSOLIDATE_TASK: Final = "eximflow.onboarding.consolidate"
SUBJECT_IMPORT: Final = "onboarding_import"
SUBJECT_PROPOSAL: Final = "onboarding_proposal"

# Kinds whose `values`, `edits` and `evidence` are encrypted at rest and never reach a model.
BANK_KINDS: Final = frozenset({ProposalKind.COMPANY_BANK_ACCOUNT})
# The statuses a person sees on the review screen.
REVIEW_STATUSES: Final = (
    ProposalStatus.PROPOSED,
    ProposalStatus.CREATED,
    ProposalStatus.LINKED,
    ProposalStatus.REJECTED,
)

# Party fields applied after the party is created (#690); not import columns.
PARTY_EXTRA_FIELDS: Final = ("default_incoterm", "default_incoterm_place")

# The value keys a proposal of each kind may carry. Party and product keys are `ImportField`
# values, so accepting one goes through the importers the spreadsheet wizard uses.
PROPOSAL_FIELDS: Final[dict[ProposalKind, tuple[str, ...]]] = {
    ProposalKind.PARTY: (
        *(
            f.value
            for f in (
                ImportField.LEGAL_NAME,
                ImportField.DISPLAY_NAME,
                ImportField.ROLES,
                ImportField.COUNTRY,
                ImportField.TAX_ID,
                ImportField.EMAIL,
                ImportField.WEBSITE,
                ImportField.PHONE,
                ImportField.WHATSAPP,
                ImportField.CONTACT_NAME,
                ImportField.ADDRESS_LINE1,
                ImportField.ADDRESS_LINE2,
                ImportField.CITY,
                ImportField.REGION,
                ImportField.POSTAL_CODE,
                ImportField.DEFAULT_CURRENCY,
                ImportField.PAYMENT_TERMS_DAYS,
                ImportField.NOTES,
            )
        ),
        *PARTY_EXTRA_FIELDS,
    ),
    ProposalKind.PRODUCT: tuple(
        f.value
        for f in (
            ImportField.SKU,
            ImportField.NAME,
            ImportField.DESCRIPTION,
            ImportField.HS_CODE,
            ImportField.UNIT,
            ImportField.ORIGIN_COUNTRY,
            ImportField.DEFAULT_PACKING,
            ImportField.NET_WEIGHT_PER_UNIT,
            ImportField.WEIGHT_UNIT,
        )
    ),
    ProposalKind.COMPANY_REGISTRATION: ("type_code", "number", "country", "issuer", "valid_to"),
    ProposalKind.COMPANY_BANK_ACCOUNT: (
        "label",
        "currency",
        "country",
        "account_holder",
        "bank_name",
        "bank_address",
        "account_number",
        "iban",
        "swift_bic",
        "routing_code",
        "routing_type",
        "ad_code",
    ),
    ProposalKind.NUMBERING_SERIES: ("key", "template", "reset", "next_value"),
}
