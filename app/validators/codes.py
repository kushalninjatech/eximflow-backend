"""Stable, machine-readable validation codes. The display text for each lives in
`app.core.copy.VALIDATION_MESSAGES` (one entry per code; a test enforces it)."""

from __future__ import annotations

from enum import StrEnum


class ValidationCode(StrEnum):
    REQUIRED = "required"

    # ISO 6346 containers
    CONTAINER_FORMAT = "container.format"
    CONTAINER_CATEGORY = "container.category"
    CONTAINER_CHECK_DIGIT = "container.check_digit"
    CONTAINER_CHECK_DIGIT_TEN = "container.check_digit_ten"
    CONTAINER_TYPE_FORMAT = "container.type_format"
    CONTAINER_TYPE_UNKNOWN = "container.type_unknown"

    # UN/LOCODE
    LOCODE_FORMAT = "locode.format"
    LOCODE_COUNTRY = "locode.country"
    LOCODE_UNKNOWN = "locode.unknown"

    # ISO 3166 / ISO 4217
    COUNTRY_FORMAT = "country.format"
    COUNTRY_UNKNOWN = "country.unknown"
    CURRENCY_FORMAT = "currency.format"
    CURRENCY_UNKNOWN = "currency.unknown"
    CURRENCY_NOT_TRADABLE = "currency.not_tradable"
    CURRENCY_PRECISION = "currency.precision"
    CURRENCY_MISMATCH = "currency.mismatch"

    # HS / national tariff codes
    HS_FORMAT = "hs.format"
    HS_LENGTH = "hs.length"
    HS_CHAPTER = "hs.chapter"
    HS_IMPLAUSIBLE = "hs.implausible"

    # CAS Registry Numbers (chemicals)
    CAS_FORMAT = "cas.format"
    CAS_CHECK_DIGIT = "cas.check_digit"

    # Banking
    IBAN_FORMAT = "iban.format"
    IBAN_COUNTRY = "iban.country"
    IBAN_LENGTH = "iban.length"
    IBAN_BBAN_FORMAT = "iban.bban_format"
    IBAN_CHECKSUM = "iban.checksum"
    BIC_FORMAT = "bic.format"
    BIC_COUNTRY = "bic.country"
    BIC_COUNTRY_MISMATCH = "bic.country_mismatch"
    BIC_TEST = "bic.test"

    # Dangerous goods
    UN_NUMBER_FORMAT = "dg.un_number_format"
    DG_CLASS_FORMAT = "dg.class_format"
    PACKING_GROUP_FORMAT = "dg.packing_group_format"
    DG_UNKNOWN_UN_NUMBER = "dg.unknown_un_number"
    DG_CLASS_MISMATCH = "dg.class_mismatch"
    DG_PACKING_GROUP_MISMATCH = "dg.packing_group_mismatch"
    DG_PACKING_GROUP_NOT_APPLICABLE = "dg.packing_group_not_applicable"
    DG_PACKING_GROUP_REQUIRED = "dg.packing_group_required"

    # Incoterms
    INCOTERM_UNKNOWN = "incoterm.unknown"
    INCOTERM_LEGACY = "incoterm.legacy"
    INCOTERM_PLACE_REQUIRED = "incoterm.place_required"
    INCOTERM_PORT_REQUIRED = "incoterm.port_required"
    INCOTERM_SEA_ONLY = "incoterm.sea_only"
    INCOTERM_CONTAINER_HINT = "incoterm.container_hint"

    # Dates
    ETD_AFTER_ETA = "date.etd_after_eta"
    ISSUE_AFTER_SHIPMENT = "date.issue_after_shipment"
    LC_SHIPMENT_AFTER_EXPIRY = "date.lc_shipment_after_expiry"
    LC_ISSUE_AFTER_SHIPMENT = "date.lc_issue_after_shipment"
    SHIPMENT_AFTER_LC_LATEST = "date.shipment_after_lc_latest"
    PRESENTATION_LATE = "date.presentation_late"
    PRESENTATION_AFTER_EXPIRY = "date.presentation_after_expiry"
    PRESENTATION_BEFORE_SHIPMENT = "date.presentation_before_shipment"

    # Arithmetic
    NOT_DECIMAL = "number.not_decimal"
    NEGATIVE = "number.negative"
    LINE_TOTAL_MISMATCH = "amount.line_total_mismatch"
    INVOICE_TOTAL_MISMATCH = "amount.invoice_total_mismatch"
    FREIGHT_NOT_EXPECTED = "amount.freight_not_expected"
    INSURANCE_NOT_EXPECTED = "amount.insurance_not_expected"
    GROSS_BELOW_NET = "weight.gross_below_net"
    NET_WEIGHT_MISMATCH = "weight.net_mismatch"
    VGM_TOO_LOW = "weight.vgm_too_low"

    # Units
    UNIT_UNKNOWN = "unit.unknown"
    UNIT_AMBIGUOUS = "unit.ambiguous"
    UNIT_INCOMPATIBLE = "unit.incompatible"

    # Contact
    PHONE_INVALID = "contact.phone_invalid"
    PHONE_REGION_REQUIRED = "contact.phone_region_required"
    EMAIL_INVALID = "contact.email_invalid"

    # Tax ids and tariff codes from country packs
    TAX_ID_FORMAT = "tax_id.format"
    TAX_ID_CHECKSUM = "tax_id.checksum"
    TAX_ID_PREFIX = "tax_id.prefix"
    TAX_ID_TYPE_UNKNOWN = "tax_id.type_unknown"
    REGISTRATION_TYPE_UNKNOWN = "registration.type_unknown"
