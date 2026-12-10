"""The broker's customs checklist compared field by field with our records (#647, ADR 0720).

Pure and deterministic: no AI, no I/O. The service gathers both sides; this module decides, per
field, `match`, the rule's severity on a difference (`blocking` or `check`), `not_read` (only we
have a value), `no_reference` (only the checklist has one) or nothing (neither has one).

The checklist's values come from an outside file: they are data, compared and shown, never
interpreted. A checklist value that can't be read as what the field holds is a difference, never
a guess.

Item lines are paired by key (HS code, then description), never by position.
"""

from __future__ import annotations

import difflib
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Final, Literal

from app.core.customs_constants import CheckResult, FindingDecision, RoundStatus
from app.rules.checks import normalize as n
from app.rules.checks.engine import display
from app.rules.checks.model import FieldData
from app.validators.data.iso3166 import COUNTRIES
from app.validators.iso import country as iso_country

Comparator = Literal[
    "code",
    "alnum",
    "text_contains",
    "fuzzy",
    "number",
    "money",
    "date",
    "int",
    "port",
    "country",
    "bool",
    "one_of",
    "one_of_digits",
    "hs",
]
Severity = Literal["blocking", "check"]

FUZZY_MIN: Final = Decimal("0.85")
LINE_PAIR_MIN: Final = Decimal("0.6")
HS_PREFIX: Final = 6
LINE_KEY: Final = "line"


@dataclass(frozen=True, slots=True)
class FieldRule:
    key: str
    source: str
    comparator: Comparator
    abs_tol: Decimal = Decimal(0)
    pct_tol: Decimal = Decimal(0)
    prefix: int = 0
    on_mismatch: Severity = "blocking"
    rule: str = ""

    @property
    def rule_id(self) -> str:
        return self.rule or self.comparator


@dataclass(frozen=True, slots=True)
class Value:
    value: FieldData | list[str]
    source: str | None = None
    field_id: uuid.UUID | None = None
    confirmed: bool = False


@dataclass(frozen=True, slots=True)
class Line:
    """One item line: ours (`ref` = `line:<line_no>`) or the checklist's (`row:<row_index>`)."""

    ref: str
    hs: str | None
    description: str | None
    quantity: Decimal | None
    unit: str | None
    amount: Decimal | None
    field_ids: Mapping[str, uuid.UUID] = field(default_factory=dict)
    confirmed: Mapping[str, bool] = field(default_factory=dict)
    source: str | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    field_key: str
    row_ref: str | None
    result: str
    rule: str
    checklist_value: str | None
    our_value: str | None
    our_source: str | None
    document_field_id: uuid.UUID | None
    checklist_confirmed: bool


CORE_RULES: Final[tuple[FieldRule, ...]] = (
    FieldRule("invoice.number", "CI", "alnum"),
    FieldRule("invoice.date", "CI", "date"),
    FieldRule("invoice.currency", "MASTER", "code"),
    FieldRule("invoice.amount", "MASTER", "money", abs_tol=Decimal("0.01")),
    FieldRule("incoterm", "MASTER", "code"),
    FieldRule("buyer.name", "MASTER", "fuzzy", on_mismatch="check"),
    FieldRule("transport.pol", "MASTER", "port"),
    FieldRule("transport.pod", "MASTER", "port", on_mismatch="check"),
    FieldRule("goods.destination_country", "MASTER", "country"),
    FieldRule("goods.hs_code", "MASTER", "hs", prefix=HS_PREFIX),
    FieldRule("goods.packages_count", "MASTER", "int"),
    FieldRule("goods.net_weight_kg", "MASTER", "number", pct_tol=Decimal("0.5")),
    FieldRule(
        "goods.gross_weight_kg", "MASTER", "number", pct_tol=Decimal("0.5"), on_mismatch="check"
    ),
    FieldRule("goods.marks", "MASTER", "fuzzy", on_mismatch="check"),
    FieldRule(
        "customs.exchange_rate",
        "declaration",
        "number",
        abs_tol=Decimal("0.0001"),
        on_mismatch="check",
    ),
    FieldRule("customs.value", "MASTER", "money", abs_tol=Decimal(1), on_mismatch="check"),
)
PACK_RULES: Final[Mapping[str, tuple[FieldRule, ...]]] = {
    "IN": (
        FieldRule("shipper.customs_id", "registration:IEC", "code"),
        FieldRule("shipper.tax_id", "registration:GSTIN", "one_of"),
        FieldRule("shipper.bank_code", "registration:AD_CODE", "one_of_digits"),
        FieldRule(
            "customs.export_tax_basis", "registration:LUT", "text_contains", on_mismatch="check"
        ),
        FieldRule("customs.duty_remission_claimed", "incentive:RODTEP", "bool"),
        FieldRule("customs.exporter_declaration", "rule", "bool", on_mismatch="check"),
    ),
}
# Line rules, in the order findings are listed after the field rules.
LINE_RULES: Final[tuple[tuple[str, str], ...]] = (
    ("line.hs_code", "line_hs"),
    ("line.quantity", "line_quantity"),
    ("line.amount", "line_amount"),
)
LINE_AMOUNT_TOL: Final = Decimal("0.01")


