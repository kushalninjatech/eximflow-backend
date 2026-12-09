"""Customs declaration schemas (ADR 0098): what a country pack says about each declaration type.

The core stores a generic declaration (number, date, office, values, lines) plus `data` and line
`data` for the pack's own fields. A `DeclarationSchema` lists those fields, the shapes of the
number and the customs office, the value basis and tolerance, cross-field rules and the event kinds
(with their generic effect: cleared, exited, amended). `validate_declaration` runs it all and
returns every issue at once; nothing here touches a database, and nothing is ever filed.

Packs import only `app.core` and `app.validators` (ADR 0012).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from app.core import copy
from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsEffect, FieldKind
from app.packs.base import CountryPack, DeclarationType

type FieldValue = str | bool | None


class IssueSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class DeclarationIssue:
    """`field` is a path the form can point at: `number`, `data.igst_status`, `lines.2.data.rodtep`."""

    field: str
    code: str
    message: str
    severity: IssueSeverity = IssueSeverity.ERROR


def error(path: str, code: str, message: str) -> DeclarationIssue:
    return DeclarationIssue(path, code, message, IssueSeverity.ERROR)


def warn(path: str, code: str, message: str) -> DeclarationIssue:
    return DeclarationIssue(path, code, message, IssueSeverity.WARNING)


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """One pack-defined field of a declaration or of its lines."""

    key: str
    label: str
    kind: FieldKind
    required: bool = False
    choices: tuple[tuple[str, str], ...] = ()  # (value, label)
    pattern: str | None = None
    hint: str = ""
    max_length: int = 200
    # A validator that normalises the value (tax ids, registration numbers).
    normalise: Callable[[str], tuple[str | None, str | None]] | None = None

    def choice_values(self) -> tuple[str, ...]:
        return tuple(v for v, _ in self.choices)


@dataclass(frozen=True, slots=True)
class EventKind:
    code: str  # stable, lower_snake ("leo", "egm")
    name: str
    effect: CustomsEffect
    ref_label: str | None = None
    ref_required: bool = False


@dataclass(frozen=True, slots=True)
class LineInput:
    line_no: int
    description: str
    tariff_code: str | None = None
    quantity: Decimal | None = None
    quantity_unit: str | None = None
    value: Decimal | None = None
    data: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DeclarationInput:
    """What the schema validates: the generic fields and the pack's own."""

    direction: TradeDirection
    number: str | None = None
    declaration_date: date | None = None
    customs_office: str | None = None
    value_basis: str | None = None
    currency: str | None = None
    value: Decimal | None = None
    exchange_rate: Decimal | None = None
    base_value: Decimal | None = None
    base_currency: str = ""
    data: Mapping[str, object] = field(default_factory=dict)
    lines: tuple[LineInput, ...] = ()


type DeclarationRule = Callable[[DeclarationInput], Iterable[DeclarationIssue]]
# Pack facts other modules read (incentive blockers, the register's scheme column).
type FactsBuilder = Callable[[DeclarationInput, frozenset[CustomsEffect]], dict[str, FieldValue]]


@dataclass(frozen=True, slots=True)
class DeclarationSchema:
    number_label: str = "Declaration number"
    number_pattern: str | None = None  # an error when it doesn't match
    number_usual: str | None = None  # a warning when it doesn't match
    number_hint: str = ""
    office_label: str = "Customs office"
    office_pattern: str | None = None
    office_hint: str = ""
    office_required_to_file: bool = False
    value_basis: str | None = None
    value_basis_label: str = "Value"
    # |value x rate - base value| allowed, in the customs currency (rounding on the form).
    value_tolerance: Decimal = Decimal("1")
    fields: tuple[FieldSpec, ...] = ()
    line_fields: tuple[FieldSpec, ...] = ()
    events: tuple[EventKind, ...] = ()
    rules: tuple[DeclarationRule, ...] = ()
    facts: FactsBuilder | None = None
    notes: tuple[str, ...] = ()
    # Product rule (#650, ADR 0102): once filed, this declaration locks the shipment's export
    # commercial invoice and its generated CI; changes then cite a recorded amendment.
    locks_invoice: bool = False

    def event(self, code: str) -> EventKind | None:
        key = code.strip().lower()
        return next((e for e in self.events if e.code == key), None)


# ---------------------------------------------------------------------------------------------
# The generic schemas: any declaration type a pack doesn't describe in detail.

GENERIC_EVENTS: tuple[EventKind, ...] = (
    EventKind("release", "Released by customs", CustomsEffect.CLEARED, "Release reference"),
    EventKind("exit", "Goods exited", CustomsEffect.EXITED, "Exit or manifest reference"),
    EventKind("amendment", "Declaration amended", CustomsEffect.AMENDED, "Amendment reference"),
)

