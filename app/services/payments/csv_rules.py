"""Apply a saved statement column rule to a bank's CSV export (#266).

Pure and deterministic. The rule names the columns, the date format and the decimal separator,
so no guessing is left; a file missing a named column is refused up front (`RuleColumnsError`).
A malformed row is an issue with its line number and never stops the rest, like the header
detection in `statements.parse_csv` (which delegates here when it is given a rule).
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from app.core.copy.statement_rules import STATEMENT_RULES
from app.core.exceptions import UnprocessableError
from app.schemas.statement_rule import StatementCsvRule
from app.services.payments.statements import (
    _ACCOUNT_LABELS,
    HEADER_SCAN_ROWS,
    ParsedStatement,
    StatementError,
    StatementFormat,
    StatementIssue,
    StatementLine,
    _clean,
    _dialect,
    _norm,
    detect_format,
)

_STRPTIME = {
    "DD/MM/YYYY": "%d/%m/%Y",
    "YYYY-MM-DD": "%Y-%m-%d",
    "MM/DD/YYYY": "%m/%d/%Y",
    "DD.MM.YYYY": "%d.%m.%Y",
}
_CRDR = re.compile(r"\s*\b(CR|DR)\.?$", re.IGNORECASE)
# Currency words and symbols are noise only at the ends: "USD 10" reads, "1x2.00" does not.
_ENDS = re.compile(r"^[A-Za-z$€£¥₹\s]+|[A-Za-z$€£¥₹\s]+$")
_INNER = re.compile(r"[\s']")
_AMOUNT = {
    ".": re.compile(r"^(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$"),
    ",": re.compile(r"^(\d{1,3}(\.\d{3})+|\d+)(,\d+)?$"),
}


class AmbiguousRowError(ValueError):
    """A row with both a credit and a debit amount."""


class RuleColumnsError(StatementError):
    """The file lacks columns the rule names."""

    def __init__(self, missing: list[str]) -> None:
        super().__init__("statement_rule_columns", ", ".join(missing))
        self.missing = missing


def validate_rule(rule: StatementCsvRule) -> None:
    """422 `statement_rule_invalid` unless the rule names exactly one of an amount column or a
    credit and debit pair."""
    pair = (rule.credit_column, rule.debit_column)
    if rule.amount_column is not None and any(pair):
        reason = "reason_amount_and_pair"
    elif rule.amount_column is None and not all(pair):
        reason = "reason_amount_or_pair"
    elif rule.credit_column is not None and _same(rule.credit_column, rule.debit_column):
        reason = "reason_same_column"
    else:
        return
    raise rule_invalid(reason)


def rule_invalid(reason_key: str) -> UnprocessableError:
    reason = STATEMENT_RULES[reason_key]
    return UnprocessableError(
        STATEMENT_RULES["statement_rule_invalid"].format(reason=reason),
        details={"code": "statement_rule_invalid", "reason": reason_key},
    )


def _read(text: str, delimiter: str | None) -> list[tuple[int, list[str]]]:
    reader = (
        csv.reader(io.StringIO(text), _dialect(text))
        if delimiter is None
        else csv.reader(io.StringIO(text), delimiter=delimiter)
    )
    return [(reader.line_num, row) for row in reader]


def _numbered_rows(text: str, rule: StatementCsvRule) -> list[tuple[int, list[str]]]:
    """The file's rows split the way the rule's header row splits: a preamble of a different
    width above the header confuses delimiter sniffing, so the delimiter that finds the rule's
    date column on the header row wins."""
    for delimiter in (None, ";", ",", "\t", "|"):
        rows = _read(text, delimiter)
        if len(rows) > rule.skip_rows and _norm(rule.date_column) in {
            _norm(c) for c in rows[rule.skip_rows][1]
        }:
            return rows
    return _read(text, None)


def csv_account_hint(data: bytes) -> str | None:
    """The account a CSV names above its header (`Account;<number or IBAN>`), read without any
    column rule; None for other formats or when the file names none."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if detect_format(text) is not StatementFormat.CSV:
        return None
    for delimiter in (None, ";", ",", "\t", "|"):
        for line_no, row in _read(text, delimiter):
            if line_no > HEADER_SCAN_ROWS:
                break
            if len(row) >= 2 and _norm(row[0]) in _ACCOUNT_LABELS:
                return _clean(row[1])
    return None


def saved_rule(account: object) -> StatementCsvRule | None:
    """The rule stored on a company bank account row; None when there is none (or one an older
    shape stored that no longer reads)."""
    stored = getattr(account, "statement_csv_rule", None)
    if not stored:
        return None
    try:
        return StatementCsvRule.model_validate(stored)
    except ValidationError:
        return None


def rule_columns_error(err: RuleColumnsError) -> UnprocessableError:
    return UnprocessableError(
        STATEMENT_RULES["statement_rule_columns"].format(columns=", ".join(err.missing)),
        details={"code": "statement_rule_columns", "columns": err.missing},
    )


