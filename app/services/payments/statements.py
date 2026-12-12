"""Bank statement import: CSV, SWIFT MT940 and ISO 20022 CAMT.053 → incoming payment lines (BUILD_PROMPT §13 "Banks").

Pure and deterministic. Only credits become payment lines; debits are counted (`skipped_debits`)
and also returned in `debits` so the statement can be kept whole as a record (#258, ADR 0374).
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

CAMT.053 (ISO 20022 Bank-to-Customer Statement, XML, versions camt.053.001.02 to .13): parsed with
`defusedxml` (no entity expansion, no DTD) and read by local element names so every version's
namespace works. `Document/BkToCstmrStmt/Stmt` (several per file) holds `Acct` (`Id/IBAN` or
`Id/Othr/Id`, `Ccy`), `Bal` and `Ntry`. An `Ntry` has `Amt/@Ccy`, `CdtDbtInd` (CRDT/DBIT), `RvslInd`,
`Sts` (`BOOK`, or `Sts/Cd` from .08 on), `BookgDt`/`ValDt` (`Dt` or `DtTm`), `AcctSvcrRef` and
`NtryDtls/TxDtls` with `Refs/EndToEndId`, `RltdPties/Dbtr/Nm` (`Dbtr/Pty/Nm` from .08 on),
`RmtInf/Ustrd` and `RmtInf/Strd/CdtrRefInf/Ref`; a batched entry carries a `TxDtls/Amt` (or
`AmtDtls/TxAmt/Amt`) per transaction.
Source: ISO 20022 message definitions, camt.053.001 Bank-to-Customer Statement
(https://www.iso20022.org/iso-20022-message-definitions). The catalogue returned 403 to our
fetch on 2026-12-04, so the element paths above are from the published message definitions as we
know them.
TODO(verify): paths are not re-checked against the catalogue (register entry GLOBAL-CAMT053-PATHS).
"""

from __future__ import annotations

import codecs
import csv
import io
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from xml.etree.ElementTree import Element  # types only: parsing goes through defusedxml

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

from app.schemas.statement_rule import StatementCsvRule
from app.services.payments.money import fits_minor_unit


class StatementFormat(StrEnum):
    CSV = "csv"
    MT940 = "mt940"
    CAMT053 = "camt053"


class StatementError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class StatementLine:
    line_no: int
    value_date: date
    amount: Decimal  # always positive; `ParsedStatement.lines` are credits, `.debits` debits
    currency: str
    bank_reference: str | None = None
    customer_reference: str | None = None
    payer_name: str | None = None
    description: str | None = None
    booking_date: date | None = None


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
    # --- #258 the debit lines (same shape; amounts positive) and the statement's balances
    debits: tuple[StatementLine, ...] = ()
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None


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
    if head.startswith("<"):
        return StatementFormat.CAMT053
    if head.startswith(("{1:", ":20:")) or re.search(r"^:61:", text, re.MULTILINE):
        return StatementFormat.MT940
    return StatementFormat.CSV


def parse_statement(
    data: bytes,
    *,
    default_currency: str | None = None,
    rule: StatementCsvRule | None = None,  # --- #266 csv rules
) -> ParsedStatement:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return parse_camt053(data)  # UTF-16 is only meaningful for XML here
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if not text.strip():
        raise StatementError("empty", "The file is empty.")
    detected = detect_format(text)
    if detected is StatementFormat.CAMT053:
        return parse_camt053(data)
    if detected is StatementFormat.MT940:
        return parse_mt940(text)
    return parse_csv(text, default_currency=default_currency, rule=rule)


# ---------------------------------------------------------------- MT940

