"""Bank statement import: CSV and SWIFT MT940 → incoming payment lines (BUILD_PROMPT §13 "Banks").

Pure and deterministic. Only credits become payment lines (debits are counted and skipped).
A malformed line is reported as an issue with its line number and never stops the rest; a file
with no recognisable structure raises `StatementError`.

MT940 (SWIFT MT 940 customer statement): fields `:20:` reference, `:25:` account, `:60F:/:60M:`
opening balance (gives the currency), `:61:` statement line, `:86:` information to the account
owner (free text, or `?NN` sub-fields as German banks send them, or `/CODE/` SWIFT-style codes).
`:61:` = value date YYMMDD, optional entry date MMDD, mark (C, D, RC, RD), optional funds code,
amount with a decimal comma, transaction type (N + 3), customer reference, `//` bank reference,
optional supplementary details on the next line.

CSV: the header row is found among the first rows by column names (value date / date, amount or
credit + debit, currency, reference, description, payer). Dates are day-first or ISO; amounts take
either decimal separator. Statements exported in month-first dates are refused row by row rather
than guessed.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum


class StatementFormat(StrEnum):
    CSV = "csv"
    MT940 = "mt940"


class StatementError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class StatementLine:
    line_no: int
    value_date: date
    amount: Decimal  # always positive: credits only
    currency: str
    bank_reference: str | None = None
    customer_reference: str | None = None
    payer_name: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class StatementIssue:
    line_no: int
    code: str
    detail: str


@dataclass(frozen=True)
class ParsedStatement:
    format: StatementFormat
    account: str | None
    lines: tuple[StatementLine, ...]
    skipped_debits: int = 0
    issues: tuple[StatementIssue, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------- values

_MONTHS = {
    m: i
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}
_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_DAY_FIRST = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
_COMPACT = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_NAMED = re.compile(r"^(\d{1,2})[\s\-]([A-Za-z]{3})[A-Za-z]*[\s\-,]+(\d{4})$")


def _date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(raw: str) -> date | None:
    """ISO (2026-11-30), day-first (30/11/2026, 30.11.2026), compact (20261130) or named month
    (30-Nov-2026). Anything else, or an impossible date, is None."""
    s = raw.strip()
    if m := _ISO.match(s):
        return _date(int(m[1]), int(m[2]), int(m[3]))
    if m := _DAY_FIRST.match(s):
        return _date(int(m[3]), int(m[2]), int(m[1]))
    if m := _COMPACT.match(s):
        return _date(int(m[1]), int(m[2]), int(m[3]))
    if (m := _NAMED.match(s)) and (month := _MONTHS.get(m[2].lower())):
        return _date(int(m[3]), month, int(m[1]))
    return None


_CRDR = re.compile(r"\s*\b(CR|DR)\.?$", re.IGNORECASE)
_NOISE = re.compile(r"[A-Za-z$€£¥₹\s\u00a0']")
_PLAIN = re.compile(r"^\d+(\.\d+)?$")


def _normalise_separators(s: str) -> str | None:
    commas, dots = s.count(","), s.count(".")
    if commas and dots:
        decimal_sep, thousands = (",", ".") if s.rfind(",") > s.rfind(".") else (".", ",")
        return s.replace(thousands, "").replace(decimal_sep, ".")
    if commas:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", s):
            return s.replace(",", "")
        return s.replace(",", ".") if commas == 1 else None
    if dots > 1:
        return s.replace(".", "") if re.fullmatch(r"\d{1,3}(\.\d{3})+", s) else None
    return s


def parse_amount(raw: str) -> Decimal | None:
    """`1,234.56`, `1.234,56`, `1234,56`, `(99.10)`, `-5`, `USD 10`, `10.00 DR` → Decimal (signed).
    Ambiguous or non-numeric text is None."""
    s = raw.strip()
    if not s:
        return None
    negative = False
    if m := _CRDR.search(s):
        negative = m[1].upper() == "DR"
        s = s[: m.start()]
    s = s.strip()
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    s = _NOISE.sub("", s)
    if s.startswith(("-", "+")):
        negative, s = negative or s[0] == "-", s[1:]
    elif s.endswith("-"):
        negative, s = True, s[:-1]
    if not s or not s[0].isdigit():
        return None
    normalised = _normalise_separators(s)
    if normalised is None or not _PLAIN.match(normalised):
        return None
    try:
        value = Decimal(normalised)
    except InvalidOperation:  # pragma: no cover - the pattern above rules it out
        return None
    return -value if negative else value


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = " ".join(value.split())
    return text or None


# ---------------------------------------------------------------- format detection


def detect_format(text: str) -> StatementFormat:
    head = text.lstrip()
    if head.startswith(("{1:", ":20:")) or re.search(r"^:61:", text, re.MULTILINE):
        return StatementFormat.MT940
    return StatementFormat.CSV


def parse_statement(data: bytes, *, default_currency: str | None = None) -> ParsedStatement:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if not text.strip():
        raise StatementError("empty", "The file is empty.")
    if detect_format(text) is StatementFormat.MT940:
        return parse_mt940(text)
    return parse_csv(text, default_currency=default_currency)


# ---------------------------------------------------------------- MT940

_TAG = re.compile(r"^:(\d{2}[A-Z]?):(.*)$")
_LINE61 = re.compile(
    r"^(?P<vdate>\d{6})(?P<edate>\d{4})?(?P<mark>RC|RD|C|D)(?P<funds>[A-Z])?"
    r"(?P<amount>\d[\d,]{0,14})(?P<ttype>[A-Z][A-Z0-9]{3})(?P<custref>[^\n]*?)"
    r"(?://(?P<bankref>[^\n]*))?(?:\n(?P<supp>[\s\S]*))?$"
)
_BALANCE = re.compile(r"^[CD]\d{6}(?P<ccy>[A-Z]{3})")
_SUBFIELD = re.compile(r"\?(\d{2})")
_SWIFT_CODE = re.compile(r"/([A-Z]{3,4})/([^/]*)")


@dataclass
class _Field:
    tag: str
    value: str
    line_no: int


def _fields(text: str) -> list[_Field]:
    fields: list[_Field] = []
    for no, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if m := _TAG.match(line):
            fields.append(_Field(m[1], m[2], no))
        elif line.startswith("-") and line.strip("-} ") == "":
            continue
        elif fields:
            fields[-1].value += "\n" + line
    return fields


def _info(text: str) -> tuple[str | None, str | None]:
    """(payer name, description) from a `:86:` field."""
    flat = text.replace("\n", "")
    if _SUBFIELD.search(flat):
        parts = _SUBFIELD.split(flat)
        sub: dict[int, str] = {}
        for code, value in zip(parts[1::2], parts[2::2], strict=True):
            sub[int(code)] = sub.get(int(code), "") + value
        purpose = " ".join(v.strip() for k, v in sorted(sub.items()) if 20 <= k <= 29)
        payer = " ".join(sub[k].strip() for k in (32, 33) if k in sub)
        return _clean(payer), _clean(purpose)
    codes = {m[1]: m[2] for m in _SWIFT_CODE.finditer(flat)}
    if codes:
        return _clean(codes.get("NAME")), _clean(codes.get("REMI") or flat)
    return None, _clean(text)


def _yymmdd(raw: str) -> date | None:
    yy, mm, dd = int(raw[:2]), int(raw[2:4]), int(raw[4:6])
    return _date(1900 + yy if yy > 79 else 2000 + yy, mm, dd)


def parse_mt940(text: str) -> ParsedStatement:
    fields = _fields(text)
    if not any(f.tag == "61" for f in fields):
        raise StatementError("mt940_no_lines", "This MT940 file has no statement lines (:61:).")
    account: str | None = None
    currency: str | None = None
    lines: list[StatementLine] = []
    issues: list[StatementIssue] = []
    debits = 0
    pending: tuple[StatementLine, str | None] | None = None  # a :61: waiting for its :86:
    reported_currency = False

    def flush(info: str | None) -> None:
        nonlocal pending
        if pending is None:
            return
        line, supplementary = pending
        payer, description = _info(info) if info else (None, None)
        parts = [p for p in (description, supplementary) if p]
        lines.append(
            StatementLine(
                line_no=line.line_no,
                value_date=line.value_date,
                amount=line.amount,
                currency=line.currency,
                bank_reference=line.bank_reference,
                customer_reference=line.customer_reference,
                payer_name=payer,
                description=_clean(" ".join(parts)) if parts else None,
            )
        )
        pending = None

    for f in fields:
        if f.tag == "25":
            account = _clean(f.value)
        elif f.tag in ("60F", "60M"):
            if m := _BALANCE.match(f.value.strip()):
                currency = m["ccy"]
        elif f.tag == "61":
            flush(None)
            m = _LINE61.match(f.value.strip())
            value_date = _yymmdd(m["vdate"]) if m else None
            if m is None or value_date is None:
                issues.append(StatementIssue(f.line_no, "bad_line", "Unreadable :61: line."))
                continue
            if m["mark"] in ("D", "RC"):
                debits += 1
                continue
            if currency is None:
                if not reported_currency:
                    issues.append(
                        StatementIssue(f.line_no, "no_currency", "No opening balance currency.")
                    )
                    reported_currency = True
                continue
            custref = _clean(m["custref"])
            pending = (
                StatementLine(
                    line_no=f.line_no,
                    value_date=value_date,
                    amount=Decimal(m["amount"].replace(",", ".")),
                    currency=currency,
                    bank_reference=_clean(m["bankref"]),
                    customer_reference=None if custref == "NONREF" else custref,
                ),
                _clean(m["supp"]),
            )
        elif f.tag == "86":
            flush(f.value)
    flush(None)
    return ParsedStatement(
        StatementFormat.MT940, account, tuple(lines), skipped_debits=debits, issues=tuple(issues)
    )


# ---------------------------------------------------------------- CSV

_ALIASES: dict[str, tuple[str, ...]] = {
    "value_date": ("value date", "valuedate", "value dt"),
    "date": (
        "date",
        "transaction date",
        "txn date",
        "booking date",
        "posting date",
        "tran date",
    ),
    "amount": ("amount", "transaction amount", "amt"),
    "credit": ("credit", "credit amount", "deposit", "deposits", "cr", "paid in"),
    "debit": ("debit", "debit amount", "withdrawal", "withdrawals", "dr", "paid out"),
    "direction": ("type", "dr/cr", "cr/dr", "debit/credit", "indicator", "d/c", "c/d"),
    "currency": ("currency", "ccy", "curr", "currency code"),
    "reference": (
        "reference",
        "bank reference",
        "ref",
        "ref no",
        "transaction id",
        "transaction reference",
        "utr",
        "cheque/ref no",
    ),
    "description": (
        "description",
        "narrative",
        "narration",
        "details",
        "remarks",
        "particulars",
        "remittance information",
    ),
    "payer": (
        "payer",
        "payer name",
        "remitter",
        "remitter name",
        "ordering customer",
        "counterparty",
        "from",
    ),
}
_ACCOUNT_LABELS = frozenset({"account", "account number", "account no", "account no."})
HEADER_SCAN_ROWS = 15


def _norm(header: str) -> str:
    return " ".join(header.strip().lower().replace("_", " ").split())


def _columns(row: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for idx, cell in enumerate(row):
        name = _norm(cell)
        for key, aliases in _ALIASES.items():
            if name in aliases and key not in found:
                found[key] = idx
    return found


def _is_header(cols: dict[str, int]) -> bool:
    has_date = "value_date" in cols or "date" in cols
    return has_date and ("amount" in cols or "credit" in cols)


def _dialect(text: str) -> type[csv.Dialect] | csv.Dialect:
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def parse_csv(text: str, *, default_currency: str | None = None) -> ParsedStatement:
    reader = csv.reader(io.StringIO(text), _dialect(text))
    account: str | None = None
    cols: dict[str, int] | None = None
    header_line = 0
    rows: list[tuple[int, list[str]]] = []
    for row in reader:
        if cols is None:
            if reader.line_num > HEADER_SCAN_ROWS:
                break
            if len(row) >= 2 and _norm(row[0]) in _ACCOUNT_LABELS:
                account = _clean(row[1])
            candidate = _columns(row)
            if _is_header(candidate):
                cols, header_line = candidate, reader.line_num
            continue
        rows.append((reader.line_num, row))
    if cols is None:
        raise StatementError(
            "csv_no_header",
            "We couldn't find the header row (a date column and an amount or credit column).",
        )
    if "currency" not in cols and default_currency is None:
        issue = StatementIssue(header_line, "no_currency", "No currency column; choose one.")
        return ParsedStatement(StatementFormat.CSV, account, (), issues=(issue,))

    def cell(row: list[str], key: str) -> str:
        idx = cols.get(key) if cols else None
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    lines: list[StatementLine] = []
    issues: list[StatementIssue] = []
    debits = 0
    for line_no, row in rows:
        if not any(c.strip() for c in row):
            continue
        raw_date = cell(row, "value_date") or cell(row, "date")
        value_date = parse_date(raw_date)
        if value_date is None:
            issues.append(StatementIssue(line_no, "bad_date", f"Unreadable date {raw_date!r}."))
            continue
        amount = _row_amount(row, cell)
        if amount is None:
            issues.append(StatementIssue(line_no, "bad_amount", "Unreadable amount."))
            continue
        if amount <= 0:
            debits += 1
            continue
        currency = (cell(row, "currency") or default_currency or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            issues.append(
                StatementIssue(line_no, "bad_currency", f"Unknown currency {currency!r}.")
            )
            continue
        lines.append(
            StatementLine(
                line_no=line_no,
                value_date=value_date,
                amount=amount,
                currency=currency,
                bank_reference=_clean(cell(row, "reference")),
                payer_name=_clean(cell(row, "payer")),
                description=_clean(cell(row, "description")),
            )
        )
    return ParsedStatement(
        StatementFormat.CSV, account, tuple(lines), skipped_debits=debits, issues=tuple(issues)
    )


def _row_amount(row: list[str], cell: Callable[[list[str], str], str]) -> Decimal | None:
    """Signed amount of a row: credits positive, debits negative."""
    if credit := cell(row, "credit"):
        value = parse_amount(credit)
        return None if value is None else abs(value)
    if debit := cell(row, "debit"):
        value = parse_amount(debit)
        return None if value is None else -abs(value)
    value = parse_amount(cell(row, "amount"))
    if value is None:
        return None
    return -abs(value) if cell(row, "direction").upper().startswith("D") else value