def rules_for(country: str | None) -> tuple[FieldRule, ...]:
    return CORE_RULES + PACK_RULES.get((country or "").upper(), ())


def rule_order(rules: Sequence[FieldRule]) -> dict[str, int]:
    """Position of each field key in the listing (line keys after the field rules)."""
    keys = [r.key for r in rules] + [k for k, _ in LINE_RULES] + [LINE_KEY]
    return {k: i for i, k in enumerate(keys)}


# ---------------------------------------------------------------- normalisers


def _empty(value: object) -> bool:
    return (
        value is None
        or (isinstance(value, str) and not value.strip())
        or (isinstance(value, list | dict) and len(value) == 0)
    )


def _text(value: object) -> str:
    return display(value)


def _port(value: object) -> str:
    return n.alnum_upper(_text(value))[:5]


_COUNTRY_NAMES: Final[dict[str, str]] = {n.normalize_text(c.name): c.alpha2 for c in COUNTRIES}


def _country(value: object) -> str | None:
    text = _text(value).strip()
    if len(text) in (2, 3) and text.isalpha():
        found = iso_country(text)
        if found is not None:
            return found.alpha2
    return _COUNTRY_NAMES.get(n.normalize_text(text))


def _hs_equal(a: str, b: str, prefix: int) -> bool:
    size = min(len(a), len(b))
    if prefix and size >= prefix:
        return a[:size] == b[:size]
    return a == b


def _hs(value: object) -> str:
    return n.digits_only(_text(value))


def _similarity(a: str | None, b: str | None) -> Decimal:
    if not a or not b:
        return Decimal(0)
    x = n.normalize_text(a, drop_legal_form=True)
    y = n.normalize_text(b, drop_legal_form=True)
    return Decimal(str(round(difflib.SequenceMatcher(None, x, y).ratio(), 4)))


def _within(a: Decimal, b: Decimal, abs_tol: Decimal, pct_tol: Decimal) -> bool:
    allowed = max(abs_tol, abs(b) * pct_tol / Decimal(100))
    return abs(a - b) <= allowed


def _numbers_equal(rule: FieldRule, ck: object, ours: object) -> bool:
    a, b = n.parse_decimal(ck), n.parse_decimal(ours)
    if a is None or b is None:
        return False
    return _within(a, b, rule.abs_tol, rule.pct_tol)


def _int_equal(ck: object, ours: object) -> bool:
    a, b = n.parse_decimal(ck), n.parse_decimal(ours)
    return a is not None and b is not None and a == a.to_integral_value() and a == b


def _date_equal(ck: object, ours: object) -> bool:
    a, b = n.parse_date(ck), n.parse_date(ours)
    if a is not None and b is not None:
        return a == b
    return n.upper_strip_space(_text(ck)) == n.upper_strip_space(_text(ours))