_TAG = re.compile(r"^:(\d{2}[A-Z]?):(.*)$")
_LINE61 = re.compile(
    r"^(?P<vdate>\d{6})(?P<edate>\d{4})?(?P<mark>RC|RD|C|D)(?P<funds>[A-Z])?"
    r"(?P<amount>\d[\d,]{0,14})(?P<ttype>[A-Z][A-Z0-9]{3})(?P<custref>[^\n]*?)"
    r"(?://(?P<bankref>[^\n]*))?(?:\n(?P<supp>[\s\S]*))?$"
)
_BALANCE = re.compile(r"^(?P<dc>[CD])\d{6}(?P<ccy>[A-Z]{3})(?P<amt>\d[\d,]*)?")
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
    debit_lines: list[StatementLine] = []
    issues: list[StatementIssue] = []
    debits = 0
    opening: Decimal | None = None
    closing: Decimal | None = None
    # a :61: waiting for its :86: (and whether it is a debit)
    pending: tuple[StatementLine, str | None, bool] | None = None
    reported_currency = False

    def flush(info: str | None) -> None:
        nonlocal pending
        if pending is None:
            return
        line, supplementary, is_debit = pending
        payer, description = _info(info) if info else (None, None)
        parts = [p for p in (description, supplementary) if p]
        (debit_lines if is_debit else lines).append(
            StatementLine(
                line_no=line.line_no,
                value_date=line.value_date,
                amount=line.amount,
                currency=line.currency,
                bank_reference=line.bank_reference,
                customer_reference=line.customer_reference,
                payer_name=payer,
                description=_clean(" ".join(parts)) if parts else None,
                booking_date=line.booking_date,
            )
        )
        pending = None

    for f in fields:
        if f.tag == "25":
            account = _clean(f.value)
        elif f.tag in ("60F", "60M"):
            if m := _BALANCE.match(f.value.strip()):
                currency = m["ccy"]
                if opening is None:
                    opening = _balance_amount(m)
        elif f.tag in ("62F", "62M"):
            if m := _BALANCE.match(f.value.strip()):
                closing = _balance_amount(m)
        elif f.tag == "61":
            flush(None)
            m = _LINE61.match(f.value.strip())
            value_date = _yymmdd(m["vdate"]) if m else None
            if m is None or value_date is None:
                issues.append(StatementIssue(f.line_no, "bad_line", "Unreadable :61: line."))
                continue
            is_debit = m["mark"] in ("D", "RC")
            if is_debit:
                debits += 1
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
                    booking_date=_entry_date(m["edate"], value_date),
                ),
                _clean(m["supp"]),
                is_debit,
            )
        elif f.tag == "86":
            flush(f.value)
    flush(None)
    if not issues:  # a line we could not read explains a mismatch already
        issues.extend(_balance_issues(opening, closing, lines, debit_lines))
    return ParsedStatement(
        StatementFormat.MT940,
        account,
        tuple(lines),
        skipped_debits=debits,
        issues=tuple(issues),
        debits=tuple(debit_lines),
        opening_balance=opening,
        closing_balance=closing,
    )


def _balance_issues(
    opening: Decimal | None,
    closing: Decimal | None,
    credits: Sequence[StatementLine],
    debits: Sequence[StatementLine],
) -> list[StatementIssue]:
    """An issue when opening + credits - debits is not the closing balance (both balances given,
    one currency): lines were lost or misread, or the file is not whole."""
    if opening is None or closing is None:
        return []
    everything = [*credits, *debits]
    if len({ln.currency for ln in everything}) > 1:
        return []
    expected = opening + sum((c.amount for c in credits), Decimal(0))
    expected -= sum((d.amount for d in debits), Decimal(0))
    if expected == closing:
        return []
    detail = f"Opening balance and lines give {expected}, the file's closing balance is {closing}."
    return [StatementIssue(0, "balance_mismatch", detail)]


def _balance_amount(m: re.Match[str]) -> Decimal | None:
    """The signed amount of a `:60F:`/`:62F:` balance (debit balances are negative)."""
    if not m["amt"]:
        return None
    try:
        amount = Decimal(m["amt"].replace(",", "."))
    except InvalidOperation:
        return None
    return -amount if m["dc"] == "D" else amount


def _entry_date(mmdd: str | None, value_date: date) -> date | None:
    """The booking date of a `:61:` (MMDD), in the value date's year or the one next to it."""
    if not mmdd:
        return None
    month, day = int(mmdd[:2]), int(mmdd[2:])
    for year in (value_date.year, value_date.year + 1, value_date.year - 1):
        if (found := _date(year, month, day)) is not None and abs((found - value_date).days) < 200:
            return found
    return None