GENERIC_EXPORT = DeclarationSchema(value_basis="FOB", events=GENERIC_EVENTS)
GENERIC_IMPORT = DeclarationSchema(
    value_basis="CIF", events=tuple(e for e in GENERIC_EVENTS if e.code != "exit")
)


def schema_for(dtype: DeclarationType) -> DeclarationSchema:
    if dtype.schema is not None:
        return dtype.schema
    return GENERIC_EXPORT if dtype.direction is TradeDirection.EXPORT else GENERIC_IMPORT


def declaration_type(pack: CountryPack, code: str) -> DeclarationType | None:
    """The type a user files as `code` under `pack`: one of its own, else a `_global` generic one
    when the pack declares none (`registry.declarations_of`)."""
    # Local import: the registry imports the packs, and some packs import this module.
    from app.packs.registry import declarations_of

    key = code.strip().upper()
    return next((d for d in declarations_of(pack) if d.code == key), None)


# ---------------------------------------------------------------------------------------------
# Validation


def validate_declaration(
    pack: CountryPack, dtype: DeclarationType, d: DeclarationInput
) -> tuple[tuple[DeclarationIssue, ...], dict[str, object], tuple[dict[str, object], ...]]:
    """Every issue at once, plus the normalised `data` and line `data`. Errors block; warnings
    are shown on the record."""
    schema = schema_for(dtype)
    issues: list[DeclarationIssue] = []
    issues += _identity(schema, d)
    issues += _values(schema, d)
    data, found = _fields(schema.fields, d.data, "data")
    issues += found
    lines: list[dict[str, object]] = []
    seen: set[int] = set()
    for line in d.lines:
        prefix = f"lines.{line.line_no}"
        if line.line_no in seen:
            issues.append(
                error(f"{prefix}.line_no", "line_duplicate", copy.CUSTOMS_ISSUES["line_duplicate"])
            )
        seen.add(line.line_no)
        if line.tariff_code:
            result = pack.validate_tariff_code(line.tariff_code, dtype.direction)
            if not result.ok:
                issues.append(error(f"{prefix}.tariff_code", "tariff_code", result.message or ""))
        line_data, found = _fields(schema.line_fields, line.data, f"{prefix}.data")
        issues += found
        lines.append(line_data)
    if not issues or all(i.severity is IssueSeverity.WARNING for i in issues):
        normalised = replace(d, data=data, lines=_with_data(d.lines, lines))
        for rule in schema.rules:
            issues += rule(normalised)
    return tuple(issues), data, tuple(lines)


def facts_of(
    dtype: DeclarationType, d: DeclarationInput, effects: frozenset[CustomsEffect]
) -> dict[str, FieldValue]:
    schema = schema_for(dtype)
    return schema.facts(d, effects) if schema.facts is not None else {}


def _with_data(
    lines: tuple[LineInput, ...], data: list[dict[str, object]]
) -> tuple[LineInput, ...]:
    return tuple(
        LineInput(
            line_no=line.line_no,
            description=line.description,
            tariff_code=line.tariff_code,
            quantity=line.quantity,
            quantity_unit=line.quantity_unit,
            value=line.value,
            data=values,
        )
        for line, values in zip(lines, data, strict=True)
    )


def _identity(schema: DeclarationSchema, d: DeclarationInput) -> list[DeclarationIssue]:
    issues: list[DeclarationIssue] = []
    if (d.number is None) != (d.declaration_date is None):
        missing = "declaration_date" if d.declaration_date is None else "number"
        issues.append(error(missing, "number_and_date", copy.CUSTOMS_ISSUES["number_and_date"]))
    if d.number is not None:
        if schema.number_pattern and not re.fullmatch(schema.number_pattern, d.number):
            issues.append(
                error(
                    "number",
                    "number_format",
                    copy.CUSTOMS_ISSUES["number_format"].format(
                        label=schema.number_label, hint=schema.number_hint
                    ),
                )
            )
        elif schema.number_usual and not re.fullmatch(schema.number_usual, d.number):
            issues.append(
                warn(
                    "number",
                    "number_unusual",
                    copy.CUSTOMS_ISSUES["number_unusual"].format(
                        label=schema.number_label, hint=schema.number_hint
                    ),
                )
            )
        if schema.office_required_to_file and not d.customs_office:
            issues.append(
                error(
                    "customs_office",
                    "office_required",
                    copy.CUSTOMS_ISSUES["office_required"].format(label=schema.office_label),
                )
            )
    if (
        d.customs_office
        and schema.office_pattern
        and not re.fullmatch(schema.office_pattern, d.customs_office)
    ):
        issues.append(
            error(
                "customs_office",
                "office_format",
                copy.CUSTOMS_ISSUES["office_format"].format(
                    label=schema.office_label, hint=schema.office_hint
                ),
            )
        )
    return issues