def _same(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and _norm(a) == _norm(b)


def _named(rule: StatementCsvRule) -> list[str]:
    names = [rule.date_column, rule.amount_column, rule.credit_column, rule.debit_column]
    names += [rule.counterparty_column, rule.currency_column, *rule.reference_columns]
    seen: dict[str, str] = {}
    for name in names:
        if name is not None:
            seen.setdefault(_norm(name), name)
    return list(seen.values())


def parse_date_as(raw: str, date_format: str) -> date | None:
    token = raw.strip().split("T")[0].split(" ")[0]
    try:
        return datetime.strptime(token, _STRPTIME[date_format]).date()  # noqa: DTZ007
    except (ValueError, KeyError):
        return None


def parse_amount_as(raw: str, separator: str) -> Decimal | None:
    """A signed amount written with `separator` as the decimal mark (the other mark is the
    thousands mark). Text that doesn't fit that is None, never guessed."""
    s = raw.strip()
    if not s:
        return None
    negative = False
    if m := _CRDR.search(s):  # "10.00 DR" is a debit, "10.00 CR" a credit
        negative = m[1].upper() == "DR"
        s = s[: m.start()]
    s = s.strip()
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    s = _INNER.sub("", _ENDS.sub("", s))
    if s.startswith(("-", "+")):
        negative, s = negative or s[0] == "-", s[1:]
    elif s.endswith("-"):
        negative, s = True, s[:-1]
    if not _AMOUNT[separator].match(s):
        return None
    thousands = "," if separator == "." else "."
    s = s.replace(thousands, "").replace(",", ".") if separator == "," else s.replace(",", "")
    try:
        value = Decimal(s)
    except InvalidOperation:  # pragma: no cover - the pattern above rules it out
        return None
    return -value if negative else value


def parse_csv_with_rule(
    text: str, rule: StatementCsvRule, *, default_currency: str | None = None
) -> ParsedStatement:
    validate_rule(rule)
    numbered = _numbered_rows(text, rule)
    rows = [row for _, row in numbered]
    # `skip_rows` physical rows above the header (the bank's preamble).
    if len(rows) <= rule.skip_rows:
        raise StatementError(
            "csv_no_header",
            STATEMENT_RULES["statement_rule_file"].format(
                detail="there is no header row after the skipped rows"
            ),
        )
    account: str | None = None
    for row in rows[: rule.skip_rows]:
        if len(row) >= 2 and _norm(row[0]) in _ACCOUNT_LABELS:
            account = _clean(row[1])
    header = rows[rule.skip_rows]
    header_line = numbered[rule.skip_rows][0]
    index: dict[str, int] = {}
    for idx, name in enumerate(header):
        index.setdefault(_norm(name), idx)
    missing = [n for n in _named(rule) if _norm(n) not in index]
    if missing:
        raise RuleColumnsError(missing)

    def col(name: str | None) -> int | None:
        return None if name is None else index[_norm(name)]

    c_date, c_amount = col(rule.date_column), col(rule.amount_column)
    c_credit, c_debit = col(rule.credit_column), col(rule.debit_column)
    c_payer, c_currency = col(rule.counterparty_column), col(rule.currency_column)
    c_refs = [index[_norm(n)] for n in rule.reference_columns]

    def cell(row: list[str], idx: int | None) -> str:
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    if c_currency is None and default_currency is None:
        issue = StatementIssue(header_line, "no_currency", "No currency column; choose one.")
        return ParsedStatement(StatementFormat.CSV, account, (), issues=(issue,))

    lines: list[StatementLine] = []
    debit_lines: list[StatementLine] = []
    issues: list[StatementIssue] = []
    debits = 0
    for line_no, row in numbered[rule.skip_rows + 1 :]:
        if not any(c.strip() for c in row):
            continue
        raw_date = cell(row, c_date)
        value_date = parse_date_as(raw_date, rule.date_format)
        if value_date is None:
            issues.append(StatementIssue(line_no, "bad_date", f"Unreadable date {raw_date!r}."))
            continue
        try:
            amount = _signed(row, rule, cell, c_amount, c_credit, c_debit)
        except AmbiguousRowError:
            issues.append(
                StatementIssue(line_no, "ambiguous_amount", "Both a credit and a debit amount.")
            )
            continue
        if amount is None:
            issues.append(StatementIssue(line_no, "bad_amount", "Unreadable amount."))
            continue
        currency = (cell(row, c_currency) or default_currency or "").strip().upper()
        if amount == 0:
            debits += 1
            continue
        if not re.fullmatch(r"[A-Z]{3}", currency):
            if amount < 0:
                debits += 1
            issues.append(
                StatementIssue(line_no, "bad_currency", f"Unknown currency {currency!r}.")
            )
            continue
        line = StatementLine(
            line_no=line_no,
            value_date=value_date,
            amount=abs(amount),
            currency=currency,
            payer_name=_clean(cell(row, c_payer)),
            description=_clean(" ".join(v for i in c_refs if (v := cell(row, i)))),
        )
        if amount < 0:
            debits += 1
            debit_lines.append(line)
        else:
            lines.append(line)
    return ParsedStatement(
        StatementFormat.CSV,
        account,
        tuple(lines),
        skipped_debits=debits,
        issues=tuple(issues),
        debits=tuple(debit_lines),
    )


def _signed(
    row: list[str],
    rule: StatementCsvRule,
    cell: Callable[[list[str], int | None], str],
    c_amount: int | None,
    c_credit: int | None,
    c_debit: int | None,
) -> Decimal | None:
    """Credits positive, debits negative; None when the amount can't be read."""
    sep = rule.decimal_separator
    if c_amount is not None:
        value = parse_amount_as(cell(row, c_amount), sep)
        if value is None:
            return None
        return value if rule.sign == "credit_positive" else -value
    credit, debit = cell(row, c_credit), cell(row, c_debit)
    credit_value = parse_amount_as(credit, sep) if credit else None
    debit_value = parse_amount_as(debit, sep) if debit else None
    if (credit and credit_value is None) or (debit and debit_value is None):
        return None
    if credit_value and debit_value:
        raise AmbiguousRowError
    if credit_value:
        return abs(credit_value)
    if debit_value:
        return -abs(debit_value)
    return Decimal(0) if credit or debit else None