def _members(ours: object, norm: Callable[[str], str]) -> set[str]:
    items = ours if isinstance(ours, list) else [ours]
    return {norm(_text(i)) for i in items if not _empty(i)}


def _contains(ck: object, ours: object) -> bool:
    words = set(n.normalize_text(_text(ck)).split())
    return set(n.normalize_text(_text(ours)).split()) <= words


def _bool_equal(ck: object, ours: object) -> bool:
    a, b = n.parse_bool(ck), n.parse_bool(ours)
    return a is not None and a == b


def matches(rule: FieldRule, ck: object, ours: object) -> bool:
    """True when the checklist's value agrees with ours under the rule's comparator."""
    match rule.comparator:
        case "code" | "alnum":
            return n.alnum_upper(_text(ck)) == n.alnum_upper(_text(ours))
        case "text_contains":
            return _contains(ck, ours)
        case "fuzzy":
            return _similarity(_text(ck), _text(ours)) >= FUZZY_MIN
        case "number" | "money":
            return _numbers_equal(rule, ck, ours)
        case "int":
            return _int_equal(ck, ours)
        case "date":
            return _date_equal(ck, ours)
        case "port":
            port = _port(ck)
            return len(port) == 5 and port == _port(ours)
        case "country":
            iso2 = _country(ck)
            return iso2 is not None and iso2 == _country(ours)
        case "bool":
            return _bool_equal(ck, ours)
        case "one_of":
            return n.alnum_upper(_text(ck)) in _members(ours, n.alnum_upper)
        case "one_of_digits":
            return n.digits_only(_text(ck)) in _members(ours, n.digits_only)
        case "hs":
            a, b = _hs(ck), _hs(ours)
            return bool(a) and _hs_equal(a, b, rule.prefix)
    return False  # pragma: no cover - Literal exhausted


def _shown(value: object) -> str | None:
    if _empty(value):
        return None
    if isinstance(value, date):
        return value.isoformat()
    return display(value)[:2000]


def _result(present_ck: bool, present_ours: bool, agree: bool, severity: str) -> str | None:
    if not present_ck and not present_ours:
        return None
    if not present_ck:
        return CheckResult.NOT_READ.value
    if not present_ours:
        return CheckResult.NO_REFERENCE.value
    return CheckResult.MATCH.value if agree else severity


# ---------------------------------------------------------------- lines


_UNITS: Final[dict[str, str]] = {
    **dict.fromkeys(("KG", "KGS", "KGM", "KILO", "KILOS", "KILOGRAM", "KILOGRAMS"), "KGM"),
    **dict.fromkeys(("G", "GR", "GRS", "GRM", "GRAM", "GRAMS"), "GRM"),
    **dict.fromkeys(("MT", "MTS", "TNE", "TON", "TONS", "TONNE", "TONNES"), "TNE"),
    **dict.fromkeys(("L", "LTR", "LTRS", "LITRE", "LITRES", "LITER", "LITERS"), "LTR"),
    **dict.fromkeys(("MTR", "MTRS", "METRE", "METRES", "METER", "METERS"), "MTR"),
    **dict.fromkeys(("M2", "MTK", "SQM", "SQ M"), "MTK"),
    **dict.fromkeys(("M3", "MTQ", "CBM"), "MTQ"),
    **dict.fromkeys(("PC", "PCS", "NOS", "NO", "NMB", "H87", "C62", "UNIT", "UNITS", "EA"), "H87"),
    **dict.fromkeys(("SET", "SETS", "SET1"), "SET"),
    **dict.fromkeys(("PR", "PRS", "PAIR", "PAIRS", "PR1"), "PR"),
    **dict.fromkeys(("DOZ", "DZN", "DOZEN"), "DZN"),
    **dict.fromkeys(("LB", "LBS", "LBR", "POUND", "POUNDS"), "LBR"),
}


