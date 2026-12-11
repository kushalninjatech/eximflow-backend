"""The filed export declaration read from its document, mapped to a declaration (#648, ADR 0720).

Pure and deterministic: no AI, no I/O. Document reading (or the person typing the fields, the
manual twin) has already stored the document's fields; this module maps them to the generic
declaration (number, date, office, values, lines) and, for India, to the shipping bill's own
fields. Each value it sets names the field it came from; each mapped value it couldn't set is
listed as not read.

The fields come from an outside file: their values are data, mapped and shown, never
interpreted beyond the mapping below. The pack validates the result before anything is stored.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Final

from app.core.document_constants import FieldDataType, FieldNormalizer
from app.core.field_normalizers import NormalizationError, normalize
from app.packs.customs import DeclarationSchema
from app.packs.in_.customs import DRAWBACK_SCHEMES, IGST_REFUND_MATCH_FIELDS
from app.packs.in_.gstr1 import IN_GSTR1
from app.rules.checks import normalize as n
from app.validators.units import UNITS, normalize_unit

INDIA: Final = "IN"
LINE_KEYS: Final = (
    "line.description",
    "line.hs_code",
    "line.quantity",
    "line.amount",
    "line.scheme_code",
    "line.duty_remission_amount",
    "line.drawback_amount",
    "line.drawback_serial_no",
)
_GENERIC_LINE_KEYS: Final = frozenset(LINE_KEYS[:4])
_TWO_DP: Final = Decimal("0.01")
_WORD: Final = re.compile(r"[A-Z]+")


@dataclass(frozen=True, slots=True)
class StoredField:
    """One stored document field, with its first evidence quote (when read)."""

    id: uuid.UUID
    field_key: str
    row_index: int | None
    value_text: str | None
    normalized: object
    status: str
    quote: str | None = None
    page: int | None = None


@dataclass(frozen=True, slots=True)
class Source:
    path: str
    field_key: str
    row_index: int | None
    document_field_id: uuid.UUID
    status: str
    value_text: str | None
    quote: str | None
    page: int | None


@dataclass(frozen=True, slots=True)
class MappedLine:
    line_no: int
    row_index: int
    # description, tariff_code, quantity, quantity_unit, value: only those read.
    values: Mapping[str, object]
    data: Mapping[str, object]
    # The unit as printed (e.g. KGS), for showing a difference as the document wrote it.
    unit_text: str | None = None


@dataclass(frozen=True, slots=True)
class MappedDeclaration:
    header: Mapping[str, object]  # the generic fields read (number, declaration_date, …)
    data: Mapping[str, object]  # the pack's own fields (IN: igst_status, iec, …)
    lines: tuple[MappedLine, ...]
    sources: tuple[Source, ...]
    not_read: tuple[str, ...]
    # Header fields of the document the declaration doesn't hold (invoice.number, goods.*), as
    # read: compared with the invoice.
    extra: Mapping[str, StoredField] = field(default_factory=dict)

    @property
    def igst_status(self) -> object:
        return self.data.get("igst_status")


# ---------------------------------------------------------------- value readers


def _norm_or(f: StoredField, normalizer: FieldNormalizer, kind: FieldDataType) -> object:
    """The stored normalised form; else the printed text normalised here (None when it can't
    be read as what the field holds)."""
    if f.normalized is not None:
        return f.normalized
    try:
        return normalize(normalizer, kind, f.value_text)
    except NormalizationError:
        return None


def _decimal(value: object) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        value = value.get("amount", value.get("value"))
        if value is None:
            return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _money(f: StoredField) -> Decimal | None:
    number = _decimal(_norm_or(f, FieldNormalizer.MONEY, FieldDataType.MONEY))
    return _two_dp(number) if number is not None else None


def _number(f: StoredField) -> Decimal | None:
    return _decimal(_norm_or(f, FieldNormalizer.DECIMAL, FieldDataType.NUMBER))


def _two_dp(number: Decimal) -> Decimal:
    """Two decimals unless more are significant (12400.0000 -> 12400.00, 1.2345 kept)."""
    reduced = number.normalize()
    exponent = reduced.as_tuple().exponent
    if isinstance(exponent, int) and exponent >= -2:
        return number.quantize(_TWO_DP)
    return reduced


def amount_text(number: Decimal) -> str:
    return format(_two_dp(number), "f")


def _date(f: StoredField) -> date | None:
    value = _norm_or(f, FieldNormalizer.ISO_DATE, FieldDataType.DATE)
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _text(f: StoredField) -> str | None:
    """The printed text, else the normalised form when it is text."""
    for value in (f.value_text, f.normalized):
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())
    return None


def _code(f: StoredField) -> str | None:
    """Upper case, no spaces (normalised first: the registry's code normalisers do this)."""
    for value in (f.normalized, f.value_text):
        if isinstance(value, str) and value.strip():
            return "".join(value.upper().split())
    return None


def _digits(f: StoredField) -> str | None:
    for value in (f.normalized, f.value_text):
        if isinstance(value, str):
            digits = "".join(c for c in value if c.isdigit())
            if digits:
                return digits
    return None


def _quantity(f: StoredField) -> tuple[Decimal | None, str | None]:
    """(value, unit as printed) from the unit-aware form."""
    value = _norm_or(f, FieldNormalizer.UNIT_AWARE, FieldDataType.NUMBER)
    if isinstance(value, dict):
        unit = value.get("unit_text") or value.get("unit")
        return _decimal(value.get("value")), str(unit).strip().upper() if unit else None
    return _decimal(value), None


def unit_code(unit_text: str | None) -> str | None:
    """The UN/ECE Rec 20 code of a printed unit (KGS -> KGM, MTS -> TNE, PCS -> H87); None
    when the unit is unknown or ambiguous."""
    if not unit_text:
        return None
    result = normalize_unit(unit_text)
    return result.value if result.ok and result.value in UNITS else None


def igst_status(basis: str | None) -> str | None:
    """The export tax basis as printed: LUT -> lut, bond -> bond, payment of IGST -> igst_paid."""
    if not basis:
        return None
    words = set(_WORD.findall(basis.upper()))
    if "LUT" in words:
        return "lut"
    if "BOND" in words:
        return "bond"
    if words & {"PAYMENT", "PAID"}:
        return "igst_paid"
    return None


def refund_match_fields(country: str, data: Mapping[str, object]) -> frozenset[str]:
    """The field keys whose difference from the invoice holds up the export tax refund (IN: the
    IGST refund, only for a shipping bill on payment of IGST)."""
    if country.strip().upper() == INDIA and data.get("igst_status") == "igst_paid":
        return IGST_REFUND_MATCH_FIELDS
    return frozenset()


# ---------------------------------------------------------------- GSTR-1 side (#955)


@dataclass(frozen=True, slots=True)
class GstLine:
    """One GSTR-1 Table 6A line of the shipping bill, as uploaded (#864)."""

    invoice_number: str
    taxable_value: Decimal | None
    tax_amount: Decimal | None
    tax_id: str
    upload_id: uuid.UUID | None = None
    tax_paid: bool = True


@dataclass(frozen=True, slots=True)
class GstAmountDifference:
    kind: str  # "igst_amount" or "taxable_value"
    shipping_bill: Decimal
    gstr1: Decimal


def gst_lines_of(lines: Sequence[GstLine], gstin: str | None) -> list[GstLine]:
    """The lines to compare, from `lines` newest upload first: only the exporter's GSTIN's when
    it is known (never another registration's), every GSTIN's in the pooled case (`gstin` None);
    per GSTIN only the latest upload that holds the shipping bill, so one bill in two uploads is
    not counted twice."""
    wanted = gstin.strip().upper() if gstin else None
    latest: dict[str, uuid.UUID | None] = {}
    out: list[GstLine] = []
    for ln in lines:
        tax_id = ln.tax_id.strip().upper()
        if wanted is not None and tax_id != wanted:
            continue
        if latest.setdefault(tax_id, ln.upload_id) == ln.upload_id:
            out.append(ln)
    return out


def gst_invoice_number(sb_invoice_number: str | None, lines: Sequence[GstLine]) -> str | None:
    """The GST invoice number the shipping bill's is compared with (SB005): the line that equals
    it when one does, else the first line's (a difference to show)."""
    if not lines:
        return None
    if sb_invoice_number:
        key = n.alnum_upper(sb_invoice_number)
        for ln in lines:
            if n.alnum_upper(ln.invoice_number) == key:
                return ln.invoice_number
    return lines[0].invoice_number


def gst_amount_differences(
    igst_amount: Decimal | None, taxable_value: Decimal | None, lines: Sequence[GstLine]
) -> list[GstAmountDifference]:
    """Where the shipping bill's IGST amount or taxable value differs from the GSTR-1 lines' sum
    by more than the return's tolerance. The refund is paid on the lower amount."""
    out: list[GstAmountDifference] = []
    for kind, sb, theirs in (
        ("igst_amount", igst_amount, [ln.tax_amount for ln in lines]),
        ("taxable_value", taxable_value, [ln.taxable_value for ln in lines]),
    ):
        known = [v for v in theirs if v is not None]
        if sb is None or not known:
            continue
        total = sum(known, Decimal(0))
        if abs(sb - total) > IN_GSTR1.tax_tolerance:
            out.append(GstAmountDifference(kind, sb, total))
    return out


# ---------------------------------------------------------------- mapping


class _Builder:
    def __init__(self) -> None:
        self.sources: list[Source] = []
        self.not_read: list[str] = []

    def source(self, path: str, f: StoredField) -> None:
        self.sources.append(
            Source(
                path=path,
                field_key=f.field_key,
                row_index=f.row_index,
                document_field_id=f.id,
                status=f.status,
                value_text=f.value_text,
                quote=f.quote,
                page=f.page,
            )
        )

    def put(
        self, out: dict[str, object], key: str, path: str, f: StoredField | None, value: object
    ) -> bool:
        if f is None or value is None or value == "":
            self.not_read.append(path)
            return False
        out[key] = value
        self.source(path, f)
        return True


def propose(
    country: str, type_schema: DeclarationSchema, fields: Sequence[StoredField]
) -> MappedDeclaration:
    """The declaration the document's fields describe: header, the pack's data (IN only), the
    lines (row order, numbered from 1), where each value came from and what wasn't read."""
    india = country.strip().upper() == INDIA
    header_fields: dict[str, StoredField] = {}
    rows: dict[int, dict[str, StoredField]] = defaultdict(dict)
    for stored in fields:
        key = stored.field_key
        if stored.row_index is None:
            header_fields.setdefault(key, stored)
        elif key in LINE_KEYS and (india or key in _GENERIC_LINE_KEYS):
            rows[stored.row_index].setdefault(key, stored)
    b = _Builder()
    get = header_fields.get

    header: dict[str, object] = {}
    f: StoredField | None = get("customs.declaration_number")
    number = _code(f) if f is not None else None
    b.put(header, "number", "number", f, number)
    f = get("customs.declaration_date")
    b.put(header, "declaration_date", "declaration_date", f, _date(f) if f else None)
    f = get("customs.office")
    b.put(header, "customs_office", "customs_office", f, _code(f) if f else None)
    if type_schema.value_basis:
        header["value_basis"] = type_schema.value_basis  # the pack's constant: no source
    f = get("invoice.currency")
    b.put(header, "currency", "currency", f, _code(f) if f else None)
    f = get("customs.value")
    b.put(header, "value", "value", f, _money(f) if f else None)
    f = get("customs.exchange_rate")
    b.put(header, "exchange_rate", "exchange_rate", f, _number(f) if f else None)
    f = get("customs.value_local")
    b.put(header, "base_value", "base_value", f, _money(f) if f else None)

    lines = tuple(
        _line(b, n, index, row, india)
        for n, (index, row) in enumerate(sorted(rows.items()), start=1)
    )
    data: dict[str, object] = _india_data(b, header_fields, lines) if india else {}
    used = {
        "customs.declaration_number",
        "customs.declaration_date",
        "customs.office",
        "invoice.currency",
        "customs.value",
        "customs.exchange_rate",
        "customs.value_local",
    }
    if india:
        used |= {
            "shipper.customs_id",
            "shipper.tax_id",
            "shipper.bank_code",
            "customs.export_tax_basis",
            "customs.export_tax_amount",
        }
    extra = {k: v for k, v in header_fields.items() if k not in used}
    return MappedDeclaration(
        header=header,
        data=data,
        lines=lines,
        sources=tuple(b.sources),
        not_read=tuple(dict.fromkeys(b.not_read)),
        extra=extra,
    )


def _line(
    b: _Builder, line_no: int, row_index: int, row: Mapping[str, StoredField], india: bool
) -> MappedLine:
    prefix = f"lines.{line_no}"
    values: dict[str, object] = {}
    f = row.get("line.description")
    b.put(values, "description", f"{prefix}.description", f, _text(f) if f else None)
    f = row.get("line.hs_code")
    b.put(values, "tariff_code", f"{prefix}.tariff_code", f, _digits(f) if f else None)
    f = row.get("line.quantity")
    qty, unit_text = _quantity(f) if f is not None else (None, None)
    unit = unit_code(unit_text)
    if f is not None and qty is not None and unit is not None:
        values["quantity"] = qty
        values["quantity_unit"] = unit
        b.source(f"{prefix}.quantity", f)
        b.source(f"{prefix}.quantity_unit", f)
    else:
        b.not_read += [f"{prefix}.quantity", f"{prefix}.quantity_unit"]
    f = row.get("line.amount")
    b.put(values, "value", f"{prefix}.value", f, _money(f) if f else None)
    data: dict[str, object] = {}
    if india:
        dp = f"{prefix}.data"
        f = row.get("line.scheme_code")
        scheme = _code(f) if f is not None else None
        b.put(data, "scheme_code", f"{dp}.scheme_code", f, scheme)
        f = row.get("line.duty_remission_amount")
        rodtep = _money(f) if f is not None else None
        if b.put(
            data,
            "rodtep_amount",
            f"{dp}.rodtep_amount",
            f,
            amount_text(rodtep) if rodtep is not None else None,
        ):
            assert f is not None
            assert rodtep is not None
            data["rodtep"] = rodtep > 0
            b.source(f"{dp}.rodtep", f)
        f = row.get("line.drawback_amount")
        drawback = _money(f) if f is not None else None
        b.put(
            data,
            "drawback_amount",
            f"{dp}.drawback_amount",
            f,
            amount_text(drawback) if drawback is not None else None,
        )
        claims = drawback is not None and drawback > 0
        by_scheme = scheme in DRAWBACK_SCHEMES
        if drawback is not None or by_scheme:
            data["drawback"] = claims or by_scheme
            reason = row.get("line.drawback_amount") if claims or not by_scheme else None
            reason = reason or row.get("line.scheme_code")
            assert reason is not None
            b.source(f"{dp}.drawback", reason)
        f = row.get("line.drawback_serial_no")
        b.put(
            data,
            "drawback_serial_no",
            f"{dp}.drawback_serial_no",
            f,
            _code(f) if f is not None else None,
        )
    return MappedLine(
        line_no=line_no, row_index=row_index, values=values, data=data, unit_text=unit_text
    )


def _india_data(
    b: _Builder, fields: Mapping[str, StoredField], lines: Sequence[MappedLine]
) -> dict[str, object]:
    data: dict[str, object] = {}
    get = fields.get
    for key, field_key in (("iec", "shipper.customs_id"), ("gstin", "shipper.tax_id")):
        f = get(field_key)
        b.put(data, key, f"data.{key}", f, _code(f) if f is not None else None)
    f = get("shipper.bank_code")
    b.put(data, "ad_code", "data.ad_code", f, _digits(f) if f is not None else None)
    f = get("customs.export_tax_basis")
    status = igst_status(_text(f)) if f is not None else None
    b.put(data, "igst_status", "data.igst_status", f, status)
    if status == "igst_paid":
        f = get("customs.export_tax_amount")
        amount = _money(f) if f is not None else None
        b.put(
            data,
            "igst_amount",
            "data.igst_amount",
            f,
            amount_text(amount) if amount is not None else None,
        )
    reason = next((ln for ln in lines if ln.data.get("drawback") is True), None)
    if reason is not None:
        data["sb_type"] = "drawback"
        source = next(s for s in b.sources if s.path == f"lines.{reason.line_no}.data.drawback")
        b.sources.append(
            Source(
                path="data.sb_type",
                field_key=source.field_key,
                row_index=source.row_index,
                document_field_id=source.document_field_id,
                status=source.status,
                value_text=source.value_text,
                quote=source.quote,
                page=source.page,
            )
        )
    else:
        b.not_read.append("data.sb_type")
    return data
