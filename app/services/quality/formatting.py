"""How a spec parameter's limits print (screens, the certificate of analysis). Pure."""

from __future__ import annotations

from decimal import Decimal

from app.core.quality_constants import ParameterKind
from app.services.quality.evaluation import ParameterRule
from app.services.quality.measures import plain

REPORT_ONLY = "Report"


def number(value: Decimal) -> str:
    return format(plain(value), "f")


def specification_text(rule: ParameterRule) -> str:
    """`99.5 to 100.5 %`, `>= 99.5 %`, `< 0.05 ppm`, `Complies`, or `Report` when the
    parameter is only reported."""
    if rule.kind is ParameterKind.TEXT:
        return " / ".join(rule.accepted_values) if rule.accepted_values else REPORT_ONLY
    low, high = rule.min_value, rule.max_value
    if low is None and high is None:
        return REPORT_ONLY
    unit = f" {rule.unit}" if rule.unit else ""
    if low is not None and high is not None and rule.min_inclusive and rule.max_inclusive:
        return f"{number(low)} to {number(high)}{unit}"
    parts: list[str] = []
    if low is not None:
        parts.append(f"{'>=' if rule.min_inclusive else '>'} {number(low)}")
    if high is not None:
        parts.append(f"{'<=' if rule.max_inclusive else '<'} {number(high)}")
    return " and ".join(parts) + unit
