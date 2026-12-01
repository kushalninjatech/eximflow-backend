"""Value sets for integrations, the inbox and imports (ADR 0035). Lowest layer: no app imports.

Kept apart from `constants.py` because the set is large and module-specific. Every enum here is
mirrored by a CHECK constraint (ADR 0006); migration 0015 freezes copies of the values.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final


class IntegrationProvider(StrEnum):
    """A connectable app on the Integrations screen, reached through Composio (ADR 0004)."""

    GMAIL = "gmail"
    OUTLOOK = "outlook"
    WHATSAPP = "whatsapp"


# Composio toolkit versions we built and tested against (ADR 0108). Executing a tool without a
# pinned version is refused by the SDK (`ToolVersionRequiredError`, composio 0.34.0) and "latest"
# would let Composio change argument shapes under us. Read from each toolkit page on
# docs.composio.dev on 2026-12-01; override per toolkit with `COMPOSIO_TOOLKIT_VERSIONS` (JSON).
DEFAULT_COMPOSIO_TOOLKIT_VERSIONS: Final[dict[str, str]] = {
    IntegrationProvider.GMAIL.value: "20261120_00",
    IntegrationProvider.OUTLOOK.value: "20261120_00",
    IntegrationProvider.WHATSAPP.value: "20261116_00",
}
COMPOSIO_TOOLKIT_VERSION_PATTERN: Final = re.compile(r"^\d{8}_\d{2}$")


class ConnectionStatus(StrEnum):
    PENDING = "pending"  # auth link created, the person hasn't finished signing in
    ACTIVE = "active"
    ERROR = "error"  # expired or revoked at the provider; needs reconnecting
    DISCONNECTED = "disconnected"


class ConnectionHealth(StrEnum):
    UNKNOWN = "unknown"
    OK = "ok"
    DEGRADED = "degraded"
    FAILING = "failing"


class ThreadChannel(StrEnum):
    EMAIL = "email"
    WHATSAPP = "whatsapp"


class MessageDirection(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class LinkStatus(StrEnum):
    LINKED = "linked"
    NEEDS_LINKING = "needs_linking"
    IGNORED = "ignored"


class RiskFlag(StrEnum):
    """Deterministic fraud signals from the intake security screen (BUILD_PROMPT §8.1, §12)."""

    LOOKALIKE_DOMAIN = "lookalike_domain"
    BANK_DETAIL_CHANGE = "bank_detail_change"
    URGENCY_PRESSURE = "urgency_pressure"
    RISKY_ATTACHMENT = "risky_attachment"
    # Added by the intake workflow (ADR 0049): deterministic phrases or the decide-tier reader's
    # signals. They can only add a flag, never clear one; both hold the thread.
    PROMPT_INJECTION = "prompt_injection"
    SUSPECTED_PHISHING = "suspected_phishing"


class ReferenceKind(StrEnum):
    """Trade references found in a message, matched to orders/shipments by the intake workflow."""

    CONTAINER = "container"
    BILL_OF_LADING = "bill_of_lading"
    BOOKING = "booking"
    INVOICE = "invoice"
    PURCHASE_ORDER = "purchase_order"
    INTERNAL = "internal"  # our own numbering series: EXP-0418, RFQ-0231, PI/26-27/088


class WebhookSource(StrEnum):
    COMPOSIO = "composio"
    CLERK = "clerk"
    # Container tracking providers (ADR 0055).
    TERMINAL49 = "terminal49"
    DCSA = "dcsa"
    FAKE_TRACKING = "fake_tracking"


class WebhookEventStatus(StrEnum):
    RECEIVED = "received"  # verified and recorded, not yet handed on
    ENQUEUED = "enqueued"  # handed to a background task
    PROCESSED = "processed"
    IGNORED = "ignored"  # verified but nothing to do (unknown account, unhandled type)
    FAILED = "failed"


class ImportKind(StrEnum):
    PARTIES = "parties"
    PRODUCTS = "products"
    CONTACTS = "contacts"  # people of existing parties (ADR 0107)


class ImportStatus(StrEnum):
    """Upload -> a person confirms the mapping (rows validated) -> confirm (rows created).
    ADR 0106."""

    MAPPING_PROPOSED = "mapping_proposed"
    VALIDATED = "validated"  # mapping confirmed, rows checked; nothing created yet
    COMPLETED = "completed"  # confirmed at least once; fixed rows can be confirmed again
    FAILED = "failed"


class ImportRowStatus(StrEnum):
    PENDING = "pending"  # uploaded, mapping not confirmed yet
    VALID = "valid"  # passes validation; created on confirm
    INVALID = "invalid"  # has errors; a person fixes it or leaves it out
    DUPLICATE = "duplicate"  # matches an existing record or an earlier row; never created
    CREATED = "created"
    SKIPPED = "skipped"  # empty row


class ImportTemplateFormat(StrEnum):
    XLSX = "xlsx"
    CSV = "csv"
    JSON = "json"  # the field list, for the wizard's map step


class ImportField(StrEnum):
    """Every field an import column can map to. Which apply depends on the import kind."""

    IGNORE = "ignore"
    # parties
    LEGAL_NAME = "legal_name"
    DISPLAY_NAME = "display_name"
    ROLES = "roles"
    COUNTRY = "country"
    TAX_ID = "tax_id"
    EMAIL = "email"
    WEBSITE = "website"
    PHONE = "phone"
    WHATSAPP = "whatsapp"
    CONTACT_NAME = "contact_name"
    ADDRESS_LINE1 = "address_line1"
    ADDRESS_LINE2 = "address_line2"
    CITY = "city"
    REGION = "region"
    POSTAL_CODE = "postal_code"
    DEFAULT_CURRENCY = "default_currency"
    PAYMENT_TERMS_DAYS = "payment_terms_days"
    NOTES = "notes"
    # products
    SKU = "sku"
    NAME = "name"
    DESCRIPTION = "description"
    CATEGORY = "category"
    HS_CODE = "hs_code"
    UNIT = "unit"
    NET_WEIGHT_PER_UNIT = "net_weight_per_unit"
    WEIGHT_UNIT = "weight_unit"
    ORIGIN_COUNTRY = "origin_country"
    DEFAULT_PACKING = "default_packing"
    IS_DG = "is_dg"
    # contacts (with LEGAL_NAME / TAX_ID / COUNTRY naming the party, CONTACT_NAME, EMAIL, PHONE,
    # WHATSAPP and NOTES)
    TITLE = "title"
    IS_PRIMARY = "is_primary"


PARTY_FIELDS: frozenset[ImportField] = frozenset(
    {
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
    }
)

PRODUCT_FIELDS: frozenset[ImportField] = frozenset(
    {
        ImportField.SKU,
        ImportField.NAME,
        ImportField.DESCRIPTION,
        ImportField.CATEGORY,
        ImportField.HS_CODE,
        ImportField.UNIT,
        ImportField.NET_WEIGHT_PER_UNIT,
        ImportField.WEIGHT_UNIT,
        ImportField.ORIGIN_COUNTRY,
        ImportField.DEFAULT_PACKING,
        ImportField.IS_DG,
    }
)

CONTACT_FIELDS: frozenset[ImportField] = frozenset(
    {
        ImportField.LEGAL_NAME,
        ImportField.TAX_ID,
        ImportField.COUNTRY,
        ImportField.CONTACT_NAME,
        ImportField.TITLE,
        ImportField.EMAIL,
        ImportField.PHONE,
        ImportField.WHATSAPP,
        ImportField.IS_PRIMARY,
        ImportField.NOTES,
    }
)

# Columns the mapping must include (every one of them).
REQUIRED_FIELDS: dict[ImportKind, frozenset[ImportField]] = {
    ImportKind.PARTIES: frozenset({ImportField.LEGAL_NAME}),
    ImportKind.PRODUCTS: frozenset({ImportField.SKU, ImportField.NAME}),
    ImportKind.CONTACTS: frozenset({ImportField.CONTACT_NAME}),
}

# Groups of columns the mapping must include at least one of.
REQUIRED_ONE_OF: dict[ImportKind, tuple[frozenset[ImportField], ...]] = {
    ImportKind.PARTIES: (),
    ImportKind.PRODUCTS: (),
    ImportKind.CONTACTS: (frozenset({ImportField.LEGAL_NAME, ImportField.TAX_ID}),),
}

_FIELDS: dict[ImportKind, frozenset[ImportField]] = {
    ImportKind.PARTIES: PARTY_FIELDS,
    ImportKind.PRODUCTS: PRODUCT_FIELDS,
    ImportKind.CONTACTS: CONTACT_FIELDS,
}


def fields_for(kind: ImportKind) -> frozenset[ImportField]:
    return _FIELDS[kind]
