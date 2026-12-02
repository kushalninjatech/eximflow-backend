"""Compare a buyer's purchase order with the quotation it answers (ADR 0136). Pure: no I/O.

Deterministic rules, each with a fixed severity:

| Code | Severity | When |
|---|---|---|
| currency, incoterm, payment_method | blocking | the PO states a different one |
| incoterm_place, payment_terms | warning | the wording differs (case, spacing, punctuation ignored) |
| line_not_quoted | blocking | a PO line matches no quoted line |
| line_product | blocking | a PO line mapped to a quoted line names another product |
| line_unit | blocking / info | units that don't convert / do convert (compared after conversion) |
| line_price_lower | blocking | the PO price per unit is below the quoted one |
| line_price_higher | info | above it (the buyer pays more; check it) |
| line_quantity | warning | the quantity differs |
| line_not_ordered | warning | a quoted line has no PO line (a part order) |
| line_matched_by_position | info | a PO line without product or code was matched by its position |
| line_amount, total | warning | the PO's own arithmetic doesn't add up |
| latest_ship_date | warning / info | earlier than the order's / the order has none |
| partial_shipment, transhipment | warning | the PO prohibits what the order allows |
| document_not_planned | warning | a document the PO asks for isn't among those planned |
| document_unknown | warning | a document we can't recognise |
| marking | info | marking instructions to follow |
| quotation_expired | warning | the PO is dated after the quotation's validity |

Lines are matched, in order: a person's mapping (`quotation_line_no`), the same product, the buyer's
item code equal to our SKU, the same description, and only for PO lines that name no product or
code, the next unmatched quoted line by position. Money is compared exactly (`Decimal`); a line
amount is quantity x price rounded once to the currency's minor unit (ADR 0023).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.core import copy
from app.core.sell_constants import BaselineKind, DifferenceCode, DifferenceSeverity
from app.rules.lc.mt700 import document_type_of
from app.validators.units import IncompatibleUnitsError, convert

C = DifferenceCode
B, W, INFO = DifferenceSeverity.BLOCKING, DifferenceSeverity.WARNING, DifferenceSeverity.INFO
PRICE_QUANTUM = Decimal("0.0001")
# Document codes that name the same document in the rule packs, the LC parser and the registry.
_SAME_DOCUMENT: dict[str, str] = {"SDS": "MSDS", "BL_DRAFT": "BL", "SWB": "BL"}
_PUNCT = re.compile(r"[^\w%/]+", re.UNICODE)
_SPACE_PERCENT = re.compile(r"\s+%")
# Names the LC parser doesn't know, checked first.
_EXTRA_DOCUMENTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("BL", re.compile(r"\bSEA ?WAY ?BILLS?\b|\bSWB\b", re.IGNORECASE)),
)


@dataclass(frozen=True, slots=True)
class Terms:
    currency: str | None = None
    incoterm: str | None = None
    incoterm_place: str | None = None
    payment_terms: str | None = None
    payment_method: str | None = None
    latest_ship_date: date | None = None
    partial_shipment_allowed: bool | None = None
    transhipment_allowed: bool | None = None


@dataclass(frozen=True, slots=True)
class Line:
    line_no: int
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal | None = None
    product_id: uuid.UUID | None = None
    # Baseline: our SKU. PO: the buyer's item code.
    code: str | None = None
    # PO only: the amount the PO prints, and a person's mapping to a quoted line.
    amount: Decimal | None = None
    quotation_line_no: int | None = None


@dataclass(frozen=True, slots=True)
class PlannedDocument:
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class Baseline:
    kind: BaselineKind
    ref: str
    terms: Terms
    lines: tuple[Line, ...]
    valid_until: date | None = None
    planned_documents: tuple[PlannedDocument, ...] = ()


@dataclass(frozen=True, slots=True)
class PurchaseOrderIn:
    terms: Terms
    lines: tuple[Line, ...]
    po_date: date | None = None
    total_amount: Decimal | None = None
    documents_required: tuple[str, ...] = ()
    marking: str | None = None


@dataclass(frozen=True, slots=True)
class Difference:
    code: DifferenceCode
    field: str
    severity: DifferenceSeverity
    message: str
    line_no: int | None = None
    quoted: str | None = None
    ordered: str | None = None

    @property
    def fingerprint(self) -> str:
        """Stable across re-comparisons of the same values (decisions follow it)."""
        raw = "\x1f".join(
            (self.code.value, self.field, self.quoted or "", self.ordered or "")
        ).encode()
        return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------- helpers


def normalize_text(value: str | None) -> str:
    """Case, accents, spacing and punctuation don't make wording different."""
    if not value:
        return ""
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()
    return _SPACE_PERCENT.sub("%", " ".join(_PUNCT.sub(" ", folded).split()))


