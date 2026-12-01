"""Freight quote reading: the charges the AI would have read from a forwarder's reply against
the quote lines the person entered (ADR 0210 §6).

- Each charge is (code, side, basis, currency, unit amount). Scored once the person has entered the
  quote (its status left `requested`); each charge in either set is a field: 1.0 when both have it.
- Verdict: the same charges → match; some in common → partial; none → miss. The quote never
  entered by the end of the window → no human action.
- An AI-read quote always waits for a person (ADR 0057): no critical errors.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from decimal import Decimal

from app.core.shadow import ShadowJob, Verdict
from app.core.tracking_constants import FreightQuoteStatus
from app.repositories.shadow import QuoteView, ShadowObservationRepository
from app.services.shadow.comparators.base import Comparison, RunView, nothing_yet

type ChargeKey = tuple[str, str, str, str, Decimal]


def charge_key(code: str, side: str, basis: str, currency: str, amount: Decimal | str) -> ChargeKey:
    return (code, side, basis, currency.upper(), Decimal(str(amount)).normalize())


def _label(key: ChargeKey, n: int) -> str:
    code, side, basis, currency, amount = key
    return f"{code}/{side}/{basis}/{currency}/{amount}#{n}"


class FreightQuoteReadingComparator:
    job = ShadowJob.FREIGHT_QUOTE_READING

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> QuoteView | None:
        quote_id = run.uuid_of("quote_id")
        return await repo.freight_quote(quote_id) if quote_id else None

    def compare(
        self, run: RunView, observed: QuoteView | None, *, now: datetime
    ) -> Comparison | None:
        if observed is None:
            return Comparison(Verdict.NO_HUMAN_ACTION, details={"reason": "quote_gone"})
        if observed.status == FreightQuoteStatus.REQUESTED.value or not observed.lines:
            return nothing_yet(run, now, "not_entered")
        ai = Counter(
            charge_key(c["code"], c["side"], c["basis"], c["currency"], c["unit_amount"])
            for c in run.output.get("charges", [])
        )
        person = Counter(
            charge_key(line.code, line.side, line.basis, line.currency, line.unit_amount)
            for line in observed.lines
        )
        scores: dict[str, float] = {}
        for key in sorted(set(ai) | set(person)):
            both = min(ai[key], person[key])
            for n in range(max(ai[key], person[key])):
                scores[_label(key, n)] = 1.0 if n < both else 0.0
        matched = sum(1 for v in scores.values() if v >= 1.0)
        if matched == len(scores):
            verdict = Verdict.MATCH
        elif matched:
            verdict = Verdict.PARTIAL
        else:
            verdict = Verdict.MISS
        return Comparison(
            verdict,
            field_scores=scores,
            details={"ai_charges": sum(ai.values()), "person_charges": sum(person.values())},
            human_action_at=observed.updated_at,
        )