def unit_code(unit: str | None) -> str | None:
    """'KGS', 'kg' and 'KGM' are one unit (UN/ECE Rec 20); an unknown unit stays as written.

    No single-letter aliases: "M" may mean metre or thousand, "T" tonne or a count, so they stay
    as written (a difference blocks rather than guesses)."""
    if unit is None or not unit.strip():
        return None
    text = " ".join(unit.upper().replace(".", " ").split())
    return _UNITS.get(text, text)


def _quantity_text(qty: Decimal | None, unit: str | None) -> str | None:
    if qty is None:
        return None
    return f"{display(qty)} {unit}".strip() if unit else display(qty)


def _line_hs(line: Line) -> str:
    return n.digits_only(line.hs or "")


def _hs_pair(a: Line, b: Line) -> bool:
    x, y = _line_hs(a), _line_hs(b)
    return len(x) >= HS_PREFIX and len(y) >= HS_PREFIX and _hs_equal(x, y, HS_PREFIX)


def pair_lines(
    checklist_lines: Sequence[Line], our_lines: Sequence[Line]
) -> list[tuple[Line | None, Line | None]]:
    """(checklist row, our line) pairs: by equal HS first (best description inside one HS),
    then leftovers by description similarity >= 0.6; never by position. Our lines come first in
    their order (paired or missing), then the checklist's extra rows in theirs."""
    ck_free = list(range(len(checklist_lines)))
    our_free = list(range(len(our_lines)))
    paired: dict[int, int] = {}  # our index -> checklist index

    def take(candidates: list[tuple[Decimal, int, int]]) -> None:
        # Best similarity first; ties by our order, then the checklist's (deterministic).
        for _, oi, ci in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
            if oi in our_free and ci in ck_free:
                paired[oi] = ci
                our_free.remove(oi)
                ck_free.remove(ci)

    take(
        [
            (_similarity(checklist_lines[ci].description, our_lines[oi].description), oi, ci)
            for oi in our_free
            for ci in ck_free
            if _hs_pair(checklist_lines[ci], our_lines[oi])
        ]
    )
    leftovers = [
        (_similarity(checklist_lines[ci].description, our_lines[oi].description), oi, ci)
        for oi in our_free
        for ci in ck_free
    ]
    take([c for c in leftovers if c[0] >= LINE_PAIR_MIN])
    out: list[tuple[Line | None, Line | None]] = [
        (checklist_lines[paired[oi]] if oi in paired else None, line)
        for oi, line in enumerate(our_lines)
    ]
    out += [(checklist_lines[ci], None) for ci in ck_free]
    return out


def _line_findings(ck: Line | None, ours: Line | None) -> list[Finding]:
    if ck is None and ours is not None:
        return [
            Finding(
                field_key=LINE_KEY,
                row_ref=ours.ref,
                result=CheckResult.BLOCKING.value,
                rule="line_missing",
                checklist_value=None,
                our_value=_line_text(ours),
                our_source=ours.source,
                document_field_id=None,
                checklist_confirmed=False,
            )
        ]
    if ours is None and ck is not None:
        return [
            Finding(
                field_key=LINE_KEY,
                row_ref=ck.ref,
                result=CheckResult.BLOCKING.value,
                rule="line_extra",
                checklist_value=_line_text(ck),
                our_value=None,
                our_source=None,
                document_field_id=next(iter(ck.field_ids.values()), None),
                checklist_confirmed=bool(ck.confirmed) and all(ck.confirmed.values()),
            )
        ]
    assert ck is not None
    assert ours is not None
    out: list[Finding] = []
    for key, rule in LINE_RULES:
        a: object
        b: object
        if key == "line.hs_code":
            a, b = ck.hs, ours.hs
            shown = (_shown(a), _shown(b))
            agree = bool(_line_hs(ck)) and _hs_equal(_line_hs(ck), _line_hs(ours), HS_PREFIX)
        elif key == "line.quantity":
            a, b = ck.quantity, ours.quantity
            shown = (_quantity_text(ck.quantity, ck.unit), _quantity_text(ours.quantity, ours.unit))
            agree = (
                ck.quantity is not None
                and ours.quantity is not None
                and ck.quantity == ours.quantity
                and unit_code(ck.unit) == unit_code(ours.unit)
            )
        else:
            a, b = ck.amount, ours.amount
            shown = (_shown(a), _shown(b))
            agree = (
                ck.amount is not None
                and ours.amount is not None
                and _within(ck.amount, ours.amount, LINE_AMOUNT_TOL, Decimal(0))
            )
        result = _result(not _empty(a), not _empty(b), agree, CheckResult.BLOCKING.value)
        if result is None:
            continue
        out.append(
            Finding(
                field_key=key,
                row_ref=ours.ref,
                result=result,
                rule=rule,
                checklist_value=shown[0],
                our_value=shown[1],
                our_source=ours.source if not _empty(b) else None,
                document_field_id=ck.field_ids.get(key),
                checklist_confirmed=ck.confirmed.get(key, False),
            )
        )
    return out


