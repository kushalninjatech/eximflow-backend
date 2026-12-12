"""The collections desk's candidates, built by code per open item (pure, ADR 0456
"Collections desk (#82)").

Recipients are the buyer and the bank and their contacts from master data (snapshot facts
`party.<role>.*`); amounts come from records (`money` is set on every reminder and every message
about an amount); wording is our own templates (`copy.DESK_COLLECTIONS`). The desk proposes only
`send_payment_reminder` and `send_message` (never `move_money` or `change_bank_details`);
`ApprovalService.propose` and the autonomy gates decide who approves. Questions for a person are
tasks on the invoice (`tasks.add`). With no contact on file a message becomes a task. While a
complaint is open the reminder ladder waits. Ids are stable across turns: a proposal's id is its
item (rung), action and recipient (`proposal`), never the drafted body.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from pydantic import JsonValue

from app.ai.desks.candidates import (
    CandidateType,
    OpenItem,
    ProposalDraft,
    ProposeApproval,
    ask_person,
    candidate_id,
    wait,
)
from app.ai.desks.collections.items import (
    amount,
    as_day,
    complaint_open,
    count,
    currency,
    invoice_ref,
    money,
    outstanding,
    today,
)
from app.ai.desks.snapshot import Snapshot
from app.core import copy
from app.core.approval_constants import ActionType
from app.core.constants import Channel
from app.core.desk_constants import CandidateKind
from app.schemas.approval import MoneyIn, Reasoning

C = copy.DESK_COLLECTIONS


def _s(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _d(value: object) -> Decimal | None:
    return value if isinstance(value, Decimal) else None


def _recipient(snapshot: Snapshot, role: str) -> tuple[uuid.UUID, uuid.UUID, Channel, str] | None:
    """The party, its contact, the channel and its name, when master data has a contact."""
    party = _s(snapshot.value(f"party.{role}.id"))
    contact = _s(snapshot.value(f"party.{role}.contact"))
    channel = _s(snapshot.value(f"party.{role}.channel"))
    if party is None or contact is None or channel is None:
        return None
    name = _s(snapshot.value(f"party.{role}.name")) or C[f"no_{role}"]
    return uuid.UUID(party), uuid.UUID(contact), Channel(channel), name


def _name(snapshot: Snapshot, role: str) -> str:
    return _s(snapshot.value(f"party.{role}.name")) or C[f"no_{role}"]


def _draft(
    snapshot: Snapshot,
    *,
    action: ActionType,
    to: tuple[uuid.UUID, uuid.UUID, Channel, str],
    summary: str,
    subject: str,
    body: str,
    reasoning: Reasoning,
    value: Decimal,
    ccy: str,
) -> ProposalDraft:
    party, contact, channel, _ = to
    payload: dict[str, JsonValue] = {"subject": subject[:300], "body": body}
    return ProposalDraft(
        action_type=action,
        summary=summary[:200],
        subject_type="invoice",
        subject_id=snapshot.subject_id,
        channel=channel,
        recipient_party_id=party,
        recipient_contact_ids=(contact,),
        payload=payload,
        reasoning=reasoning,
        money=MoneyIn(amount=value, currency=ccy),
    )


def proposal(item: OpenItem, *, draft: ProposalDraft, label: str, priority: int) -> ProposeApproval:
    """A proposal whose id (and so the runtime's dedupe key) depends only on the item (whose key
    names the rung, e.g. `invoice_overdue:31_60`), the action and the recipient: the drafted body
    shows today's figures (days late, balance) without making a new approval every turn."""
    params = {
        "action": draft.action_type.value,
        "party": str(draft.recipient_party_id),
        "contacts": [str(c) for c in draft.recipient_contact_ids],
    }
    return ProposeApproval(
        id=candidate_id(item.key, CandidateKind.PROPOSE_APPROVAL, params),
        item_key=item.key,
        label=label,
        priority=priority,
        trigger_provenance=item.provenance,
        proposal=draft,
    )


def _ask(item: OpenItem, *, title: str, label: str, detail: str | None = None) -> CandidateType:
    return ask_person(
        item, title=title[:200], label=label[:200], detail=detail, due_at=item.deadline
    )


def candidates_for(
    snapshot: Snapshot, items: Sequence[OpenItem], now: datetime
) -> list[CandidateType]:
    out: list[CandidateType] = []
    for item in items:
        code, _, part = item.key.partition(":")
        match code:
            case "invoice_due_soon":
                out.append(_reminder(snapshot, item, "due_soon", now))
            case "invoice_overdue":
                out.append(_reminder(snapshot, item, part, now))
            case "short_payment":
                out += _short_payment(snapshot, item)
            case "payment_advice_unmatched":
                out.append(_advice(snapshot, item, part))
            case "advance_unapplied":
                out.append(_advance(snapshot, item, part))
            case "proceeds_deadline":
                when = item.deadline.date().isoformat() if item.deadline else "-"
                out.append(
                    _ask(
                        item,
                        title=C["task_realise"].format(invoice=invoice_ref(snapshot), date=when),
                        label=C["ask_realise"],
                    )
                )
            case "incentive_blocker":
                out.append(
                    _ask(
                        item,
                        title=C["task_incentive"].format(title=item.title),
                        label=C["ask_incentive"],
                    )
                )
            case "lc_maturity":
                out.append(_maturity(snapshot, item, now))
            case "complaint_open":
                out.append(wait(item, reason="complaint_open", label=C["wait_complaint"]))
            # --- #883 bank advice chase
            case "bank_advice_missing":
                out.append(_bank_advice(snapshot, item, part))
            # --- end #883
    return out