def document_code(text: str) -> str | None:
    """The registry code of a document named in free text ("3 copies of packing list" -> PL)."""
    for extra, pattern in _EXTRA_DOCUMENTS:
        if pattern.search(text):
            return extra
    code = document_type_of(text)
    if code == "OTHER":
        return None
    return _SAME_DOCUMENT.get(code, code)


def _plain(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value.normalize(), "f")
    return text


def _money(value: Decimal, minor_units: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-minor_units), rounding=ROUND_HALF_UP)


def _yes_no(value: bool | None) -> str | None:
    if value is None:
        return None
    return "allowed" if value else "not allowed"


def _msg(key: str, **params: object) -> str:
    text: str = copy.BUYER_PO_DIFFERENCES[key].format(**params)
    return text[:500]


# ---------------------------------------------------------------- the comparison


def compare(baseline: Baseline, po: PurchaseOrderIn, *, minor_units: int) -> list[Difference]:
    out: list[Difference] = []
    out += _header(baseline, po)
    out += _lines(baseline, po, minor_units)
    out += _documents(baseline, po)
    if po.marking and po.marking.strip():
        out.append(
            Difference(C.MARKING, "marking", INFO, _msg("marking"), ordered=po.marking.strip())
        )
    if (
        po.po_date is not None
        and baseline.valid_until is not None
        and baseline.kind is BaselineKind.QUOTATION
        and po.po_date > baseline.valid_until
    ):
        out.append(
            Difference(
                C.QUOTATION_EXPIRED,
                "po_date",
                W,
                _msg("quotation_expired", until=baseline.valid_until.isoformat()),
                quoted=baseline.valid_until.isoformat(),
                ordered=po.po_date.isoformat(),
            )
        )
    return out


def _header(baseline: Baseline, po: PurchaseOrderIn) -> list[Difference]:
    q, o = baseline.terms, po.terms
    out: list[Difference] = []
    for code, field, key in (
        (C.CURRENCY, "currency", "currency"),
        (C.INCOTERM, "incoterm", "incoterm"),
        (C.PAYMENT_METHOD, "payment_method", "payment_method"),
    ):
        quoted, ordered = getattr(q, field), getattr(o, field)
        if quoted and ordered and quoted.upper() != ordered.upper():
            out.append(
                Difference(
                    code, field, B, _msg(key, quoted=quoted, ordered=ordered), None, quoted, ordered
                )
            )
    for code, field in ((C.INCOTERM_PLACE, "incoterm_place"), (C.PAYMENT_TERMS, "payment_terms")):
        quoted, ordered = getattr(q, field), getattr(o, field)
        if quoted and ordered and normalize_text(quoted) != normalize_text(ordered):
            out.append(
                Difference(
                    code,
                    field,
                    W,
                    _msg(field, quoted=quoted, ordered=ordered),
                    None,
                    quoted,
                    ordered,
                )
            )
    if o.latest_ship_date is not None:
        if q.latest_ship_date is None:
            out.append(
                Difference(
                    C.LATEST_SHIP_DATE,
                    "latest_ship_date",
                    INFO,
                    _msg("ship_date_new", ordered=o.latest_ship_date.isoformat()),
                    ordered=o.latest_ship_date.isoformat(),
                )
            )
        elif o.latest_ship_date < q.latest_ship_date:
            out.append(
                Difference(
                    C.LATEST_SHIP_DATE,
                    "latest_ship_date",
                    W,
                    _msg(
                        "ship_date_earlier",
                        quoted=q.latest_ship_date.isoformat(),
                        ordered=o.latest_ship_date.isoformat(),
                    ),
                    quoted=q.latest_ship_date.isoformat(),
                    ordered=o.latest_ship_date.isoformat(),
                )
            )
    for code, field in (
        (C.PARTIAL_SHIPMENT, "partial_shipment_allowed"),
        (C.TRANSHIPMENT, "transhipment_allowed"),
    ):
        quoted, ordered = getattr(q, field), getattr(o, field)
        if quoted is True and ordered is False:
            out.append(
                Difference(code, field, W, _msg(field), None, _yes_no(quoted), _yes_no(ordered))
            )
    return out


