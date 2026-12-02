"""Pure numbering-template logic: periods (fiscal/calendar year) and rendering.

Template tokens: `{seq:N}` sequence zero-padded to N digits (required, once), `{fy}` fiscal year as
"26-27", `{fyyyy}` as "2026-27", `{yyyy}`, `{yy}`. Everything else is literal (EXP-, PI/, ...).
"""

from __future__ import annotations

import re
from datetime import date

from app.core.constants import NumberingReset

_TOKEN = re.compile(r"\{([a-z]+)(?::(\d{1,2}))?\}")
_KNOWN = {"seq", "fy", "fyyyy", "yyyy", "yy"}


def validate_template(template: str) -> None:
    tokens = _TOKEN.findall(template)
    names = [name for name, _ in tokens]
    unknown = sorted(set(names) - _KNOWN)
    if unknown:
        raise ValueError(f"Unknown placeholder(s): {', '.join(unknown)}.")
    if names.count("seq") != 1:
        raise ValueError("The template needs exactly one {seq:N} placeholder.")
    width = next(w for n, w in tokens if n == "seq")
    if not width or not 1 <= int(width) <= 9:
        raise ValueError("Give the sequence a width from 1 to 9, like {seq:4}.")
    stripped = _TOKEN.sub("", template)
    if "{" in stripped or "}" in stripped:
        raise ValueError("Braces are only allowed around placeholders.")


def fiscal_year_start(today: date, start_month: int) -> int:
    """Calendar year in which the fiscal year containing `today` started."""
    return today.year if today.month >= start_month else today.year - 1


def period_label(reset: NumberingReset, today: date, start_month: int) -> str | None:
    match reset:
        case NumberingReset.NEVER:
            return None
        case NumberingReset.CALENDAR_YEAR:
            return str(today.year)
        case NumberingReset.FISCAL_YEAR:
            start = fiscal_year_start(today, start_month)
            # A January-start fiscal year is a calendar year; label it as one.
            if start_month == 1:
                return str(start)
            return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def render(template: str, seq: int, today: date, start_month: int) -> str:
    fy = fiscal_year_start(today, start_month)
    values = {
        "fy": str(fy) if start_month == 1 else f"{fy % 100:02d}-{(fy + 1) % 100:02d}",
        "fyyyy": str(fy) if start_month == 1 else f"{fy}-{(fy + 1) % 100:02d}",
        "yyyy": str(today.year),
        "yy": f"{today.year % 100:02d}",
    }

    def repl(m: re.Match[str]) -> str:
        name, width = m.group(1), m.group(2)
        if name == "seq":
            return str(seq).zfill(int(width or 1))
        return values[name]

    return _TOKEN.sub(repl, template)


# Defaults every new workspace gets; tenants edit them in Settings.
DEFAULT_SERIES: dict[str, tuple[str, NumberingReset]] = {
    "shipment": ("EXP-{seq:4}", NumberingReset.NEVER),
    "import_shipment": ("IMP-{seq:4}", NumberingReset.NEVER),
    "rfq": ("RFQ-{seq:4}", NumberingReset.NEVER),
    "quotation": ("QT-{yy}-{seq:3}", NumberingReset.CALENDAR_YEAR),
    "proforma": ("PI/{fy}/{seq:3}", NumberingReset.FISCAL_YEAR),
    "sales_order": ("SO/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "purchase_order": ("PO/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "invoice": ("INV/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Credit and debit notes against invoices (ADR 0102).
    "credit_note": ("CN/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "debit_note": ("DN/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "packing_list": ("PL/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Documents drafted from master data (ADR 0052).
    "shipping_instructions": ("SI/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "vgm_declaration": ("VGM/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "coo_application": ("COO/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "dg_declaration": ("DGD/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "insurance_declaration": ("INS/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "lc_presentation": ("LCP/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Bill of exchange (ADR 0095); the bank covering letter keeps `lc_presentation`.
    "bill_of_exchange": ("BOE/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Beneficiary certificate and shipment advice (ADR 0124).
    "beneficiary_certificate": ("BC/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "shipment_advice": ("SA/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Bills lodged with a bank: under an LC, D/P, D/A or direct (ADR 0100).
    "bank_submission": ("BS/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Master records (ADR 0083): `PL` is the packing list's.
    "price_list": ("PRL-{seq:4}", NumberingReset.NEVER),
    # Money paid out to suppliers (ADR 0122).
    "outgoing_payment": ("OP/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Samples sent to buyers and LC terms sheets (ADR 0137).
    "sample": ("SMP-{seq:4}", NumberingReset.NEVER),
    "lc_terms_sheet": ("LTS/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Product quality (ADR 0135): quality checks and the certificates of analysis drafted from them.
    "inspection": ("QC/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "certificate_of_analysis": ("COA/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
}
