"""India: inward remittance messages (IRMs) and the realisation period (ADR 0104, 0105).

IRMs: banks transmit them to DGFT; exporters map them to shipping bills or invoices and generate
e-BRCs (DGFT Trade Notice 33/2023-24). Field shapes from the DGFT eBRC technical specification
v1.3 (`fetchIRMDetails`: irmNumber up to 50 characters, ifscCode 11, remittanceAdCode 7);
purpose codes from its annex 6.1 and the DGFT e-BRC rules page (goods: P0102, P0103, P0104,
P0109; P0101 and P0108 can't be used for an e-BRC).

Realisation periods: RBI notifications under FEMA, verified 2026-12-01 (sources per row).
"""

from __future__ import annotations

import re
from datetime import date

from app.packs.base import PackParameter, PurposeCode, RealisationPeriod, RemittanceScheme

EBRC_RULES = "https://www.dgft.gov.in/CP/?opt=eBRCRules"
TECH_SPEC = "https://content.dgft.gov.in/Website/eBRC%20Technical%20Specs%20Bulk%20Generation.pdf"
TN_33 = (
    "https://content.dgft.gov.in/Website/dgftprod/95f28e2b-6594-4d26-9b2c-8c3e9583a9d6/"
    "TN33%20Pilot%20Launch%20Revamp%20of%20eBRC.pdf"
)

GOODS_PURPOSES = (
    PurposeCode(
        "P0101",
        "Value of export bills negotiated / purchased / discounted (other than Nepal and Bhutan)",
        certificate_eligible=False,
    ),
    PurposeCode(
        "P0102",
        "Realisation of export bills (goods) sent on collection, full invoice value",
        certificate_eligible=True,
    ),
    PurposeCode(
        "P0103",
        "Advance receipts against export contracts, covered later by shipping bills",
        certificate_eligible=True,
    ),
    PurposeCode(
        "P0104",
        "Receipts against export of goods not covered by a shipping bill (transit trade)",
        certificate_eligible=True,
    ),
    PurposeCode(
        "P0108",
        "Goods sold under merchanting / export leg of merchanting trade",
        certificate_eligible=False,
    ),
    PurposeCode(
        "P0109",
        "Export realisation on account of exports to Nepal and Bhutan",
        certificate_eligible=True,
    ),
)

REMITTANCE = RemittanceScheme(
    name="Inward remittance message (IRM)",
    short_name="IRM",
    reference_label="IRM number",
    reference_pattern=re.compile(r"^[A-Za-z0-9/\-]{1,50}$"),
    bank_code_label="IFSC",
    bank_code_pattern=re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$"),
    branch_code_label="AD code",
    # TODO(verify): the specification gives remittanceAdCode 7 characters; customs AD codes
    # registered by exporters are 14 digits (ADR 0078). Both are accepted. eBRC technical
    # specification v1.3 §4.1 (remittanceAdCode) and §4.3 (irmAdCode) give "7 String"; "Length"
    # there is a maximum (irmNumber 50, sample "IBKL14"; exact widths are said in words, e.g. ERR14
    # IFSC "shall be 11 digit") and the samples carry "06037", "DR4", "H6" and "N78", so the IRM
    # form is 1-7 letters or digits (read 2026-12-09). A banker confirms against real IRMs.
    branch_code_pattern=re.compile(r"^([A-Z0-9]{1,7}|\d{14})$"),
    purpose_pattern=re.compile(r"^P\d{4}$"),
    purpose_codes=GOODS_PURPOSES,
    sources=(TN_33, TECH_SPEC, EBRC_RULES),
    notes=(
        "Your bank sends IRMs to DGFT; map each one to the shipping bills or invoices it pays, "
        "then generate the e-BRC on the DGFT portal and import it here.",
    ),
)

_REGS_2015 = "https://www.rbi.org.in/Scripts/BS_FemaNotifications.aspx?Id=10256"
_AMEND_2025 = "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12923&Mode=0"
_AMEND_2026_06 = "https://rbi.org.in/Scripts/NotificationUser.aspx?Id=13467&Mode=0"
_REGS_2026 = "https://rbi.org.in/SCRIPTS/BS_FemaNotifications.aspx?Id=13277"
_AMEND_2026_09 = "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=13714&Mode=0"

PERIODS = (
    RealisationPeriod(
        months=9,
        basis="date of export (FEMA 23(R)/2015-RB, Reg 9)",
        sources=(_REGS_2015,),
        effective_to=date(2025, 11, 13),
    ),
    RealisationPeriod(
        months=15,
        basis="date of export (FEMA 23(R)/(7)/2025-RB, gazetted 14-11-2025)",
        sources=(_AMEND_2025,),
        effective_from=date(2025, 11, 14),
        effective_to=date(2026, 6, 4),
        verify="whether exports made in this window keep 15 months after 05-06-2026 "
        "(no saving clause found)",
    ),
    RealisationPeriod(
        months=9,
        basis="date of export (FEMA 23(R)/(8)/2026-RB, gazetted 05-06-2026)",
        sources=(_AMEND_2026_06,),
        effective_from=date(2026, 6, 5),
        effective_to=date(2026, 9, 30),
    ),
    RealisationPeriod(
        months=9,
        basis="date of shipment (FEMA 23(R)/2026-RB Reg 5, as amended by FEMA 23(R)/(1)/2026-RB)",
        sources=(_REGS_2026, _AMEND_2026_09),
        effective_from=date(2026, 10, 1),
        verify="what 'date of shipment' means (LEO, shipping bill or sailing date); EximFlow "
        "counts from the invoice date, the earliest",
    ),
    RealisationPeriod(
        months=12,
        basis="date of shipment, exports invoiced or settled in INR (FEMA 23(R)/2026-RB Reg 5)",
        sources=(_REGS_2026, _AMEND_2026_09),
        effective_from=date(2026, 10, 1),
        currency="INR",
    ),
)

PARAMETERS = (
    PackParameter(
        key="ebrc_goods_purpose_codes",
        label="Purpose codes an e-BRC for goods can be generated from",
        value=", ".join(p.code for p in GOODS_PURPOSES if p.certificate_eligible),
        sources=(EBRC_RULES,),
        effective_from=date(2024, 3, 26),
        applies_to="IRMs for exports of goods",
    ),
    PackParameter(
        key="ebrc_excluded_purpose_codes",
        label="Purpose codes that can't be used for an e-BRC",
        value=", ".join(p.code for p in GOODS_PURPOSES if not p.certificate_eligible),
        sources=(EBRC_RULES,),
        effective_from=date(2024, 3, 26),
        applies_to="IRMs",
    ),
    PackParameter(
        key="ebrc_self_certification",
        label="e-BRCs are generated by the exporter from bank IRMs",
        value="yes",
        sources=(TN_33,),
        effective_from=date(2023, 11, 15),
        applies_to="IRMs dated after the bank's cut-off date",
    ),
)
