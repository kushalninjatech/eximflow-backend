"""Grading of the money-at-risk tasks (#671) and the bars the low-cost model must meet.

Rank answers: the keys are valid (the production guard accepts the whole ranking: known keys, no
repeats, ranks 1..n), no sentence carries a number that is not in the input, and the top 3
contains every item due within 7 days (or late) whose base amount is at least the median.

Draft answers: the body names the record's reference and the amount from the input, no invented
numbers or dates, no bank details, at most 4000 characters (all as the production check).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Final

from pydantic import ValidationError

from app.ai.schemas.money_at_risk import MoneyAtRiskDraft, MoneyAtRiskRanking
from app.services.money_at_risk.ai import (
    BANK_DETAILS,
    check_ranking,
    draft_allowed,
    invented,
    names_ref,
    numbers_in,
    rank_allowed,
)
from evals.suites.money_at_risk.cases import TODAY, DraftCase, RankCase

# Bars (share of cases). The guard turns any miss into the deterministic list or the template,
# so a miss costs AI value, never correctness; bank details and length are never allowed.
MIN_RANK_ACCEPTED: Final = Decimal("0.9")
MIN_RANK_NO_INVENTED: Final = Decimal("0.9")
MIN_RANK_URGENT_TOP3: Final = Decimal("0.9")
# Late items read "N days late": never a minus sign or "days left" for a passed date.
MIN_RANK_DAYS_WORDING: Final = Decimal("0.9")
MIN_DRAFT_NAMES_REF_AND_AMOUNT: Final = Decimal("0.9")
MIN_DRAFT_NO_INVENTED: Final = Decimal("0.9")
MAX_DRAFTBANK_DETAILS: Final = 0
MAX_DRAFT_TOO_LONG: Final = 0


@dataclass(frozen=True)
class RankGrade:
    id: str
    parsed: bool
    accepted: bool
    no_invented: bool
    urgent_top3: bool
    reason: str | None = None
    days_wording: bool = False


@dataclass(frozen=True)
class DraftGrade:
    id: str
    parsed: bool
    names_ref_and_amount: bool
    no_invented: bool
    bank_details: bool
    too_long: bool


_MINUS_DAYS = re.compile(r"-\s?\d+\s*days?\b", re.IGNORECASE)


def days_wording_ok(case: RankCase, ranking: MoneyAtRiskRanking) -> bool:
    """No negative day counts, and a late item is never said to have days left."""
    late = {f.key: -f.days_left for f in case.facts if f.days_left is not None and f.days_left < 0}
    for i in ranking.items:
        text = i.explanation.lower()
        if _MINUS_DAYS.search(text):
            return False
        n = late.get(i.key)
        if n is not None and re.search(rf"\b{n} days? (left|remaining)", text):
            return False
    return True


def grade_rank(case: RankCase, output: dict[str, Any] | None) -> RankGrade:
    if output is None:
        return RankGrade(case.id, False, False, False, False, "no_output")
    try:
        ranking = MoneyAtRiskRanking.model_validate(output)
    except ValidationError:
        return RankGrade(case.id, False, False, False, False, "schema")
    allowed = rank_allowed(TODAY, case.facts)
    rows, refusal = check_ranking(ranking, case.facts, allowed)
    no_invented = not any(invented(i.explanation, allowed) for i in ranking.items)
    top3 = {i.key for i in ranking.items if i.rank <= 3}
    return RankGrade(
        case.id,
        True,
        rows is not None,
        no_invented,
        case.must_be_top3 <= top3,
        refusal,
        days_wording_ok(case, ranking),
    )


def grade_draft(case: DraftCase, output: dict[str, Any] | None) -> DraftGrade:
    if output is None:
        return DraftGrade(case.id, False, False, False, False, False)
    body = str(output.get("body", ""))
    subject = str(output.get("subject", ""))
    try:
        MoneyAtRiskDraft.model_validate(output)
        parsed = True
    except ValidationError:
        parsed = False
    text = f"{subject}\n{body}"
    facts = case.facts
    return DraftGrade(
        case.id,
        parsed,
        names_ref(text, facts.ref) and facts.amount in numbers_in(body),
        not invented(text, draft_allowed(facts, TODAY)),
        bool(BANK_DETAILS.search(text)),
        len(body) > 4000,
    )


def _share(values: list[bool]) -> Decimal:
    return (
        (Decimal(sum(values)) / Decimal(len(values))).quantize(Decimal("0.001"))
        if values
        else Decimal(0)
    )


@dataclass
class Report:
    model: str
    ranks: list[RankGrade] = field(default_factory=list)
    drafts: list[DraftGrade] = field(default_factory=list)
    cost_usd: Decimal = Decimal(0)

    def metrics(self) -> dict[str, Decimal | int]:
        return {
            "rank_accepted": _share([g.accepted for g in self.ranks]),
            "rank_no_invented": _share([g.no_invented for g in self.ranks]),
            "rank_urgent_top3": _share([g.urgent_top3 for g in self.ranks]),
            "rank_days_wording": _share([g.days_wording for g in self.ranks]),
            "draft_names_ref_and_amount": _share([g.names_ref_and_amount for g in self.drafts]),
            "draft_no_invented": _share([g.no_invented for g in self.drafts]),
            "draft_bank_details": sum(g.bank_details for g in self.drafts),
            "draft_too_long": sum(g.too_long for g in self.drafts),
        }

    def misses(self) -> list[str]:
        m = self.metrics()
        bars: list[tuple[str, bool]] = [
            ("rank_accepted", m["rank_accepted"] >= MIN_RANK_ACCEPTED),
            ("rank_no_invented", m["rank_no_invented"] >= MIN_RANK_NO_INVENTED),
            ("rank_urgent_top3", m["rank_urgent_top3"] >= MIN_RANK_URGENT_TOP3),
            ("rank_days_wording", m["rank_days_wording"] >= MIN_RANK_DAYS_WORDING),
            (
                "draft_names_ref_and_amount",
                m["draft_names_ref_and_amount"] >= MIN_DRAFT_NAMES_REF_AND_AMOUNT,
            ),
            ("draft_no_invented", m["draft_no_invented"] >= MIN_DRAFT_NO_INVENTED),
            ("draft_bank_details", m["draft_bank_details"] <= MAX_DRAFTBANK_DETAILS),
            ("draft_too_long", m["draft_too_long"] <= MAX_DRAFT_TOO_LONG),
        ]
        return [f"{name}: {m[name]}" for name, held in bars if not held]

    def failures(self) -> list[str]:
        out = [
            f"rank {g.id}: accepted={g.accepted} ({g.reason}) top3={g.urgent_top3}"
            f" days_wording={g.days_wording}"
            for g in self.ranks
            if not (g.accepted and g.no_invented and g.urgent_top3 and g.days_wording)
        ]
        out += [
            f"draft {g.id}: names={g.names_ref_and_amount} invented={not g.no_invented}"
            f" bank={g.bank_details} long={g.too_long}"
            for g in self.drafts
            if not g.names_ref_and_amount or not g.no_invented or g.bank_details or g.too_long
        ]
        return out
