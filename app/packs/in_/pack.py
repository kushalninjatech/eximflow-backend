"""India (IN)."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    TRADE_RECORD_TYPES,
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    RecordRetention,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
)
from app.packs.in_.customs import BILL_OF_ENTRY, SHIPPING_BILL
from app.packs.in_.facts import (
    ADVANCE_FILINGS,
    CALENDAR,
    CUSTOMS_VALUE_RULES,
    E_INVOICE,
    NUMBERING,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.in_.payments import (
    DECLARATION_FIELDS,
    DECLARATION_ONLY,
    DRAWBACK_RULES,
    IGST_REFUND_RULES,
    REALISATION,
    RODTEP_RULES,
)
from app.packs.in_.registrations import REGISTRATIONS
from app.packs.in_.remittance import PARAMETERS, REMITTANCE
from app.packs.in_.tax_ids import validate_gstin, validate_iec, validate_pan

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT

# TODO(verify): legal review. CGST Act s.36 / CGST Rules r.56 (accounts and records kept until 72
# months after the due date of the annual return) and Companies Act 2013 s.128(5) (books of account
# for 8 years); 8 years covers both for trade documents.
_RETENTION = RecordRetention(
    years=8,
    document_types=TRADE_RECORD_TYPES,
    basis="Invoices, shipping bills, transport and bank records: 8 years (GST and Companies Act).",
    sources=(
        "https://cbic-gst.gov.in/gst-acts.html",
        "https://www.mca.gov.in/content/mca/global/en/acts-rules/ebooks/acts.html",
    ),
)

PACK = CountryPack(
    code="IN",
    name="India",
    default_currency="INR",
    fiscal_year_start_month=4,
    tariff=TariffSchedule(name="ITC-HS", import_digits=(8,), export_digits=(8,)),
    tax_ids=(
        TaxIdType(
            "GSTIN",
            "GST identification number",
            validate_gstin,
            TaxIdHolder.BUSINESS,
            ChecksumStatus.VERIFIED,
            "15 characters: state code + PAN + entity + Z + check",
        ),
        TaxIdType(
            "IEC",
            "Importer-Exporter Code",
            validate_iec,
            TaxIdHolder.BUSINESS,
            ChecksumStatus.NONE,
            "10 characters, the firm's PAN",
        ),
        TaxIdType(
            "PAN",
            "Permanent Account Number",
            validate_pan,
            TaxIdHolder.ANY,
            ChecksumStatus.NONE,
            "5 letters, 4 digits, 1 letter",
        ),
    ),
    declarations=(
        DeclarationType("SHIPPING_BILL", "Shipping bill", EXPORT, "ICEGATE", SHIPPING_BILL),
        DeclarationType("BILL_OF_ENTRY", "Bill of entry", IMPORT, "ICEGATE", BILL_OF_ENTRY),
    ),
    incentive_programs=(
        IncentiveProgram(
            "RODTEP",
            "RoDTEP (Remission of Duties and Taxes on Exported Products)",
            rules=RODTEP_RULES,
            declaration_fields=(*DECLARATION_FIELDS, "rodtep_claimed"),
        ),
        IncentiveProgram(
            "ROSCTL",
            "RoSCTL (Rebate of State and Central Taxes and Levies)",
            rules=DECLARATION_ONLY,
        ),
        IncentiveProgram(
            "DRAWBACK",
            "Duty drawback",
            rules=DRAWBACK_RULES,
            declaration_fields=(*DECLARATION_FIELDS, "drawback_claimed"),
        ),
        IncentiveProgram("ADVANCE_AUTHORISATION", "Advance Authorisation", rules=DECLARATION_ONLY),
        IncentiveProgram("EPCG", "Export Promotion Capital Goods", rules=DECLARATION_ONLY),
        IncentiveProgram(
            "IGST_REFUND",
            "IGST refund on exports",
            rules=IGST_REFUND_RULES,
            declaration_fields=(*DECLARATION_FIELDS, "egm_filed"),
        ),
        IncentiveProgram("EOU_SEZ", "EOU / SEZ schemes", rules=DECLARATION_ONLY),
    ),
    realisation=REALISATION,
    customs_systems=("ICEGATE", "SWIFT (Single Window Interface for Facilitating Trade)"),
    notes=(
        "Financial year April-March is mandatory for companies (Companies Act 2013 s.2(41)).",
        "RoDTEP extended to 31 Dec 2026 (DGFT Notification 41/2026-27).",
        "Realisation of export proceeds is evidenced by e-BRC / FIRA.",
    ),
    sources=(
        "https://www.oecd.org/content/dam/oecd/en/topics/policy-issue-focus/aeoi/india-tin.pdf",
        "https://www.dgft.gov.in/CP/?opt=iec-profile-management",
        "https://taxguru.in/dgft/rodtep-scheme-extended-december-31-2026-dta-aa-sez-eou-exports.html",
    ),
    record_retention=_RETENTION,
    registrations=REGISTRATIONS,
    remittance=REMITTANCE,
    parameters=PARAMETERS,
    tax_treatments=TAX_TREATMENTS,
    e_invoice=E_INVOICE,
    retention=RETENTION,
    customs_value=CUSTOMS_VALUE_RULES,
    advance_filings=ADVANCE_FILINGS,
    calendar=CALENDAR,
    residency=RESIDENCY,
    numbering=NUMBERING,
)