def _take(pool: list[Line], pred: Callable[[Line], bool]) -> Line | None:
    for cand in pool:
        if pred(cand):
            pool.remove(cand)
            return cand
    return None


def _match(baseline: Baseline, po_lines: Sequence[Line]) -> list[tuple[Line, Line | None, bool]]:
    """(PO line, the quoted line it answers or None, matched only by position)."""
    pool = list(baseline.lines)
    out: list[tuple[Line, Line | None, bool]] = []
    for line in po_lines:
        out.append(_match_one(pool, line))
    return out


def _match_one(pool: list[Line], line: Line) -> tuple[Line, Line | None, bool]:
    mapped, product, code = line.quotation_line_no, line.product_id, line.code
    if mapped is not None:
        return line, _take(pool, lambda c: c.line_no == mapped), False
    if product is not None:
        return line, _take(pool, lambda c: c.product_id == product), False
    found: Line | None = None
    if code:
        key = code.casefold()
        found = _take(pool, lambda c: (c.code or "").casefold() == key)
    if found is None:
        text = normalize_text(line.description)
        found = _take(pool, lambda c: normalize_text(c.description) == text)
    if found is None and not code and pool:
        return line, pool.pop(0), True
    return line, found, False


def _lines(baseline: Baseline, po: PurchaseOrderIn, minor_units: int) -> list[Difference]:
    out: list[Difference] = []
    matched = _match(baseline, po.lines)
    answered = {quoted.line_no for _, quoted, _ in matched if quoted is not None}
    computed_total = Decimal(0)
    total_known = True
    for line, quoted, positional in matched:
        n = line.line_no
        if line.unit_price is not None:
            expected = _money(line.quantity * line.unit_price, minor_units)
            if line.amount is not None and line.amount != expected:
                out.append(
                    Difference(
                        C.LINE_AMOUNT,
                        f"lines.{n}.amount",
                        W,
                        _msg("line_amount", n=n, expected=_plain(expected)),
                        n,
                        _plain(expected),
                        _plain(line.amount),
                    )
                )
            computed_total += line.amount if line.amount is not None else expected
        elif line.amount is not None:
            computed_total += line.amount
        else:
            total_known = False
        if quoted is None:
            out.append(
                Difference(
                    C.LINE_NOT_QUOTED,
                    f"lines.{n}",
                    B,
                    _msg("line_not_quoted", n=n, ref=baseline.ref),
                    n,
                    None,
                    line.description,
                )
            )
            continue
        if positional:
            out.append(
                Difference(
                    C.LINE_MATCHED_BY_POSITION,
                    f"lines.{n}",
                    INFO,
                    _msg("matched_by_position", n=n, q=quoted.line_no),
                    n,
                    quoted.description,
                    line.description,
                )
            )
        if (
            line.product_id is not None
            and quoted.product_id is not None
            and line.product_id != quoted.product_id
        ):
            out.append(
                Difference(
                    C.LINE_PRODUCT,
                    f"lines.{n}.product",
                    B,
                    _msg("line_product", n=n, q=quoted.line_no),
                    n,
                    quoted.description,
                    line.description,
                )
            )
            continue
        out += _quantities_and_prices(line, quoted)
    for quoted in baseline.lines:
        if quoted.line_no not in answered:
            out.append(
                Difference(
                    C.LINE_NOT_ORDERED,
                    f"quoted_lines.{quoted.line_no}",
                    W,
                    _msg("line_not_ordered", q=quoted.line_no, description=quoted.description),
                    None,
                    quoted.description,
                    None,
                )
            )
    if po.total_amount is not None and total_known and po.total_amount != computed_total:
        out.append(
            Difference(
                C.TOTAL,
                "total_amount",
                W,
                _msg("total", expected=_plain(computed_total)),
                None,
                _plain(computed_total),
                _plain(po.total_amount),
            )
        )
    return out


