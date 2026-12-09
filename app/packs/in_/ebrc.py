"""India: reading e-BRC (electronic Bank Realisation Certificate) data a person uploads (ADR 0104).

Since DGFT Trade Notice 33/2023-24 exporters self-certify e-BRCs from the IRMs their banks send to
DGFT. Two shapes are read:

- the unencrypted `fetchEBRCDetails` response of the DGFT eBRC technical specification v1.3 §5.6.2
  (`eBRCNumber`, `eBRCDate`, `eBRCStatus`, `billNo`, `sbCumInvoiceNumber`, `sbCumInvoiceDate`,
  `realisedValueFCC`, `currencyCode`, `realizationDt`, `brcUtilStatus`; dates `ddMMyyyy`),
  as JSON or as a spreadsheet with those column names;
- a spreadsheet with the labels printed on the e-BRC ("Bank Realisation Certificate No.",
  "Shipping Bill / Invoice No.", "Total Realised Value", "Currency of Realisation", ...).

TODO(verify): DGFT doesn't publish the columns of its bulk-download file; check these aliases
against a real download (the exporter user guide v1.2, read 2026-12-09, lists none). Which of
"Total" and "Net realised value" compares with the money received is also unconfirmed: the user
guide makes the total the sum of the IRMs and the net the FOB value less commission, discount,
insurance, freight and other deductions; the API's `realisedValueFCC` is used when present, then
the total.

Pure: strings in, checked rows and per-line issues out. Dates are day-first (Indian usage).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation

from app.core.payment_constants import CertificateStatus
from app.packs.base import (
    CertificateFormat,
    CertificateFormatError,
    CertificateParse,
    CertificateRow,
    RowIssue,
)
from app.validators.iso import minor_units, validate_currency

SOURCES = (
    "https://content.dgft.gov.in/Website/eBRC%20Technical%20Specs%20Bulk%20Generation.pdf",
    "https://content.dgft.gov.in/Website/Exporter_manual_e-BR_%20v1.1.pdf",
    "https://content.dgft.gov.in/Website/dgftprod/95f28e2b-6594-4d26-9b2c-8c3e9583a9d6/"
    "TN33%20Pilot%20Launch%20Revamp%20of%20eBRC.pdf",
)
MAX_TEXT = 64

# Field -> header aliases (normalised: lower case, letters and digits only), most specific first.
ALIASES: dict[str, tuple[str, ...]] = {
    "number": (
        "ebrcnumber",
        "ebrcno",
        "brcnumber",
        "brcno",
        "bankrealisationcertificateno",
        "bankrealisationcertificatenumber",
        "bankrealizationcertificateno",
        "bankrealizationcertificatenumber",
    ),
    "issued_on": ("ebrcdate", "brcdate", "ebrcissuedate", "brcissuedate", "date"),
    "status": ("ebrcstatus", "brcstatus"),
    "bill_ref": ("billno", "billidno", "billid", "billnumber"),
    "declaration_ref": (
        "sbcuminvoicenumber",
        "shippingbillinvoiceno",
        "shippingbillinvoicenumber",
        "shippingbillsoftexinvoiceno",
        "shippingbillsoftexinvoicenumber",
        "shippingbillno",
        "shippingbillnumber",
        "sbno",
        "sbnumber",
    ),
    "declaration_date": (
        "sbcuminvoicedate",
        "shippingbillinvoicedate",
        "shippingbillsoftexinvoicedate",
        "shippingbilldate",
        "sbdate",
    ),
    "port_code": ("portcode", "shippingbillport", "port"),
    "amount": (
        "realisedvaluefcc",
        "realizedvaluefcc",
        "realisedvalueinfcc",
        "realizedvalueinfcc",
        "totalrealisedvalue",
        "totalrealizedvalue",
        "realisedvalue",
        "realizedvalue",
        "netrealisedvalue",
        "netrealizedvalue",
    ),
    "currency": (
        "currencycode",
        "currencyofrealisation",
        "currencyofrealization",
        "realisationcurrency",
        "realizationcurrency",
        "realisationfcc",
        "realizationfcc",
        "currency",
    ),
    "realised_on": (
        "realizationdt",
        "realisationdt",
        "realisationdate",
        "realizationdate",
        "dateofrealisationofmoneybybank",
        "dateofrealizationofmoneybybank",
        "dateofrealisation",
        "dateofrealization",
    ),
    "utilisation": (
        "brcutilstatus",
        "brcutilisationstatus",
        "brcutilizationstatus",
        "utilisationstatus",
        "utilizationstatus",
    ),
}
REQUIRED = ("number", "issued_on", "amount", "currency", "realised_on")

_NON_ALNUM = re.compile(r"[^a-z0-9]")
_FLOAT_TAIL = re.compile(r"^(\d+)\.0+$")
_AMOUNT = re.compile(r"^\d+(\.\d+)?$")
_DMY = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
_D_MON_Y = re.compile(r"^(\d{1,2})[- ]([A-Za-z]{3})[- ](\d{4})$")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ][0-9:.]+)?$")
_MONTHS = {
    m: n
    for n, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        start=1,
    )
}
_ACTIVE = frozenset({"", "f", "a", "active", "fresh", "amended"})
_CANCELLED = frozenset({"c", "cancelled", "canceled"})


def _norm(header: str) -> str:
    return _NON_ALNUM.sub("", header.lower())


def _columns(headers: Sequence[str]) -> dict[str, int]:
    """Field -> column index. Each column serves one field; the first alias present wins."""
    normalised = [_norm(h) for h in headers]
    taken: set[int] = set()
    found: dict[str, int] = {}
    for field, aliases in ALIASES.items():
        for alias in aliases:
            index = next(
                (i for i, h in enumerate(normalised) if h == alias and i not in taken), None
            )
            if index is not None:
                found[field] = index
                taken.add(index)
                break
    return found


def parse_date(text: str) -> date | None:
    """Day-first dates: ddMMyyyy, dd-mm-yyyy (also / and .), dd-Mon-yyyy, or ISO (spreadsheet
    cells). None when the text isn't a real date."""
    value = text.strip()
    try:
        if value.isdigit() and len(value) == 8:
            return date(int(value[4:]), int(value[2:4]), int(value[:2]))
        if m := _DMY.match(value):
            return date(int(m[3]), int(m[2]), int(m[1]))
        if m := _D_MON_Y.match(value):
            month = _MONTHS.get(m[2].lower())
            return date(int(m[3]), month, int(m[1])) if month else None
        if m := _ISO.match(value):
            return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
    return None