# ---------------------------------------------------------------- CAMT.053

_CAMT_NS = re.compile(
    r"^urn:iso:std:iso:20022:tech:xsd:(?P<msg>camt\.\d{3}\.\d{3})\.(?P<ver>\d{2})$"
)
_CAMT_FIRST, _CAMT_LAST = 2, 13
_PLAIN_AMOUNT = re.compile(r"^\d+(\.\d+)?$")
_NOT_PROVIDED = "NOTPROVIDED"


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _kids(el: Element | None, name: str) -> list[Element]:
    return [] if el is None else [c for c in el if _local(c.tag) == name]


def _at(el: Element | None, *path: str) -> Element | None:
    """First element along a path of local names (any namespace)."""
    for name in path:
        found = _kids(el, name)
        el = found[0] if found else None
        if el is None:
            return None
    return el


def _txt(el: Element | None, *path: str) -> str | None:
    target = _at(el, *path)
    return _clean(target.text) if target is not None else None


def _camt_invalid(detail: str) -> StatementError:
    return StatementError("statement_invalid", detail)


def _camt_date(entry: Element) -> date | None:
    for name in ("ValDt", "BookgDt"):
        raw = _txt(entry, name, "Dt") or _txt(entry, name, "DtTm")
        if raw and (parsed := parse_date(raw[:10])):
            return parsed
    return None


def _camt_status(entry: Element) -> str | None:
    return (_txt(entry, "Sts", "Cd") or _txt(entry, "Sts") or "").upper() or None


def _camt_amount(el: Element | None, fallback_ccy: str | None) -> tuple[Decimal, str] | str:
    """(amount, currency) of an `Amt` element, or the reason it is unusable."""
    if el is None:
        return "Missing amount."
    raw = (el.text or "").strip()
    if not _PLAIN_AMOUNT.match(raw):
        return f"Unreadable amount {raw!r}."
    amount = Decimal(raw)
    currency = (el.get("Ccy") or fallback_ccy or "").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        return f"Unknown currency {currency!r}."
    if amount <= 0:
        return "Amount must be positive."
    if not fits_minor_unit(amount, currency):
        return f"{raw} has more decimals than {currency} allows."
    return amount, currency


@dataclass(frozen=True)
class _Tx:
    amount: Element | None
    payer: str | None
    customer_ref: str | None
    bank_ref: str | None
    description: str | None
    debit: bool = False


def _camt_tx(tx: Element) -> _Tx:
    amount = _at(tx, "Amt")
    if amount is None:
        amount = _at(tx, "AmtDtls", "TxAmt", "Amt")
    e2e = _txt(tx, "Refs", "EndToEndId")
    structured = _txt(tx, "RmtInf", "Strd", "CdtrRefInf", "Ref")
    texts = [t for u in _kids(_at(tx, "RmtInf"), "Ustrd") if (t := _clean(u.text))]
    return _Tx(
        amount=amount,
        payer=_txt(tx, "RltdPties", "Dbtr", "Nm") or _txt(tx, "RltdPties", "Dbtr", "Pty", "Nm"),
        customer_ref=e2e if e2e and e2e.upper() != _NOT_PROVIDED else structured,
        bank_ref=_txt(tx, "Refs", "AcctSvcrRef"),
        debit=(_txt(tx, "CdtDbtInd") or "").upper() == "DBIT",
        description=_clean(" ".join([*texts, *([structured] if structured else []), *_extra(tx)])),
    )


def _extra(tx: Element) -> list[str]:
    return [t] if (t := _txt(tx, "AddtlTxInf")) else []


def _camt_currency(stmt: Element) -> str | None:
    if ccy := _txt(stmt, "Acct", "Ccy"):
        return ccy.upper()
    for bal in _kids(stmt, "Bal"):
        if (amt := _at(bal, "Amt")) is not None and (c := amt.get("Ccy")):
            return c.upper()
    return None