def _reminder(snapshot: Snapshot, item: OpenItem, template: str, now: datetime) -> CandidateType:
    """A payment reminder to the buyer in the template of the ageing bucket; a wait while a
    complaint is open; a task without a contact."""
    ref = invoice_ref(snapshot)
    if complaint_open(snapshot):
        return wait(item, reason="complaint_open", label=C["wait_reminder"].format(invoice=ref))
    ccy = currency(snapshot)
    left = outstanding(snapshot)
    due = as_day(snapshot.value("invoice.due_date"))
    due_text = due.isoformat() if due else "-"
    to = _recipient(snapshot, "buyer")
    if to is None:
        return _ask(
            item,
            title=C["task_chase"].format(buyer=_name(snapshot, "buyer"), invoice=ref),
            label=C["ask_chase"].format(invoice=ref),
        )
    late = (today(snapshot, now) - due).days if due else 0
    values = {
        "greeting": to[3],
        "invoice": ref,
        "amount": money(left, ccy),
        "due": due_text,
        "days": str(abs(late)),
    }
    template_ = copy.DESK_COLLECTIONS_REMINDERS[template]
    label = C["remind_buyer"].format(buyer=to[3], invoice=ref)
    draft = _draft(
        snapshot,
        action=ActionType.SEND_PAYMENT_REMINDER,
        to=to,
        summary=label,
        subject=template_["subject"].format(**values),
        body=template_["body"].format(**values),
        reasoning=Reasoning(
            trigger=C["reminder_trigger"].format(
                invoice=ref, amount=money(left, ccy), due=due_text
            ),
            reasoning=C["reminder_reasoning"].format(stage=item.title),
            if_approved=C["reminder_if_approved"].format(buyer=to[3]),
        ),
        value=left,
        ccy=ccy,
    )
    return proposal(item, draft=draft, label=label, priority=20)


def _short_payment(snapshot: Snapshot, item: OpenItem) -> list[CandidateType]:
    """A person books the difference as bank charges or asks the buyer; or the desk proposes
    asking the buyer."""
    ref = invoice_ref(snapshot)
    ccy = currency(snapshot)
    short = outstanding(snapshot)
    out: list[CandidateType] = [
        _ask(
            item,
            title=C["task_short"].format(amount=money(short, ccy), invoice=ref),
            label=C["ask_short"].format(amount=amount(short, ccy), currency=ccy),
            detail=C["task_short_detail"],
        )
    ]
    to = _recipient(snapshot, "buyer")
    if to is None:
        return out
    received = _d(snapshot.value("receipt.received")) or Decimal(0)
    values = {
        "greeting": to[3],
        "invoice": ref,
        "received": money(received, ccy),
        "short": money(short, ccy),
    }
    label = C["message_short"].format(buyer=to[3])
    draft = _draft(
        snapshot,
        action=ActionType.SEND_MESSAGE,
        to=to,
        summary=label,
        subject=C["short_subject"].format(**values),
        body=C["short_body"].format(**values),
        reasoning=Reasoning(
            trigger=C["short_trigger"].format(**values),
            reasoning=C["short_reasoning"],
            if_approved=C["message_if_approved"].format(party=to[3]),
        ),
        value=short,
        ccy=ccy,
    )
    out.append(proposal(item, draft=draft, label=label, priority=30))
    return out


def _advice(snapshot: Snapshot, item: OpenItem, payment_id: str) -> CandidateType:
    prefix = next(
        (
            f"{group}.{n}"
            for group in ("advice", "receipt.fx")
            for n in range(count(snapshot.value(f"{group}.count")))
            if snapshot.value(f"{group}.{n}.id") == payment_id
        ),
        "advice.0",
    )
    value = _d(snapshot.value(f"{prefix}.amount")) or Decimal(0)
    pccy = _s(snapshot.value(f"{prefix}.currency")) or currency(snapshot)
    return _ask(
        item,
        title=C["task_match"].format(amount=money(value, pccy), invoice=invoice_ref(snapshot)),
        label=C["ask_match"],
    )


def _advance(snapshot: Snapshot, item: OpenItem, advance_id: str) -> CandidateType:
    n = _index(snapshot, "advance", advance_id)
    value = _d(snapshot.value(f"advance.{n}.amount")) or Decimal(0)
    accy = _s(snapshot.value(f"advance.{n}.currency")) or currency(snapshot)
    return _ask(
        item,
        title=C["task_advance"].format(amount=money(value, accy), invoice=invoice_ref(snapshot)),
        label=C["ask_advance"],
    )


