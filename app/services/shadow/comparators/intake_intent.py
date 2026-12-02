"""Smart inbox intent: why the message was sent, judged by the person's next action (ADR 0210 §6).

Each person action on the message, its conversation or its party within the window says which
intents it answers (deterministic):

- an enquiry created from the message, or for its party → `rfq`
- a payment received from the party → `payment_advice`
- a sales order for the party → `purchase_order`
- a document filed from the message: BL draft → `bl_draft`, booking → `booking_confirmation`,
  PO → `purchase_order`, payment advice → `payment_advice`, certificates → `certificate`
- a reply on the conversation → `query`, `complaint`

The AI's intent answered by the person's first action → match; answered by a later action, or the
first answers one of its secondary intents → partial; otherwise → miss. No action → no human
action. Intent alone never sends or writes anything, so it has no critical errors.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pydantic import JsonValue

from app.core.intake_constants import IntakeIntent
from app.core.shadow import ShadowJob, Verdict
from app.repositories.shadow import ShadowObservationRepository
from app.services.shadow.comparators.base import Comparison, RunView, nothing_yet

DOCUMENT_INTENTS: dict[str, frozenset[IntakeIntent]] = {
    "BL_DRAFT": frozenset({IntakeIntent.BL_DRAFT}),
    "BKG": frozenset({IntakeIntent.BOOKING_CONFIRMATION}),
    "PO": frozenset({IntakeIntent.PURCHASE_ORDER}),
    "PAYMENT_ADVICE": frozenset({IntakeIntent.PAYMENT_ADVICE}),
    **{
        code: frozenset({IntakeIntent.CERTIFICATE})
        for code in ("COO", "COO_PREF", "HEALTH", "PHYTO", "FUMIG", "NWPD", "NONRAD", "COA")
    },
}
REPLY_INTENTS = frozenset({IntakeIntent.QUERY, IntakeIntent.COMPLAINT})


@dataclass(frozen=True)
class PersonAction:
    at: datetime
    kind: str
    intents: frozenset[IntakeIntent]


class IntakeIntentComparator:
    job = ShadowJob.INTAKE_INTENT

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> list[PersonAction]:
        message_id = run.uuid_of("message_id")
        thread_id = run.uuid_of("thread_id")
        party_id = run.uuid_of("party_id")
        since = run.time_of("message_at") or run.created_at
        until = run.observe_until
        if message_id is None:
            return []
        actions: list[PersonAction] = [
            PersonAction(at, "enquiry", frozenset({IntakeIntent.RFQ}))
            for at in await repo.requirements_created(
                message_id=message_id, party_id=party_id, since=since, until=until
            )
        ]
        for code, at in await repo.documents_from_message(message_id):
            intents = DOCUMENT_INTENTS.get(code)
            if intents:
                actions.append(PersonAction(at, f"document:{code}", intents))
        if party_id is not None:
            actions += [
                PersonAction(p.at, "payment", frozenset({IntakeIntent.PAYMENT_ADVICE}))
                for p in await repo.payments_received(
                    payer_party_id=party_id, since=since, until=until
                )
            ]
            actions += [
                PersonAction(at, "sales_order", frozenset({IntakeIntent.PURCHASE_ORDER}))
                for at in await repo.sales_orders_created(party_id, since=since, until=until)
            ]
        if thread_id is not None:
            actions += [
                PersonAction(at, "reply", REPLY_INTENTS)
                for at in await repo.thread_replies(thread_id, since=since, until=until)
            ]
        return sorted(actions, key=lambda a: a.at)

    def compare(
        self, run: RunView, observed: list[PersonAction], *, now: datetime
    ) -> Comparison | None:
        if not observed:
            return nothing_yet(run, now, "no_action")
        intent = run.output.get("intent")
        secondary = {str(i) for i in run.output.get("secondary_intents", [])}
        first = observed[0]
        answered = {i.value for a in observed for i in a.intents}
        details: dict[str, JsonValue] = {
            "first_action": first.kind,
            "actions": [*(a.kind for a in observed)],
            "answers": [*sorted(answered)],
        }
        if intent in {i.value for i in first.intents}:
            verdict = Verdict.MATCH
        elif intent in answered or secondary & {i.value for i in first.intents}:
            verdict = Verdict.PARTIAL
        else:
            verdict = Verdict.MISS
        return Comparison(verdict, details=details, human_action_at=first.at)