def _camt_root(data: bytes) -> Element:
    try:
        root = fromstring(data, forbid_dtd=True)
    except (DefusedXmlException, ParseError, ValueError) as err:
        raise _camt_invalid("The XML is malformed or uses constructs we don't accept.") from err
    if _local(root.tag) != "Document":
        raise StatementError(
            "statement_unsupported",
            f"This XML is a {_local(root.tag)!r}, not an ISO 20022 message.",
        )
    namespace = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
    m = _CAMT_NS.match(namespace)
    found = m[0].rsplit(":", 1)[-1] if m else (namespace or "no namespace")
    if not m or m["msg"] != "camt.053.001" or not _CAMT_FIRST <= int(m["ver"]) <= _CAMT_LAST:
        raise StatementError(
            "statement_unsupported",
            f"We read camt.053 statements (versions .02 to .13); this file is {found}.",
        )
    return root


def parse_camt053(data: bytes) -> ParsedStatement:
    """ISO 20022 camt.053: booked credits become lines, debits are counted. Several `Stmt`
    blocks are all read; a batched entry gives one line per transaction when each has an amount
    in the entry's currency, none is a debit and they sum to the booked amount. For CAMT,
    `StatementIssue.line_no` (and `StatementLine.line_no`) is the entry's position across all
    `Stmt` blocks, not a line in the file; split lines of one entry share it.
    """
    root = _camt_root(data)
    statements = _kids(_at(root, "BkToCstmrStmt"), "Stmt")
    if not statements:
        raise _camt_invalid("This camt.053 file has no statement (Stmt).")
    accounts: list[str] = []
    lines: list[StatementLine] = []
    debit_lines: list[StatementLine] = []
    issues: list[StatementIssue] = []
    debits = 0
    no = 0
    opening: Decimal | None = None
    closing: Decimal | None = None
    for stmt in statements:
        if opening is None:
            opening = _camt_balance(stmt, ("OPBD", "PRCD"))
        found = _camt_balance(stmt, ("CLBD",))
        closing = found if found is not None else closing
        account = _txt(stmt, "Acct", "Id", "IBAN") or _txt(stmt, "Acct", "Id", "Othr", "Id")
        if account and account not in accounts:
            accounts.append(account)
        stmt_ccy = _camt_currency(stmt)
        for entry in _kids(stmt, "Ntry"):
            no += 1
            if (_txt(entry, "RvslInd") or "").lower() in ("true", "1"):
                issues.append(StatementIssue(no, "reversal_skipped", "A reversal entry."))
                continue
            if (status := _camt_status(entry)) != "BOOK":
                detail = f"Entry status {status or 'missing'}, not booked."
                issues.append(StatementIssue(no, "not_booked", detail))
                continue
            direction = (_txt(entry, "CdtDbtInd") or "").upper()
            if direction == "DBIT":
                debits += 1
                made, problems = _camt_entry_lines(entry, no, stmt_ccy)
                debit_lines.extend(made)
                issues.extend(problems)
                continue
            if direction != "CRDT":
                issues.append(StatementIssue(no, "bad_line", "Missing credit/debit indicator."))
                continue
            made, problems = _camt_entry_lines(entry, no, stmt_ccy)
            lines.extend(made)
            issues.extend(problems)
    if not issues:  # a line we could not read explains a mismatch already
        issues.extend(_balance_issues(opening, closing, lines, debit_lines))
    return ParsedStatement(
        StatementFormat.CAMT053,
        ", ".join(accounts) or None,
        tuple(lines),
        skipped_debits=debits,
        issues=tuple(issues),
        debits=tuple(debit_lines),
        opening_balance=opening,
        closing_balance=closing,
    )


def _camt_balance(stmt: Element, codes: tuple[str, ...]) -> Decimal | None:
    """The signed amount of the first `Bal` whose type code is in `codes`."""
    for bal in _kids(stmt, "Bal"):
        if _txt(bal, "Tp", "CdOrPrtry", "Cd") not in codes:
            continue
        raw = _txt(bal, "Amt")  # a balance may be zero, unlike an entry
        if raw is None or not _PLAIN_AMOUNT.match(raw):
            continue
        amount = Decimal(raw)
        return -amount if (_txt(bal, "CdtDbtInd") or "").upper() == "DBIT" else amount
    return None