def _line_text(line: Line) -> str | None:
    parts = [
        p
        for p in (
            line.description,
            f"HS {line.hs}" if line.hs else None,
            _quantity_text(line.quantity, line.unit),
        )
        if p
    ]
    return "; ".join(parts)[:2000] if parts else None


# ---------------------------------------------------------------- compare


def compare(
    checklist: Mapping[str, Value],
    checklist_lines: Sequence[Line],
    ours: Mapping[str, Value],
    our_lines: Sequence[Line],
    rules: Sequence[FieldRule],
) -> list[Finding]:
    """Findings in rule order, then line findings in our line order (extra rows last)."""
    out: list[Finding] = []
    for rule in rules:
        ck, mine = checklist.get(rule.key), ours.get(rule.key)
        ck_value = ck.value if ck is not None else None
        our_value = mine.value if mine is not None else None
        present_ck, present_ours = not _empty(ck_value), not _empty(our_value)
        agree = present_ck and present_ours and matches(rule, ck_value, our_value)
        result = _result(present_ck, present_ours, agree, rule.on_mismatch)
        if result is None:
            continue
        out.append(
            Finding(
                field_key=rule.key,
                row_ref=None,
                result=result,
                rule=rule.rule_id,
                checklist_value=_shown(ck_value),
                our_value=_shown(our_value),
                our_source=mine.source if mine is not None and present_ours else None,
                document_field_id=ck.field_id if ck is not None else None,
                checklist_confirmed=ck.confirmed if ck is not None and present_ck else False,
            )
        )
    for ck_line, our_line in pair_lines(checklist_lines, our_lines):
        out.extend(_line_findings(ck_line, our_line))
    return out


FindingKey = tuple[str, str | None]


def round_statuses(
    previous: Mapping[FindingKey, tuple[str, str | None, str | None]],
    current: Sequence[Finding],
) -> dict[FindingKey, str | None]:
    """Each current finding against the previous version's (result, decision, checklist value)
    by (field_key, row_ref): fixed / still open when we had asked the broker, changed unasked
    when an agreeing value turned into a difference without our asking."""
    out: dict[FindingKey, str | None] = {}
    differs = (CheckResult.BLOCKING.value, CheckResult.CHECK.value)
    agreed = (CheckResult.MATCH.value, CheckResult.NO_REFERENCE.value)
    for f in current:
        key = (f.field_key, f.row_ref)
        prev = previous.get(key)
        status: str | None = None
        if prev is not None:
            result, decision, value = prev
            if decision == FindingDecision.ASK_BROKER.value:
                fixed = f.result == CheckResult.MATCH.value
                status = (RoundStatus.FIXED if fixed else RoundStatus.STILL_OPEN).value
            elif result in agreed and f.result in differs and f.checklist_value != value:
                status = RoundStatus.CHANGED_UNASKED.value
        out[key] = status
    return out