def _maturity(snapshot: Snapshot, item: OpenItem, now: datetime) -> CandidateType:
    """Wait until the bill matures; then ask the bank about the proceeds (a person without a
    contact)."""
    bill = _s(snapshot.value("lc.ref")) or C["no_ref"]
    if item.deadline is not None and now < item.deadline:
        return wait(
            item,
            reason="waiting_on_maturity",
            label=C["wait_maturity"].format(ref=bill),
            until=item.deadline,
        )
    to = _recipient(snapshot, "bank")
    ref = invoice_ref(snapshot)
    if to is None:
        return _ask(
            item,
            title=C["task_maturity"].format(ref=bill, invoice=ref),
            label=C["ask_maturity"].format(ref=bill),
        )
    ccy = _s(snapshot.value("lc.currency")) or currency(snapshot)
    value = _d(snapshot.value("lc.amount")) or outstanding(snapshot)
    when = item.deadline.date().isoformat() if item.deadline else "-"
    values = {
        "greeting": to[3],
        "ref": bill,
        "invoice": ref,
        "amount": money(value, ccy),
        "date": when,
    }
    label = C["message_bank"].format(bank=to[3], ref=bill)
    draft = _draft(
        snapshot,
        action=ActionType.SEND_MESSAGE,
        to=to,
        summary=label,
        subject=C["maturity_subject"].format(**values),
        body=C["maturity_body"].format(**values),
        reasoning=Reasoning(
            trigger=C["maturity_trigger"].format(**values),
            reasoning=C["maturity_reasoning"],
            if_approved=C["message_if_approved"].format(party=to[3]),
        ),
        value=value,
        ccy=ccy,
    )
    return proposal(item, draft=draft, label=label, priority=20)


def _index(snapshot: Snapshot, prefix: str, record_id: str) -> int:
    return next(
        (
            n
            for n in range(count(snapshot.value(f"{prefix}.count")))
            if snapshot.value(f"{prefix}.{n}.id") == record_id
        ),
        0,
    )


# --- #883 bank advice chase
def _bank_advice(snapshot: Snapshot, item: OpenItem, part: str) -> CandidateType:
    """Ask the exporter's own bank (the bank party of the account the payment landed in) for the
    inward remittance document of the payment; from round 1 the body says it is a reminder. A
    task for a person without a bank party or contact (never a guess at another bank)."""
    payment_id, _, round_text = part.rpartition(":")
    n = next(
        (
            i
            for i in range(count(snapshot.value("bank_advice.count")))
            if snapshot.value(f"bank_advice.{i}.payment_id") == payment_id
        ),
        None,
    )
    if n is None:
        # The payment is not in the snapshot: never message a bank picked for another payment.
        return _ask(item, title=item.title, label=C["ask_bank_advice"])
    ref = invoice_ref(snapshot)
    document = _s(snapshot.value("bank_advice.document")) or ""
    pccy = _s(snapshot.value(f"bank_advice.{n}.currency")) or currency(snapshot)
    value = _d(snapshot.value(f"bank_advice.{n}.amount")) or Decimal(0)
    on = as_day(snapshot.value(f"bank_advice.{n}.realised_on"))
    account = _s(snapshot.value(f"bank_advice.{n}.account")) or C["no_account"]
    values = {
        "document": document,
        "amount": money(value, pccy),
        "date": on.isoformat() if on else "-",
        "invoice": ref,
        "account": account,
    }
    role = f"ad_bank_{n}"
    party = _s(snapshot.value(f"party.{role}.id"))
    contact = _s(snapshot.value(f"party.{role}.contact"))
    channel = _s(snapshot.value(f"party.{role}.channel"))
    if party is None or contact is None or channel is None:
        return _ask(item, title=C["task_bank_advice"].format(**values), label=C["ask_bank_advice"])
    bank = _s(snapshot.value(f"party.{role}.name")) or C["no_bank"]
    to = (uuid.UUID(party), uuid.UUID(contact), Channel(channel), bank)
    follow_up = round_text.isdigit() and int(round_text) >= 1
    label = C["message_bank_advice"].format(bank=bank, document=document)
    draft = _draft(
        snapshot,
        action=ActionType.SEND_MESSAGE,
        to=to,
        summary=label,
        subject=C["bank_advice_subject"].format(**values),
        body=C["bank_advice_body_follow_up" if follow_up else "bank_advice_body"].format(
            greeting=bank, **values
        ),
        reasoning=Reasoning(
            trigger=C["bank_advice_trigger"].format(**values),
            reasoning=C["bank_advice_reasoning"].format(**values),
            if_approved=C["message_if_approved"].format(party=bank),
        ),
        value=value,
        ccy=pccy,
    )
    return proposal(item, draft=draft, label=label, priority=25)


# --- end #883


__all__ = ["candidates_for"]