def _reference(text: str | None) -> str | None:
    if text is None or not text.strip():
        return None
    value = " ".join(text.split())
    # JSON numbers read exactly still carry a ".0" (the specification's own sample does).
    if m := _FLOAT_TAIL.match(value):
        return m[1]
    return value


class _LineError(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _amount(text: str, currency: str) -> Decimal:
    value = text.strip().replace(",", "")
    if not _AMOUNT.match(value):
        raise _LineError("bad_amount", f"{text.strip()!r} isn't an amount")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:  # pragma: no cover - the pattern already refused it
        raise _LineError("bad_amount", f"{text.strip()!r} isn't an amount") from exc
    places = minor_units(currency)
    exponent = amount.as_tuple().exponent
    decimals = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    if amount <= 0 or (places is not None and decimals > places):
        raise _LineError("bad_amount", f"{text.strip()} isn't a valid {currency} amount")
    return amount


def _row(
    line_no: int, cells: Sequence[str | None], columns: dict[str, int], headers: Sequence[str]
) -> CertificateRow:
    def cell(field: str) -> str | None:
        index = columns.get(field)
        if index is None or index >= len(cells):
            return None
        value = cells[index]
        return value.strip() if value is not None and value.strip() else None

    def required(field: str) -> str:
        value = cell(field)
        if value is None:
            label = headers[columns[field]] if field in columns else field
            raise _LineError("missing_value", f"{label} is empty")
        return value

    def a_date(field: str, text: str) -> date:
        found = parse_date(text)
        if found is None:
            raise _LineError("bad_date", f"{headers[columns[field]]}: {text!r} isn't a date")
        return found

    def limited(value: str | None, field: str) -> str | None:
        if value is not None and len(value) > MAX_TEXT:
            raise _LineError("too_long", f"{headers[columns[field]]} is too long")
        return value

    for field in REQUIRED:
        required(field)
    number = limited(" ".join(required("number").split()), "number")
    assert number is not None
    currency = required("currency").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency) or not validate_currency(currency, tradable=True).ok:
        raise _LineError("bad_currency", f"{currency} isn't an ISO 4217 currency")
    status_text = (cell("status") or "").lower()
    if status_text in _CANCELLED:
        status = CertificateStatus.CANCELLED
    elif status_text in _ACTIVE:
        status = CertificateStatus.ACTIVE
    else:
        raise _LineError("status_unknown", f"status {cell('status')!r} isn't known")
    declaration_ref = limited(_reference(cell("declaration_ref")), "declaration_ref")
    bill_ref = limited(_reference(cell("bill_ref")), "bill_ref")
    if declaration_ref is None and bill_ref is None:
        raise _LineError("no_reference", "neither a shipping bill nor a bill number is given")
    declaration_text = cell("declaration_date")
    port = cell("port_code")
    utilisation = cell("utilisation")
    raw = {
        headers[i]: value.strip()
        for i, value in enumerate(cells)
        if i < len(headers) and value is not None and value.strip()
    }
    return CertificateRow(
        line_no=line_no,
        number=number,
        issued_on=a_date("issued_on", required("issued_on")),
        status=status,
        currency=currency,
        amount=_amount(required("amount"), currency),
        realised_on=a_date("realised_on", required("realised_on")),
        declaration_ref=declaration_ref,
        declaration_date=a_date("declaration_date", declaration_text) if declaration_text else None,
        bill_ref=bill_ref,
        port_code=limited(port.upper(), "port_code") if port else None,
        utilisation=utilisation[:24] if utilisation else None,
        raw=raw,
    )


def read_ebrc(
    headers: Sequence[str], rows: Sequence[tuple[int, Sequence[str | None]]]
) -> CertificateParse:
    columns = _columns(headers)
    missing = [f for f in REQUIRED if f not in columns]
    if "declaration_ref" not in columns and "bill_ref" not in columns:
        missing.append("declaration_ref or bill_ref")
    if missing:
        raise CertificateFormatError(
            "columns_missing",
            "no column for " + ", ".join(missing) + " (expected the DGFT e-BRC fields)",
        )
    out: list[CertificateRow] = []
    issues: list[RowIssue] = []
    seen: set[str] = set()
    for line_no, cells in rows:
        try:
            row = _row(line_no, cells, columns, headers)
        except _LineError as err:
            issues.append(RowIssue(line_no, err.code, err.detail))
            continue
        key = row.number.upper()
        if key in seen:
            issues.append(RowIssue(line_no, "duplicate_in_file", f"{row.number} appears twice"))
            continue
        seen.add(key)
        out.append(row)
    return CertificateParse(tuple(out), tuple(issues))


EBRC_FORMAT = CertificateFormat(
    name="e-BRC",
    reader=read_ebrc,
    completes_stage="ebrc_issued",
    sources=SOURCES,
    notes=(
        "Upload the e-BRC details from the DGFT portal; matched certificates complete the "
        "realisation. Nothing is filed for you.",
    ),
)
