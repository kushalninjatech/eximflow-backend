"""Proposal jobs that send a templated message: Follow-ups and buyer updates (ADR 0210 §6).

What the AI would have sent at time T is compared with the messages a person sent the same party
themselves (composer or inbox reply: approvals with automation `manual`, ADR 0096):

- Follow-ups: "a message to the same party about the same item within ±24 h, or the item arriving
  first". A person's message within ±24 h → match; later → partial (agreed it was needed, not
  when). The item arriving before any person chased → false positive (the reminder wasn't
  needed). Neither by the end of the window → no human action.
- Buyer updates: a person's update to the buyer within ±24 h → match; later → partial; none by the
  end of the window → false positive (the person judged no update was needed). Silence counts
  against the AI here on purpose: autonomy gates read this rate, and only an update a person would
  also have sent agrees with them.

Every v1 message is template-worded (ADR 0210 §5.2), so there is no free text to judge.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.shadow import ShadowJob, Verdict
from app.repositories.shadow import PersonMessage, ShadowObservationRepository
from app.services.shadow.comparators.base import Comparison, RunView, nothing_yet

ON_TIME = timedelta(hours=24)


@dataclass(frozen=True)
class MessageObservation:
    messages: list[PersonMessage]
    # When the awaited item arrived (follow-ups only).
    arrived_at: datetime | None = None


async def _messages(
    repo: ShadowObservationRepository, run: RunView, party_key: str
) -> list[PersonMessage]:
    party_id = run.uuid_of(party_key)
    if party_id is None:
        return []
    return await repo.person_messages(
        party_id, since=run.created_at - ON_TIME, until=run.observe_until
    )


def _timing(run: RunView, message: PersonMessage) -> Verdict:
    return Verdict.MATCH if abs(message.at - run.created_at) <= ON_TIME else Verdict.PARTIAL


class FollowUpsComparator:
    job = ShadowJob.FOLLOW_UPS

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> MessageObservation:
        messages = await _messages(repo, run, "party_id")
        arrival = run.context.get("arrival")
        shipment_id = run.uuid_of("shipment_id")
        arrived: datetime | None = None
        if arrival == "document" and shipment_id and run.context.get("document_type"):
            arrived = await repo.document_arrived(
                shipment_id, str(run.context["document_type"]), since=run.created_at - ON_TIME
            )
        elif arrival == "milestone" and shipment_id and run.context.get("milestone"):
            arrived = await repo.milestone_done(shipment_id, str(run.context["milestone"]))
        elif arrival == "commitment" and (commitment_id := run.uuid_of("commitment_id")):
            arrived = await repo.commitment_kept(commitment_id)
        if arrived is not None and arrived > run.observe_until:
            arrived = None
        return MessageObservation(messages, arrived)

    def compare(
        self, run: RunView, observed: MessageObservation, *, now: datetime
    ) -> Comparison | None:
        first = observed.messages[0] if observed.messages else None
        arrived = observed.arrived_at
        if arrived is not None and (first is None or arrived < first.at):
            return Comparison(
                Verdict.FALSE_POSITIVE,
                details={"reason": "item_arrived", "arrived_at": arrived.isoformat()},
                human_action_at=arrived,
            )
        if first is None:
            return nothing_yet(run, now, "not_chased")
        return Comparison(
            _timing(run, first),
            details={"person_message_at": first.at.isoformat(), "action": first.action_type},
            human_action_at=first.at,
        )


class BuyerUpdatesComparator:
    job = ShadowJob.BUYER_UPDATES

    async def observe(self, repo: ShadowObservationRepository, run: RunView) -> MessageObservation:
        return MessageObservation(await _messages(repo, run, "recipient_party_id"))

    def compare(
        self, run: RunView, observed: MessageObservation, *, now: datetime
    ) -> Comparison | None:
        if not observed.messages:
            if not run.window_over(now):
                return None
            return Comparison(Verdict.FALSE_POSITIVE, details={"reason": "no_update_sent"})
        first = observed.messages[0]
        return Comparison(
            _timing(run, first),
            details={"person_message_at": first.at.isoformat(), "action": first.action_type},
            human_action_at=first.at,
        )