def _values(schema: DeclarationSchema, d: DeclarationInput) -> list[DeclarationIssue]:
    issues: list[DeclarationIssue] = []
    foreign = d.currency is not None and d.currency != d.base_currency
    if d.value is not None and foreign and d.exchange_rate is None:
        issues.append(error("exchange_rate", "rate_required", copy.CUSTOMS_ISSUES["rate_required"]))
    if d.value is not None and d.exchange_rate is not None and d.base_value is not None:
        expected = d.value * d.exchange_rate
        if abs(expected - d.base_value) > schema.value_tolerance:
            issues.append(
                error(
                    "base_value",
                    "base_value_mismatch",
                    copy.CUSTOMS_ISSUES["base_value_mismatch"].format(
                        expected=f"{expected.quantize(Decimal('0.01')):f}",
                        currency=d.base_currency,
                    ),
                )
            )
    line_values = [ln.value for ln in d.lines if ln.value is not None]
    if d.value is not None and line_values and len(line_values) == len(d.lines):
        total = sum(line_values, Decimal(0))
        if abs(total - d.value) > Decimal("0.01") * max(len(line_values), 1):
            issues.append(
                warn(
                    "lines",
                    "lines_total_mismatch",
                    copy.CUSTOMS_ISSUES["lines_total_mismatch"].format(
                        total=f"{total:f}", value=f"{d.value:f}"
                    ),
                )
            )
    return issues


def _fields(
    specs: tuple[FieldSpec, ...], raw: Mapping[str, object], prefix: str
) -> tuple[dict[str, object], list[DeclarationIssue]]:
    """Type-check `raw` against the specs: unknown keys refused, required ones present, values
    normalised (strings stripped, decimals as exact strings, dates ISO)."""
    issues: list[DeclarationIssue] = []
    known = {s.key: s for s in specs}
    for key in sorted(set(raw) - set(known)):
        issues.append(
            error(
                f"{prefix}.{key}",
                "field_unknown",
                copy.CUSTOMS_ISSUES["field_unknown"].format(key=key),
            )
        )
    out: dict[str, object] = {}
    for spec in specs:
        path = f"{prefix}.{spec.key}"
        value = raw.get(spec.key)
        if value is None or (isinstance(value, str) and not value.strip()):
            if spec.required:
                issues.append(
                    error(
                        path,
                        "field_required",
                        copy.CUSTOMS_ISSUES["field_required"].format(label=spec.label),
                    )
                )
            continue
        normalised, problem = _coerce(spec, value)
        if problem is not None:
            issues.append(error(path, "field_invalid", problem))
            continue
        out[spec.key] = normalised
    return out, issues


def _coerce(spec: FieldSpec, value: object) -> tuple[object, str | None]:
    invalid = copy.CUSTOMS_ISSUES["field_invalid"]
    match spec.kind:
        case FieldKind.BOOL:
            if isinstance(value, bool):
                return value, None
            return None, invalid.format(label=spec.label, hint="yes or no")
        case FieldKind.DECIMAL:
            if isinstance(value, bool) or not isinstance(value, str | int | Decimal):
                return None, invalid.format(label=spec.label, hint="a number")
            try:
                number = Decimal(str(value).strip())
            except InvalidOperation:
                return None, invalid.format(label=spec.label, hint="a number")
            if not number.is_finite() or number < 0:
                return None, invalid.format(label=spec.label, hint="zero or more")
            return format(number, "f"), None
        case FieldKind.DATE:
            try:
                return date.fromisoformat(str(value)).isoformat(), None
            except ValueError:
                return None, invalid.format(label=spec.label, hint="a date (YYYY-MM-DD)")
        case FieldKind.CHOICE:
            text = str(value).strip()
            if text not in spec.choice_values():
                allowed = ", ".join(spec.choice_values())
                return None, invalid.format(label=spec.label, hint=f"one of {allowed}")
            return text, None
        case _:
            if not isinstance(value, str):
                return None, invalid.format(label=spec.label, hint="text")
            text = " ".join(value.split())
            if len(text) > spec.max_length:
                hint = f"at most {spec.max_length} characters"
                return None, invalid.format(label=spec.label, hint=hint)
            if spec.normalise is not None:
                normalised, problem = spec.normalise(text)
                if problem is not None:
                    return None, problem
                text = normalised or text
            if spec.pattern and not re.fullmatch(spec.pattern, text):
                return None, invalid.format(label=spec.label, hint=spec.hint or "the usual shape")
            return text, None
