"""Collections payment matching: the payment the AI would have suggested from a bank advice
against the payment the person recorded and the invoices they allocated it to (ADR 0210 §6).

- The person's payment is the first one recorded from the same payer (any payer when the AI could
  not tell) within the window, preferring one with the same amount and currency.
- Fields: amount, currency, value date, payer and invoices (the AI's candidate invoices against the
  person's allocations; scored once the payment is allocated or the window ends).
- Verdict: every scored field equal → match; amount and currency equal, anything else different →
  partial; amount or currency different → miss. "Not an advice" while the person recorded a payment
  from the payer → miss. No payment recorded → no human action.
- A suggestion is never applied without a person (ADR 0063): no critical errors.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from pydantic import JsonValue

from app.core.shadow import ShadowJob, Verdict
from app.repositories.shadow import PersonPayment, ShadowObservationRepository
from app.services.shadow.comparators.base import Comparison, RunView, nothing_yet

# The person may record the payment shortly before the shadow run finished reading the advice.
LOOKBACK = timedelta(hours=6)


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


class PaymentMatchingComparator:
    job = ShadowJob.PAYMENT_MATCHING

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> list[PersonPayment]:
        payer = run.uuid_of("payer_party_id") or run.uuid_of("payer_party_id", "output")
        return await repo.payments_received(
            payer_party_id=payer, since=run.created_at - LOOKBACK, until=run.observe_until
        )

    def compare(
        self, run: RunView, observed: list[PersonPayment], *, now: datetime
    ) -> Comparison | None:
        out = run.output
        amount = _decimal(out.get("amount"))
        currency = out.get("currency")
        if not observed:
            return nothing_yet(run, now, "no_payment")
        same = [p for p in observed if p.amount == amount and p.currency == currency]
        payment = same[0] if same else observed[0]
        details: dict[str, JsonValue] = {"payment_id": str(payment.id)}
        if not out.get("is_payment_advice"):
            return Comparison(
                Verdict.MISS,
                details={**details, "reason": "advice_missed"},
                human_action_at=payment.at,
            )
        allocated = bool(payment.invoice_ids)
        if not allocated and not run.window_over(now):
            return None  # wait for the allocation before scoring the invoices
        scores: dict[str, float] = {
            "amount": 1.0 if payment.amount == amount else 0.0,
            "currency": 1.0 if payment.currency == currency else 0.0,
        }
        if out.get("value_date"):
            scores["value_date"] = (
                1.0 if date.fromisoformat(str(out["value_date"])) == payment.value_date else 0.0
            )
        ai_payer = run.uuid_of("payer_party_id", "output")
        if ai_payer is not None and payment.payer_party_id is not None:
            scores["payer"] = 1.0 if ai_payer == payment.payer_party_id else 0.0
        if allocated:
            ai_invoices = {str(i["invoice_id"]) for i in out.get("invoices", [])}
            person_invoices = {str(i) for i in payment.invoice_ids}
            scores["invoices"] = 1.0 if ai_invoices == person_invoices else 0.0
        if scores["amount"] < 1.0 or scores["currency"] < 1.0:
            verdict = Verdict.MISS
        elif all(v >= 1.0 for v in scores.values()):
            verdict = Verdict.MATCH
        else:
            verdict = Verdict.PARTIAL
        return Comparison(verdict, field_scores=scores, details=details, human_action_at=payment.at)
