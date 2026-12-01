"""India (IN)."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
)
from app.packs.in_.tax_ids import validate_gstin, validate_iec, validate_pan

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT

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
        DeclarationType("SHIPPING_BILL", "Shipping bill", EXPORT, "ICEGATE"),
        DeclarationType("BILL_OF_ENTRY", "Bill of entry", IMPORT, "ICEGATE"),
    ),
    incentive_programs=(
        IncentiveProgram("RODTEP", "RoDTEP (Remission of Duties and Taxes on Exported Products)"),
        IncentiveProgram("ROSCTL", "RoSCTL (Rebate of State and Central Taxes and Levies)"),
        IncentiveProgram("DRAWBACK", "Duty drawback"),
        IncentiveProgram("ADVANCE_AUTHORISATION", "Advance Authorisation"),
        IncentiveProgram("EPCG", "Export Promotion Capital Goods"),
        IncentiveProgram("IGST_REFUND", "IGST refund on exports"),
        IncentiveProgram("EOU_SEZ", "EOU / SEZ schemes"),
    ),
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
)