def _camt_booking_date(entry: Element) -> date | None:
    raw = _txt(entry, "BookgDt", "Dt") or _txt(entry, "BookgDt", "DtTm")
    return parse_date(raw[:10]) if raw else None


def _camt_parts_add_up(entry: Element, txs: list[_Tx], stmt_ccy: str | None) -> bool:
    """True when every part has an amount in the entry's currency, none is a debit, and the
    parts sum to the booked amount. Anything else stays one line for the whole entry."""
    booked = _camt_amount(_at(entry, "Amt"), stmt_ccy)
    if isinstance(booked, str):
        return False
    total = Decimal(0)
    for tx in txs:
        if tx.debit:
            return False
        part = _camt_amount(tx.amount, stmt_ccy)
        if isinstance(part, str) or part[1] != booked[1]:
            return False
        total += part[0]
    return total == booked[0]


def _camt_entry_lines(
    entry: Element, no: int, stmt_ccy: str | None
) -> tuple[list[StatementLine], list[StatementIssue]]:
    value_date = _camt_date(entry)
    if value_date is None:
        return [], [StatementIssue(no, "bad_date", "Missing or unreadable value date.")]
    txs = [_camt_tx(t) for d in _kids(entry, "NtryDtls") for t in _kids(d, "TxDtls")]
    entry_ref = _txt(entry, "AcctSvcrRef")
    split = len(txs) > 1 and _camt_parts_add_up(entry, txs, stmt_ccy)
    parts: list[_Tx]
    if split:
        parts = txs
    elif len(txs) == 1:
        parts = [replace(txs[0], amount=_at(entry, "Amt"))]
    else:
        texts = [t.description for t in txs if t.description]
        parts = [_Tx(_at(entry, "Amt"), None, None, None, _clean(" ".join(texts)))]
    lines: list[StatementLine] = []
    issues: list[StatementIssue] = []
    for idx, part in enumerate(parts, start=1):
        amount = _camt_amount(part.amount, stmt_ccy)
        if isinstance(amount, str):
            code = "bad_currency" if amount.startswith("Unknown currency") else "bad_amount"
            issues.append(StatementIssue(no, code, amount))
            continue
        bank_ref = part.bank_ref or (f"{entry_ref}/{idx}" if entry_ref and split else entry_ref)
        lines.append(
            StatementLine(
                line_no=no,
                value_date=value_date,
                amount=amount[0],
                currency=amount[1],
                bank_reference=bank_ref,
                customer_reference=part.customer_ref,
                payer_name=part.payer,
                description=part.description,
                booking_date=_camt_booking_date(entry),
            )
        )
    return lines, issues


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


def parse_csv(
    text: str,
    *,
    default_currency: str | None = None,
    rule: StatementCsvRule | None = None,  # --- #266 csv rules
) -> ParsedStatement:
    if rule is not None:  # --- #266 the account's saved column rule instead of header guessing
        from app.services.payments.csv_rules import parse_csv_with_rule

        return parse_csv_with_rule(text, rule, default_currency=default_currency)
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
    debit_lines: list[StatementLine] = []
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
        currency = (cell(row, "currency") or default_currency or "").strip().upper()
        if amount <= 0:
            debits += 1
            if amount < 0 and not re.fullmatch(r"[A-Z]{3}", currency):
                issues.append(
                    StatementIssue(line_no, "bad_currency", f"Unknown currency {currency!r}.")
                )
            elif amount < 0:
                debit_lines.append(
                    StatementLine(
                        line_no=line_no,
                        value_date=value_date,
                        amount=-amount,
                        currency=currency,
                        bank_reference=_clean(cell(row, "reference")),
                        payer_name=_clean(cell(row, "payer")),
                        description=_clean(cell(row, "description")),
                    )
                )
            continue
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
        StatementFormat.CSV,
        account,
        tuple(lines),
        skipped_debits=debits,
        issues=tuple(issues),
        debits=tuple(debit_lines),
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
