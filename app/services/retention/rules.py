"""Which retention rule governs a record, and until when it is kept (ADR 0282, amends ADR 0068).

For a document of type T in direction D, the candidate rules are the `RetentionRule`s of every
applicable pack that are in force on the record's date, list T in `document_types`, and have no
direction or direction D (with D unknown, rules of both directions apply: the longer one wins).
The rule whose period ends **latest** governs. With no candidate the default applies: 10 years
from the end of the record's calendar year, basis "default" (GLOBAL_PLAN G1).

Which documents are statutory records at all is `retained_types`: the trade records every
jurisdiction keeps (`TRADE_RECORD_TYPES`), the types a pack's legacy `record_retention` names and
the types any of its retention rows name. Other documents are never kept after a deletion
(ADR 0282 §1: a deliberate exception to "unknown means keep"; a pack keeps a type by naming it).

Pure: reads pack data, never a database; never branches on a country (hard rule 9).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES, CountryPack
from app.packs.facts import RetentionRule
from app.services.retention.dates import RecordDates, add_years, end_of_calendar_year, start_of

DEFAULT_YEARS: Final = 10
DEFAULT_BASIS: Final = "default"
BASIS_MAX_LENGTH: Final = 120  # documents.retention_basis


@dataclass(frozen=True, slots=True)
class RetentionDecision:
    retain_until: date
    basis: str  # "IN:GST_RECORDS", "EU:ACCOUNTING_VOUCHERS:DE" or "default"
    start_assumed: bool


def basis_of(pack: CountryPack, rule: RetentionRule) -> str:
    """The stable key of a rule: pack code, rule code, and the member state when it has one."""
    parts = [pack.code, rule.code]
    if rule.member_state is not None:
        parts.append(rule.member_state)
    return ":".join(parts)[:BASIS_MAX_LENGTH]


def default_decision(record_date: date) -> RetentionDecision:
    return RetentionDecision(
        add_years(end_of_calendar_year(record_date), DEFAULT_YEARS), DEFAULT_BASIS, False
    )


def _applies(
    rule: RetentionRule, document_type: str, direction: TradeDirection | None, on: date
) -> bool:
    if document_type not in rule.document_types or not rule.in_force(on):
        return False
    return rule.direction is None or direction is None or rule.direction is direction


def _unique(packs: Iterable[CountryPack]) -> list[CountryPack]:
    seen: dict[tuple[str, str | None], CountryPack] = {}
    for pack in packs:
        seen.setdefault((pack.code, pack.member_state), pack)
    return list(seen.values())


def candidates(
    document_type: str,
    direction: TradeDirection | None,
    record_date: date,
    packs: Sequence[CountryPack],
    facts: RecordDates,
) -> list[RetentionDecision]:
    """Every applicable rule's decision, in pack and rule order."""
    out: list[RetentionDecision] = []
    for pack in _unique(packs):
        for rule in pack.retention:
            if not _applies(rule, document_type, direction, record_date):
                continue
            start, assumed = start_of(rule.start, record_date, facts)
            out.append(
                RetentionDecision(add_years(start, rule.years), basis_of(pack, rule), assumed)
            )
    return out


def decide(
    document_type: str,
    direction: TradeDirection | None,
    record_date: date,
    packs: Sequence[CountryPack],
    facts: RecordDates,
) -> RetentionDecision:
    """The applicable decision ending latest (`latest`). No applicable rule: the default."""
    found = candidates(document_type, direction, record_date, packs, facts)
    if not found:
        return default_decision(record_date)
    return latest(*found)


def latest(first: RetentionDecision, *others: RetentionDecision) -> RetentionDecision:
    """The decision ending latest; on a tie, an exact start before an assumed one, then by
    basis."""
    return min(
        (first, *others), key=lambda d: (-d.retain_until.toordinal(), d.start_assumed, d.basis)
    )


def retained_types(packs: Sequence[CountryPack]) -> frozenset[str]:
    """Document types kept as statutory records when a workspace governed by `packs` is
    deleted."""
    types: set[str] = set(TRADE_RECORD_TYPES)
    for pack in packs:
        if pack.record_retention is not None:
            types |= pack.record_retention.document_types
        for rule in pack.retention:
            types |= set(rule.document_types)
    return frozenset(types)