def _quantities_and_prices(line: Line, quoted: Line) -> list[Difference]:
    n = line.line_no
    out: list[Difference] = []
    # How many of the PO's units make one quoted unit (1 TNE = 1000 KGM).
    try:
        factor = convert(Decimal(1), quoted.unit, line.unit)
    except (IncompatibleUnitsError, ValueError):
        return [
            Difference(
                C.LINE_UNIT,
                f"lines.{n}.unit",
                B,
                _msg("unit_incompatible", n=n, quoted=quoted.unit, ordered=line.unit),
                n,
                quoted.unit,
                line.unit,
            )
        ]
    if line.unit.upper() != quoted.unit.upper():
        out.append(
            Difference(
                C.LINE_UNIT,
                f"lines.{n}.unit",
                INFO,
                _msg("unit_converted", n=n, quoted=quoted.unit, ordered=line.unit),
                n,
                quoted.unit,
                line.unit,
            )
        )
    ordered_qty = line.quantity / factor  # in the quoted unit
    if ordered_qty != quoted.quantity:
        out.append(
            Difference(
                C.LINE_QUANTITY,
                f"lines.{n}.quantity",
                W,
                _msg(
                    "quantity",
                    n=n,
                    quoted=f"{_plain(quoted.quantity)} {quoted.unit}",
                    ordered=f"{_plain(line.quantity)} {line.unit}",
                ),
                n,
                f"{_plain(quoted.quantity)} {quoted.unit}",
                f"{_plain(line.quantity)} {line.unit}",
            )
        )
    if line.unit_price is not None and quoted.unit_price is not None:
        # The PO's price per quoted unit, exact; compared at the stored 4 decimals.
        ordered_price = (line.unit_price * factor).quantize(PRICE_QUANTUM, rounding=ROUND_HALF_UP)
        quoted_price = quoted.unit_price.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_UP)
        if ordered_price != quoted_price:
            lower = ordered_price < quoted_price
            out.append(
                Difference(
                    C.LINE_PRICE_LOWER if lower else C.LINE_PRICE_HIGHER,
                    f"lines.{n}.unit_price",
                    B if lower else INFO,
                    _msg(
                        "price_lower" if lower else "price_higher",
                        n=n,
                        quoted=f"{_plain(quoted_price)}/{quoted.unit}",
                        ordered=f"{_plain(ordered_price)}/{quoted.unit}",
                    ),
                    n,
                    f"{_plain(quoted_price)}/{quoted.unit}",
                    f"{_plain(ordered_price)}/{quoted.unit}",
                )
            )
    return out


def _documents(baseline: Baseline, po: PurchaseOrderIn) -> list[Difference]:
    planned_codes = {_SAME_DOCUMENT.get(d.code, d.code) for d in baseline.planned_documents}
    planned_names = {normalize_text(d.name) for d in baseline.planned_documents}
    out: list[Difference] = []
    seen: set[str] = set()
    for raw in po.documents_required:
        text = raw.strip()
        if not text or normalize_text(text) in seen:
            continue
        seen.add(normalize_text(text))
        code = document_code(text)
        if code is None:
            if normalize_text(text) not in planned_names:
                out.append(
                    Difference(
                        C.DOCUMENT_UNKNOWN,
                        "documents_required",
                        W,
                        _msg("document_unknown", name=text),
                        ordered=text,
                    )
                )
        elif code not in planned_codes:
            out.append(
                Difference(
                    C.DOCUMENT_NOT_PLANNED,
                    "documents_required",
                    W,
                    _msg("document_not_planned", name=text),
                    quoted=None,
                    ordered=text,
                )
            )
    return out
