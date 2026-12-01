"""Normalise and validate extracted values deterministically (BUILD_PROMPT §8.2 step 4, §9.2).

Each value goes through the registry's normaliser (`app.core.field_normalizers`) and then the
validator for what the field holds (`app.validators`): ISO 6346 check digits, HS code shape, UN
numbers and IMDG classes, ISO 4217 currencies, UN/LOCODE shape, dates, amounts and units.
`passed` is True when a validator confirmed the value, False when one rejected it, and None when
no validator applies (free text). Cross-field rules (gross >= net, ETD <= ETA) run over the whole
document afterwards. Pure.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import JsonValue

from app.ai.extraction.registry import FieldSpec
from app.core.document_constants import FieldDataType, FieldNormalizer
from app.core.field_normalizers import NormalizationError, normalize
from app.validators.banking import validate_bic
from app.validators.container import validate_container_number
from app.validators.dg import normalize_hazard_class, normalize_packing_group, normalize_un_number
from app.validators.hs import validate_hs_code
from app.validators.iso import validate_currency
from app.validators.locode import validate_locode
from app.validators.result import Result

_LOCODE_IN_TEXT = re.compile(r"\(([A-Z]{2}\s?[A-Z2-9]{3})\)")
HS_LENGTHS = (6, 8, 10)


@dataclass(frozen=True, slots=True)
class FieldCheck:
    normalized: JsonValue
    passed: bool | None
    issues: tuple[str, ...] = ()


@dataclass(slots=True)
class _Acc:
    passed: bool | None = None
    issues: list[str] = field(default_factory=list)

    def add(self, result: Result[object]) -> None:
        if result.ok:
            self.passed = self.passed if self.passed is False else True
        else:
            self.passed = False
            self.issues.append(result.message or "invalid")


def _hs(value: str) -> Result[object]:
    return validate_hs_code(value, lengths=HS_LENGTHS)


_BY_KEY: dict[str, Callable[[str], Result[object]]] = {
    "goods.hs_code": _hs,
    "line.hs_code": _hs,
    "equipment.container_number": validate_container_number,
    "dg.un_number": normalize_un_number,
    "dg.class": normalize_hazard_class,
    "dg.packing_group": normalize_packing_group,
    "lc.issuing_bank_bic": validate_bic,
    "lc.advising_bank_bic": validate_bic,
}
# Normalisers whose success alone is a deterministic validation (a parsed date, number, unit).
_PARSING = frozenset(
    {
        FieldNormalizer.ISO_DATE,
        FieldNormalizer.DECIMAL,
        FieldNormalizer.PERCENT,
        FieldNormalizer.INT,
        FieldNormalizer.UNIT_TO_KG,
        FieldNormalizer.UNIT_TO_CBM,
        FieldNormalizer.BOOLEAN,
        FieldNormalizer.MONEY,
    }
)


_SWIFT_DATE = re.compile(r"^\s*(\d{2})(\d{2})(\d{2})\s*$")


def _swift_date(value: str) -> str | None:
    """SWIFT MT7xx dates are YYMMDD (31C, 31D, 44C): unambiguous, so read them for `lc.*`."""
    match = _SWIFT_DATE.match(value)
    if match is None:
        return None
    try:
        return date(2000 + int(match[1]), int(match[2]), int(match[3])).isoformat()
    except ValueError:
        return None


def _normalize(spec: FieldSpec, value: str) -> JsonValue:
    if spec.normalizer is FieldNormalizer.ISO_DATE and spec.key.startswith("lc."):
        swift = _swift_date(value)
        if swift is not None:
            return swift
    normalized = normalize(spec.normalizer, spec.data_type, value)
    if spec.normalizer is FieldNormalizer.PORT_TO_UNLOCODE and normalized is None:
        # "Nhava Sheva (INNSA)": the code printed in brackets is a deterministic lookup key.
        match = _LOCODE_IN_TEXT.search(value.upper())
        if match:
            return "".join(match.group(1).split())
    return normalized


def check_value(spec: FieldSpec, value: str) -> FieldCheck:
    try:
        normalized = _normalize(spec, value)
    except NormalizationError as exc:
        return FieldCheck(None, False, (str(exc),))
    acc = _Acc()
    validator = _BY_KEY.get(spec.key)
    if validator is not None:
        acc.add(validator(value))
    elif spec.normalizer in _PARSING:
        acc.passed = True
    if spec.normalizer is FieldNormalizer.CURRENCY and isinstance(normalized, str):
        acc.add(validate_currency(normalized))
    if spec.normalizer is FieldNormalizer.MONEY and isinstance(normalized, dict):
        currency = normalized.get("currency")
        if isinstance(currency, str):
            acc.add(validate_currency(currency))
    if spec.normalizer is FieldNormalizer.PORT_TO_UNLOCODE and isinstance(normalized, str):
        acc.add(validate_locode(normalized))
    if spec.normalizer is FieldNormalizer.ISO6346_LIST and isinstance(normalized, list):
        for number in normalized:
            acc.add(validate_container_number(str(number)))
    if spec.data_type is FieldDataType.DATE and normalized is not None:
        acc.passed = acc.passed if acc.passed is False else True
    return FieldCheck(normalized, acc.passed, tuple(acc.issues))


# ---------------------------------------------------------------- cross-field rules


def _number(normalized: JsonValue) -> Decimal | None:
    raw: object = normalized.get("value") if isinstance(normalized, dict) else normalized
    if not isinstance(raw, str | int):
        return None
    try:
        return Decimal(str(raw))
    except InvalidOperation:
        return None


@dataclass(frozen=True, slots=True)
class CrossFieldIssue:
    keys: tuple[str, ...]
    message: str


def cross_field_issues(values: Mapping[str, JsonValue]) -> list[CrossFieldIssue]:
    """Document-level arithmetic and date order over normalised single values (no rows)."""
    issues: list[CrossFieldIssue] = []
    gross = _number(values.get("goods.gross_weight_kg"))
    net = _number(values.get("goods.net_weight_kg"))
    if gross is not None and net is not None and gross < net:
        issues.append(
            CrossFieldIssue(
                ("goods.gross_weight_kg", "goods.net_weight_kg"),
                f"Gross weight {gross} kg is below net weight {net} kg.",
            )
        )
    for first, second, label in (
        ("transport.etd", "transport.eta", "ETD is after ETA."),
        ("lc.issue_date", "lc.expiry_date", "The credit expires before it was issued."),
        ("analysis.manufacture_date", "analysis.expiry_date", "Expiry is before manufacture."),
    ):
        a, b = values.get(first), values.get(second)
        if isinstance(a, str) and isinstance(b, str) and a > b:
            issues.append(CrossFieldIssue((first, second), label))
    return issues


def comparable(value: str, normalized: JsonValue) -> str:
    """The form two readings of one field are compared in (second opinion agreement)."""
    if normalized is not None:
        return repr(normalized)
    return " ".join(value.casefold().split())


def agree(a: Sequence[str], b: Sequence[str]) -> bool:
    return sorted(a) == sorted(b)
