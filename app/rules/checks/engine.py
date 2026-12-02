"""Deterministic cross-document checks (BUILD_PROMPT §8.6 step 2; ADR 0033).

`run_checks(check_input, rules, lc=..., as_of=...)` compares each rule's field across its sources
and returns findings: which rule, which two (or more) sources disagree, what each says, the rule's
citation and a suggested fix. Pure: no clock (`as_of` is passed in), no I/O, stable order.

Missing values are never findings, except for `presence` rules. A value that can't be read (a
weight with no number in it, an ambiguous date) is an `info` finding, never a blocking one.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from decimal import Decimal

from app.core import copy
from app.core.rules_constants import CheckOperator, Severity, ShipmentTerm
from app.rules.checks import normalize as n
from app.rules.checks.model import (
    AMOUNT_DUE_FIELD,
    LC_TAG,
    AsSetParams,
    CheckInput,
    CheckRuleSpec,
    ConsistencyParams,
    DateOrderParams,
    EvidenceSource,
    ExactParams,
    Finding,
    FuzzyTextParams,
    JsonValue,
    LcTermParams,
    NormalizedTextParams,
    NumericToleranceParams,
    PresenceParams,
    SourceValue,
    source_type,
)
from app.rules.lc.terms import LCTerms
from app.validators.dates import check_shipment_within_lc, presentation_deadline

_SEVERITY_RANK = {Severity.BLOCKING: 0, Severity.WARNING: 1, Severity.INFO: 2}
_STOPWORDS = frozenset({"A", "AN", "AND", "AS", "FOR", "IN", "OF", "PER", "THE", "TO", "WITH"})
_RELATION_TEXT = {
    "<": "before",
    "<=": "on or before",
    "==": "the same as",
    ">=": "on or after",
    ">": "after",
}

Pair = tuple[str, SourceValue]


# ---------------------------------------------------------------- display helpers


def source_label(source: str) -> str:
    kind, _, suffix = source.partition("#")
    label = copy.SOURCE_LABELS.get(kind) or copy.DOCUMENT_TYPES.get(kind, kind)
    return f"{label} ({suffix})" if suffix else label


def field_label(field_key: str) -> str:
    return copy.FIELD_LABELS.get(field_key, field_key)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def display(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Decimal):
        return (
            format(value.normalize(), "f") if value == value.to_integral() else format(value, "f")
        )
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    if isinstance(value, dict):
        return ", ".join(f"{count} x {kind}" for kind, count in sorted(value.items()))
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _json(value: object) -> JsonValue:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool | int | str) or value is None:
        return value
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, dict):
        return {str(k): int(v) for k, v in value.items()}
    return str(value)


def _evidence(source: str, sv: SourceValue | None, role: str = "subject") -> EvidenceSource:
    return EvidenceSource.model_validate(
        {
            "source": source,
            "document_id": sv.document_id if sv else None,
            "value": _json(sv.value) if sv else None,
            "evidence_ref": sv.evidence_ref if sv else None,
            "role": role,
        }
    )


def _fingerprint(rule: CheckRuleSpec, subject: str | None, sources: list[EvidenceSource]) -> str:
    material = [
        rule.rule_key,
        rule.field_key,
        subject,
        sorted([s.source, json.dumps(s.value, sort_keys=True)] for s in sources),
    ]
    raw = json.dumps(material, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class _Emit:
    """Builds findings for one rule with its copy strings filled in."""

    def __init__(self, rule: CheckRuleSpec) -> None:
        self.rule = rule
        self.out: list[Finding] = []

    def __call__(
        self,
        *,
        subject: str | None,
        sources: list[EvidenceSource],
        explanation: str,
        fix: str | None,
        severity: Severity | None = None,
        **values: object,
    ) -> None:
        fmt = {"field": field_label(self.rule.field_key), **values}
        if subject is not None:
            fmt.setdefault("subject", _cap(source_label(subject)))
        self.out.append(
            Finding(
                rule_key=self.rule.rule_key,
                rule_name=self.rule.name,
                field_key=self.rule.field_key,
                operator=self.rule.operator,
                severity=severity or self.rule.severity,
                reference=self.rule.reference,
                subject_source=subject,
                sources=sources,
                explanation=_cap(copy.CHECKS[explanation].format(**fmt)),
                suggested_fix=_cap(copy.CHECKS[fix].format(**fmt)) if fix else None,
                fingerprint=_fingerprint(self.rule, subject, sources),
            )
        )

    def unreadable(self, subject: str, sv: SourceValue, kind: str) -> None:
        self(
            subject=subject,
            sources=[_evidence(subject, sv)],
            explanation="unreadable",
            fix="fix_unreadable",
            severity=Severity.INFO,
            subject_value=display(sv.value),
            kind=kind,
        )


# ---------------------------------------------------------------- source selection


def _pairs(inp: CheckInput, field_key: str, types: Sequence[str]) -> list[Pair]:
    """Non-empty values of `field_key` from sources of `types`, in rule order then by key."""
    by_source = inp.fields.get(field_key, {})
    order = {t: i for i, t in enumerate(types)}
    found = [
        (src, sv) for src, sv in by_source.items() if source_type(src) in order and not sv.is_empty
    ]
    return sorted(found, key=lambda p: (order[source_type(p[0])], p[0]))


def _first_of_type(inp: CheckInput, field_key: str, kind: str) -> Pair | None:
    pairs = _pairs(inp, field_key, [kind])
    return pairs[0] if pairs else None


# ---------------------------------------------------------------- comparison operators


def _normalizer(name: str) -> Callable[[object], object | None]:
    def text(f: Callable[[str], str]) -> Callable[[object], object | None]:
        return lambda v: f(display(v)) if v is not None else None

    table: dict[str, Callable[[object], object | None]] = {
        "trim": text(lambda s: re.sub(r"\s+", " ", s).strip()),
        "upper": text(lambda s: re.sub(r"\s+", " ", s).strip().upper()),
        "upper_strip_space": text(n.upper_strip_space),
        "alnum_upper": text(n.alnum_upper),
        "digits_only": text(n.digits_only),
        "date": n.parse_date,
        "hs_code": text(n.hs_code),
        "un_number": lambda v: n.un_number(display(v)) if v is not None else None,
        "hazard_class": lambda v: n.hazard_class(display(v)) if v is not None else None,
        "container": text(n.container_id),
    }
    return table[name]


def _compare_each(
    rule: CheckRuleSpec, inp: CheckInput, emit: _Emit, differs: Callable[[Pair, Pair], bool | None]
) -> None:
    """Compare every source against the reference (first source with a value).

    `differs` returns True (finding), False (agree) or None (unreadable, already reported).
    """
    pairs = _pairs(inp, rule.field_key, rule.sources)
    if len(pairs) < 2:
        return
    ref = pairs[0]
    for subj in pairs[1:]:
        if differs(ref, subj):
            emit(
                subject=subj[0],
                sources=[_evidence(ref[0], ref[1], "reference"), _evidence(subj[0], subj[1])],
                explanation="mismatch",
                fix="fix_should_be",
                reference=source_label(ref[0]),
                reference_value=display(ref[1].value),
                subject_value=display(subj[1].value),
            )


def _exact(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    p = rule.typed_params()
    assert isinstance(p, ExactParams)
    norm = _normalizer(p.normalizer)

    def differs(ref: Pair, subj: Pair) -> bool | None:
        a, b = norm(ref[1].value), norm(subj[1].value)
        for pair, v in ((ref, a), (subj, b)):
            if v is None or v == "":
                emit.unreadable(pair[0], pair[1], p.normalizer.replace("_", " "))
                return None
        if p.prefix_match and isinstance(a, str) and isinstance(b, str):
            size = min(len(a), len(b))
            if size >= p.min_prefix:
                return a[:size] != b[:size]
        return a != b

    _compare_each(rule, inp, emit, differs)


def _normalized_text(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    p = rule.typed_params()
    assert isinstance(p, NormalizedTextParams)

    def differs(ref: Pair, subj: Pair) -> bool:
        a = n.normalize_text(display(ref[1].value), drop_legal_form=p.drop_legal_form)
        b = n.normalize_text(display(subj[1].value), drop_legal_form=p.drop_legal_form)
        return a != b

    _compare_each(rule, inp, emit, differs)


def _fuzzy_text(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    """Similarity on normalised text. Never blocking on its own (BUILD_PROMPT §8.6 step 3)."""
    p = rule.typed_params()
    assert isinstance(p, FuzzyTextParams)
    severity = Severity.INFO if rule.severity is Severity.INFO else Severity.WARNING
    pairs = _pairs(inp, rule.field_key, rule.sources)
    if len(pairs) < 2:
        return
    ref = pairs[0]
    a = n.normalize_text(display(ref[1].value))
    for subj in pairs[1:]:
        b = n.normalize_text(display(subj[1].value))
        ratio = Decimal(str(round(difflib.SequenceMatcher(None, a, b).ratio(), 4)))
        if ratio < p.min_similarity:
            emit(
                subject=subj[0],
                sources=[_evidence(ref[0], ref[1], "reference"), _evidence(subj[0], subj[1])],
                explanation="fuzzy_mismatch",
                fix="fix_review",
                severity=severity,
                reference=source_label(ref[0]),
                similarity=int(ratio * 100),
            )


def _numeric(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    p = rule.typed_params()
    assert isinstance(p, NumericToleranceParams)
    pairs = _pairs(inp, rule.field_key, rule.sources)
    if len(pairs) < 2:
        return
    ref = pairs[0]
    a = n.parse_decimal(ref[1].value)
    if a is None:
        emit.unreadable(ref[0], ref[1], "a number")
        return
    for subj in pairs[1:]:
        b = n.parse_decimal(subj[1].value)
        if b is None:
            emit.unreadable(subj[0], subj[1], "a number")
            continue
        allowed = max(p.tolerance_abs, abs(a) * p.tolerance_pct / Decimal(100))
        diff = abs(a - b)
        if diff > allowed:
            emit(
                subject=subj[0],
                sources=[_evidence(ref[0], ref[1], "reference"), _evidence(subj[0], subj[1])],
                explanation="numeric_mismatch",
                fix="fix_should_be",
                reference=source_label(ref[0]),
                reference_value=display(a),
                subject_value=display(b),
                difference=display(diff),
                allowed=display(allowed),
            )


def _as_set(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    p = rule.typed_params()
    assert isinstance(p, AsSetParams)
    item: Callable[[str], str] = {
        "container": n.container_id,
        "upper_strip_space": n.upper_strip_space,
        "text": n.normalize_text,
    }[p.normalizer]

    def members(sv: SourceValue) -> set[str] | None:
        items = n.as_list(sv.value)
        return None if items is None else {item(x) for x in items if item(x)}

    pairs = _pairs(inp, rule.field_key, rule.sources)
    if len(pairs) < 2:
        return
    ref = pairs[0]
    want = members(ref[1])
    if want is None:
        emit.unreadable(ref[0], ref[1], "a list")
        return
    for subj in pairs[1:]:
        got = members(subj[1])
        if got is None:
            emit.unreadable(subj[0], subj[1], "a list")
            continue
        if got == want:
            continue
        ref_label = source_label(ref[0])
        parts = []
        if want - got:
            parts.append(copy.CHECKS["set_missing"].format(values=", ".join(sorted(want - got))))
        if got - want:
            parts.append(
                copy.CHECKS["set_extra"].format(
                    reference=ref_label, values=", ".join(sorted(got - want))
                )
            )
        emit(
            subject=subj[0],
            sources=[_evidence(ref[0], ref[1], "reference"), _evidence(subj[0], subj[1])],
            explanation="set_mismatch",
            fix="fix_set",
            reference=ref_label,
            reference_value=", ".join(sorted(want)),
            detail="; ".join(parts),
        )


# ---------------------------------------------------------------- presence and dates


def _presence(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    p = rule.typed_params()
    assert isinstance(p, PresenceParams)
    anchor: Pair | None = None
    if p.only_if_present_in is not None:
        anchor = _first_of_type(inp, rule.field_key, p.only_if_present_in)
        if anchor is None:
            return
    values = inp.fields.get(rule.field_key, {})
    for src in sorted(inp.present_sources()):
        kind = source_type(src)
        if kind not in rule.sources or kind == p.only_if_present_in:
            continue
        sv = values.get(src)
        if sv is not None and not sv.is_empty:
            continue
        sources = [_evidence(src, sv)]
        if anchor is not None:
            sources.insert(0, _evidence(anchor[0], anchor[1], "reference"))
        emit(
            subject=src,
            sources=sources,
            explanation="missing_value",
            fix="fix_add_value_as" if anchor else "fix_add_value",
            reference=source_label(anchor[0]) if anchor else "",
            reference_value=display(anchor[1].value) if anchor else "",
        )


_COMPARE: dict[str, Callable[[date, date], bool]] = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
}


def _date_order(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    p = rule.typed_params()
    assert isinstance(p, DateOrderParams)
    fixed = _first_of_type(inp, p.other_field, p.other_source) if p.other_source else None
    if p.other_source and fixed is None:
        return
    others = inp.fields.get(p.other_field, {})
    for src, sv in _pairs(inp, rule.field_key, rule.sources):
        other = fixed or ((src, others[src]) if src in others else None)
        if other is None or other[1].is_empty:
            continue
        a, b = n.parse_date(sv.value), n.parse_date(other[1].value)
        if a is None:
            emit.unreadable(src, sv, "a date")
            continue
        if b is None:
            emit.unreadable(other[0], other[1], "a date")
            continue
        if not _COMPARE[p.relation](a, b):
            sources = [_evidence(src, sv)]
            if other[0] != src:
                sources.insert(0, _evidence(other[0], other[1], "reference"))
            emit(
                subject=src,
                sources=sources,
                explanation="date_order",
                fix="fix_date_order",
                subject_value=a.isoformat(),
                relation=_RELATION_TEXT[p.relation],
                other_field=field_label(p.other_field),
                other_value=b.isoformat(),
            )


# ---------------------------------------------------------------- consistency


_EQUIPMENT_ITEM = re.compile(r"^\s*(\d+)\s*[xX*]\s*([A-Za-z0-9]{2,6})\s*$")


def equipment(value: object) -> dict[str, int] | None:
    """{"45G1": 2} or "2x45G1, 1x22G1" -> {"22G1": 1, "45G1": 2}."""
    if isinstance(value, dict):
        out: dict[str, int] = {}
        for k, v in value.items():
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                return None
            if v:
                out[n.upper_strip_space(str(k))] = out.get(n.upper_strip_space(str(k)), 0) + v
        return out
    items = n.as_list(value) if isinstance(value, str) else None
    if not items:
        return None
    parsed: dict[str, int] = {}
    for raw in items:
        m = _EQUIPMENT_ITEM.match(raw)
        if m is None:
            return None
        kind = m.group(2).upper()
        parsed[kind] = parsed.get(kind, 0) + int(m.group(1))
    return parsed


def _consistency(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit) -> None:
    p = rule.typed_params()
    assert isinstance(p, ConsistencyParams)
    if p.kind == "equipment_matches":
        pairs = _pairs(inp, rule.field_key, rule.sources)
        if len(pairs) < 2:
            return
        ref = pairs[0]
        want = equipment(ref[1].value)
        if want is None:
            emit.unreadable(ref[0], ref[1], "equipment counts")
            return
        for subj in pairs[1:]:
            got = equipment(subj[1].value)
            if got is None:
                emit.unreadable(subj[0], subj[1], "equipment counts")
            elif got != want:
                emit(
                    subject=subj[0],
                    sources=[_evidence(ref[0], ref[1], "reference"), _evidence(subj[0], subj[1])],
                    explanation="equipment_mismatch",
                    fix="fix_should_be",
                    reference=source_label(ref[0]),
                    reference_value=display(want),
                    subject_value=display(got),
                )
        return

    assert p.other_field is not None
    fixed = _first_of_type(inp, p.other_field, p.other_source) if p.other_source else None
    if p.other_source and fixed is None:
        return
    others = inp.fields.get(p.other_field, {})
    for src, sv in _pairs(inp, rule.field_key, rule.sources):
        other = fixed or ((src, others[src]) if src in others else None)
        if other is None or other[1].is_empty:
            continue
        sources = [_evidence(src, sv)]
        if other[0] != src:
            sources.insert(0, _evidence(other[0], other[1], "reference"))
        if p.kind == "count_matches":
            items = n.as_list(sv.value)
            eq = equipment(other[1].value)
            expected: Decimal | None = (
                Decimal(sum(eq.values())) if eq is not None else n.parse_decimal(other[1].value)
            )
            if items is None:
                emit.unreadable(src, sv, "a list")
                continue
            if expected is None:
                emit.unreadable(other[0], other[1], "a count")
                continue
            if Decimal(len(items)) != expected:
                emit(
                    subject=src,
                    sources=sources,
                    explanation="count_mismatch",
                    fix="fix_count",
                    reference=source_label(other[0]),
                    count=len(items),
                    expected=display(expected),
                )
            continue
        a, b = n.parse_decimal(sv.value), n.parse_decimal(other[1].value)
        if a is None:
            emit.unreadable(src, sv, "a number")
            continue
        if b is None:
            emit.unreadable(other[0], other[1], "a number")
            continue
        broken = a < b if p.kind == "gte" else a > b
        if broken:
            emit(
                subject=src,
                sources=sources,
                explanation="not_gte" if p.kind == "gte" else "not_lte",
                fix="fix_consistency",
                subject_value=display(a),
                other_field=field_label(p.other_field),
                other_value=display(b),
            )


# ---------------------------------------------------------------- letter of credit terms


def _port_matches(doc: str, lc: str) -> bool | None:
    """None when the LC names a range ("ANY PORT IN INDIA"): nothing to compare."""
    lc_tokens = n.tokens(lc)
    if "ANY" in lc_tokens:
        return None
    doc_tokens = n.tokens(doc)
    if not doc_tokens or not lc_tokens:
        return False
    return set(doc_tokens) <= set(lc_tokens) or set(lc_tokens) <= set(doc_tokens)


def _lc_term(rule: CheckRuleSpec, inp: CheckInput, emit: _Emit, lc: LCTerms, as_of: date) -> None:
    p = rule.typed_params()
    assert isinstance(p, LcTermParams)
    term = p.term
    tag = LC_TAG[term]
    pairs = _pairs(inp, rule.field_key, rule.sources)

    def lc_ev(value: object) -> EvidenceSource:
        return EvidenceSource(source="LC", value=_json(value), evidence_ref=tag, role="lc")

    if term == "expiry":
        if lc.expiry_date is None:
            return
        checked = pairs or [("PRESENTATION", SourceValue(value=as_of.isoformat()))]
        for src, sv in checked:
            when = n.parse_date(sv.value)
            if when is None:
                emit.unreadable(src, sv, "a date")
            elif when > lc.expiry_date:
                emit(
                    subject=src,
                    sources=[lc_ev(lc.expiry_date.isoformat()), _evidence(src, sv)],
                    explanation="lc_expired",
                    fix="fix_lc_expired",
                    lc_value=lc.expiry_date.isoformat(),
                    as_of=when.isoformat(),
                )
        return

    for src, sv in pairs:
        subject_ev = _evidence(src, sv)
        if term == "amount_within_tolerance":
            amount = n.parse_decimal(sv.value)
            # The same document's balance due after an advance, when it shows one: that is what
            # is drawn under the credit (ISBP 745), so that is what the LC amount bounds.
            due = inp.fields.get(AMOUNT_DUE_FIELD, {}).get(src)
            drawn = n.parse_decimal(due.value) if due is not None else None
            if due is not None and drawn is not None and amount is not None and drawn <= amount:
                amount, subject_ev = drawn, _evidence(src, due)
            if amount is None:
                emit.unreadable(src, sv, "an amount")
            elif amount > lc.maximum_amount:
                emit(
                    subject=src,
                    sources=[lc_ev(format(lc.amount, "f")), subject_ev],
                    explanation="lc_amount_over",
                    fix="fix_lc_amount",
                    currency=lc.currency,
                    subject_value=_money(amount),
                    lc_amount=_money(lc.amount),
                    tolerance=display(lc.tolerance_plus_pct),
                    maximum=_money(lc.maximum_amount),
                    tag=tag,
                )
        elif term == "currency":
            if n.upper_strip_space(display(sv.value)) != lc.currency:
                emit(
                    subject=src,
                    sources=[lc_ev(lc.currency), subject_ev],
                    explanation="lc_currency",
                    fix="fix_lc_currency",
                    subject_value=display(sv.value),
                    lc_value=lc.currency,
                )
        elif term == "latest_shipment":
            if lc.latest_shipment_date is None:
                continue
            shipped = n.parse_date(sv.value)
            if shipped is None:
                emit.unreadable(src, sv, "a date")
            elif not check_shipment_within_lc(shipped, lc.latest_shipment_date).ok:
                emit(
                    subject=src,
                    sources=[lc_ev(lc.latest_shipment_date.isoformat()), subject_ev],
                    explanation="lc_late_shipment",
                    fix="fix_lc_late_shipment",
                    subject_value=shipped.isoformat(),
                    lc_value=lc.latest_shipment_date.isoformat(),
                )
        elif term in ("port_of_loading", "port_of_discharge"):
            port = lc.port_of_loading if term == "port_of_loading" else lc.port_of_discharge
            if port is None:
                continue
            if _port_matches(display(sv.value), port) is False:
                emit(
                    subject=src,
                    sources=[lc_ev(port), subject_ev],
                    explanation="lc_port",
                    fix="fix_lc_port",
                    subject_value=display(sv.value),
                    lc_value=port,
                    tag=tag,
                )
        elif term == "presentation_period":
            shipped = n.parse_date(sv.value)
            if shipped is None:
                emit.unreadable(src, sv, "a date")
                continue
            deadline = (
                presentation_deadline(shipped, lc.expiry_date, lc.presentation_days)
                if lc.expiry_date is not None
                else shipped + timedelta(days=lc.presentation_days)
            )
            presented = _first_of_type(inp, "presentation.date", "PRESENTATION")
            when = n.parse_date(presented[1].value) if presented else as_of
            if when is not None and when > deadline:
                emit(
                    subject=src,
                    sources=[lc_ev(str(lc.presentation_days)), subject_ev],
                    explanation="lc_presentation_late",
                    fix="fix_lc_presentation",
                    deadline=deadline.isoformat(),
                    days=lc.presentation_days,
                    subject_value=shipped.isoformat(),
                    expiry=lc.expiry_date.isoformat() if lc.expiry_date else "-",
                    as_of=when.isoformat(),
                )
        elif term == "clean":
            if n.parse_bool(sv.value) is False:
                emit(
                    subject=src,
                    sources=[subject_ev],
                    explanation="lc_not_clean",
                    fix="fix_lc_not_clean",
                )
        elif term in ("partial_shipments", "transhipment"):
            allowed = lc.partial_shipments if term == "partial_shipments" else lc.transhipment
            if allowed is ShipmentTerm.NOT_ALLOWED and n.parse_bool(sv.value) is True:
                key = "lc_partial" if term == "partial_shipments" else "lc_transhipment"
                emit(
                    subject=src,
                    sources=[lc_ev(allowed.value), subject_ev],
                    explanation=key,
                    fix=f"fix_{key}",
                )
        elif term == "goods_correspond":
            if not lc.goods_description:
                continue
            have = set(n.tokens(display(sv.value)))
            missing = [
                w
                for w in dict.fromkeys(n.tokens(lc.goods_description))
                if w not in _STOPWORDS and w not in have
            ]
            if missing:
                emit(
                    subject=src,
                    sources=[lc_ev(lc.goods_description), subject_ev],
                    explanation="lc_goods",
                    fix="fix_lc_goods",
                    words=", ".join(missing),
                    lc_value=lc.goods_description,
                )
        elif term == "lc_number" and n.upper_strip_space(display(sv.value)) != n.upper_strip_space(
            lc.lc_number
        ):
            emit(
                subject=src,
                sources=[lc_ev(lc.lc_number), subject_ev],
                explanation="lc_number",
                fix="fix_lc_number",
                subject_value=display(sv.value),
                lc_value=lc.lc_number,
            )


# ---------------------------------------------------------------- entry point

_OPERATORS: dict[CheckOperator, Callable[[CheckRuleSpec, CheckInput, _Emit], None]] = {
    CheckOperator.EXACT: _exact,
    CheckOperator.NORMALIZED_TEXT: _normalized_text,
    CheckOperator.FUZZY_TEXT: _fuzzy_text,
    CheckOperator.NUMERIC_TOLERANCE: _numeric,
    CheckOperator.AS_SET: _as_set,
    CheckOperator.PRESENCE: _presence,
    CheckOperator.DATE_ORDER: _date_order,
    CheckOperator.CONSISTENCY: _consistency,
}


def run_checks(
    check_input: CheckInput,
    rules: Sequence[CheckRuleSpec],
    *,
    lc: LCTerms | None,
    as_of: date,
) -> list[Finding]:
    """Every finding, blocking first, then by rule key, subject source and fingerprint."""
    findings: list[Finding] = []
    for rule in rules:
        if not rule.is_active or (rule.only_when_lc and lc is None):
            continue
        emit = _Emit(rule)
        if rule.operator is CheckOperator.LC_TERM:
            assert lc is not None
            _lc_term(rule, check_input, emit, lc, as_of)
        else:
            _OPERATORS[rule.operator](rule, check_input, emit)
        findings.extend(emit.out)
    unique = {f.fingerprint: f for f in findings}
    return sorted(
        unique.values(),
        key=lambda f: (
            _SEVERITY_RANK[f.severity],
            f.rule_key,
            f.subject_source or "",
            f.fingerprint,
        ),
    )
