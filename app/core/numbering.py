"""Pure numbering-template logic: periods (fiscal/calendar year) and rendering.

Template tokens: `{seq:N}` sequence zero-padded to N digits (required, once), `{fy}` fiscal year as
"26-27", `{fyyyy}` as "2026-27", `{yyyy}`, `{yy}`. Everything else is literal (EXP-, PI/, ...).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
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
    # Buying and stock (ADRs 0139-0141).
    "goods_receipt": ("GRN/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "lot": ("LOT-{yy}-{seq:5}", NumberingReset.CALENDAR_YEAR),
    "vendor_bill": ("VB/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    # Product quality (ADR 0135): quality checks and the certificates of analysis drafted from them.
    "inspection": ("QC/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
    "certificate_of_analysis": ("COA/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR),
}
# --- #236 fx contracts: forward contracts booked with a bank (ADR 0373).
DEFAULT_SERIES["fx_contract"] = ("FWD/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- #318 claims: quality, quantity, transit and credit claims (ADR 0378).
DEFAULT_SERIES["claim"] = ("CLM/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)


# ---------------------------------------------------------------- numbers kept by an import


@dataclass(frozen=True)
class SeriesState:
    """A numbering series as stored: its template, reset, next value and current period."""

    template: str
    reset: NumberingReset
    next_value: int
    period_label: str | None


_TOKEN_PATTERNS = {
    "fy": r"(?P<fy>\d{2}-\d{2}|\d{4})",
    "fyyyy": r"(?P<fyyyy>\d{4}-\d{2}|\d{4})",
    "yyyy": r"(?P<yyyy>\d{4})",
    "yy": r"(?P<yy>\d{2})",
}


def _number_pattern(template: str) -> tuple[re.Pattern[str], int]:
    parts: list[str] = []
    width = 1
    pos = 0
    for m in _TOKEN.finditer(template):
        parts.append(re.escape(template[pos : m.start()]))
        name = m.group(1)
        if name == "seq":
            width = int(m.group(2) or 1)
            parts.append(r"(?P<seq>\d+)")
        else:
            parts.append(_TOKEN_PATTERNS[name] if f"(?P<{name}>" not in "".join(parts) else r"\d+")
        pos = m.end()
    parts.append(re.escape(template[pos:]))
    return re.compile("".join(parts), re.IGNORECASE), width


def _number_year(m: re.Match[str], reset: NumberingReset) -> int | None:
    """The period (its first calendar year) a matched number belongs to, as the reset counts
    periods; None when the template doesn't say."""
    groups = m.groupdict()
    if reset is NumberingReset.FISCAL_YEAR:
        for name in ("fy", "fyyyy"):
            value = groups.get(name)
            if value:
                head = value.split("-", 1)[0]
                return 2000 + int(head) if len(head) == 2 else int(head)
        return None
    if groups.get("yyyy"):
        return int(groups["yyyy"])
    if groups.get("yy"):
        return 2000 + int(groups["yy"])
    return None


def could_issue(
    series: SeriesState, number: str, *, today: date, fiscal_year_start_month: int
) -> bool:
    """Whether the series could still issue `number` (ADR 0112 §4): it matches the template and
    is at or above the next value of the current period, or belongs to a later period. A number
    an import keeps must not, or a later record would collide with it."""
    pattern, width = _number_pattern(series.template)
    m = pattern.fullmatch(number.strip())
    if m is None:
        return False
    digits = m.group("seq")
    # The series writes `str(seq).zfill(width)`: never fewer digits, never extra leading zeros.
    if len(digits) < width or (len(digits) > width and digits.startswith("0")):
        return False
    seq = int(digits)
    if series.reset is NumberingReset.NEVER:
        return seq >= series.next_value
    current_label = period_label(series.reset, today, fiscal_year_start_month)
    current_year = (
        fiscal_year_start(today, fiscal_year_start_month)
        if series.reset is NumberingReset.FISCAL_YEAR
        else today.year
    )
    year = _number_year(m, series.reset)
    if year is None:
        # The template doesn't name the period, so every period issues these numbers again.
        return True
    if year != current_year:
        return year > current_year
    next_value = series.next_value if series.period_label == current_label else 1
    return seq >= next_value


# --- #283 realisation requests: extension, write-off and reduction requests (ADR 0375).
DEFAULT_SERIES["realisation_request"] = ("RRQ/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #283


# --- #274 container load plan (ADR 0356)
DEFAULT_SERIES["container_load_plan"] = ("CLP/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #274


# --- #235 supplier rfqs: requests for quotation sent to suppliers (`rfq` is customer enquiries).
DEFAULT_SERIES["supplier_rfq"] = ("RFQ-{yy}-{seq:4}", NumberingReset.CALENDAR_YEAR)


# --- #294 returns: goods the buyer rejected (ADR 0413).
DEFAULT_SERIES["return"] = ("RET-{yy}-{seq:4}", NumberingReset.CALENDAR_YEAR)
# --- end #294


# --- #324 package labels (ADR 0360)
DEFAULT_SERIES["package_labels"] = ("LBL-{yy}-{seq:4}", NumberingReset.CALENDAR_YEAR)
# --- end #324


# --- #308 cases: complaints and requests from buyers and suppliers (CASE-26-0001).
DEFAULT_SERIES["case"] = ("CASE-{yy}-{seq:4}", NumberingReset.CALENDAR_YEAR)


# --- #301 job work: material sent out for processing (ADR 0414).
DEFAULT_SERIES["job_work"] = ("JW-{yy}-{seq:4}", NumberingReset.CALENDAR_YEAR)
# --- end #301


# --- #646 customs invoice and SLI (ADR 0710)
DEFAULT_SERIES["customs_invoice"] = ("CUI/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
DEFAULT_SERIES["shipper_letter_of_instruction"] = ("SLI/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #646


# --- #678 shipper declarations (ADR 0710)
DEFAULT_SERIES["non_hazardous_declaration"] = ("NHD/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
DEFAULT_SERIES["wood_packaging_declaration"] = ("WPD/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #678 shipper declarations


# --- #679 pack documents: export value declaration (ADR 0710)
DEFAULT_SERIES["export_value_declaration"] = ("EVD/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #679

# --- #252 insurance declarations: the declaration's own reference (the INS document keeps
# `insurance_declaration`).
DEFAULT_SERIES["insurance_declaration_ref"] = ("INSD/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #252


# --- #291 rrq letter (ADR 0375)
DEFAULT_SERIES["realisation_request_letter"] = ("RRL/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #291 rrq letter


# --- #680 CB_AUTH and AD_LETTER (ADR 0710)
DEFAULT_SERIES["customs_broker_authority"] = ("CBA/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
DEFAULT_SERIES["ad_bank_letter"] = ("ADL/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #680


# --- #258 bank statements as records (ADR 0374)
DEFAULT_SERIES["bank_statement"] = ("BST/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR)
# --- end #258
