"""The sales desk's candidates, built by code per open item (pure, ADR 0456 "Sales desk (#83)").

The recipient is the buyer and its contact from master data (snapshot facts `party.buyer.*`);
wording is our own templates (`copy.DESK_SALES`) with values from records; a quotation's
`send_document` carries the generated quotation document and the quotation record's total as its
money. The desk never drafts or prices a quotation: that is a task for a person (Draft with AI,
the cost sheet). Outward actions are proposals only: `send_message`, `send_reminder` and
`send_document` (ADR 0456 §2), and `ApprovalService.propose` with the autonomy gates decides who
approves; `send_document` has no gate, so a person always does. A follow-up waits until its
deadline. With no contact on file the candidate is a task for a person instead.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime, timedelta

from pydantic import JsonValue

from app.ai.desks.candidates import (
    CandidateType,
    OpenItem,
    ProposalDraft,
    ask_person,
    propose,
    wait,
)
from app.ai.desks.sales.items import (
    buyer_name,
    enquiry_ref,
    quotation_index,
    quote_name,
    s,
    strs,
    total,
)
from app.ai.desks.snapshot import Snapshot
from app.core import copy
from app.core.approval_constants import ActionType
from app.core.constants import Channel
from app.schemas.approval import MoneyIn, Reasoning

C = copy.DESK_SALES
# What this desk may propose (ADR 0456 §2, `AUTOMATION_ACTIONS[sales_desk]`).
# A follow-up on a quotation goes at least this long after the quotation was sent.
SENT_GRACE = timedelta(days=1)
ACTIONS = frozenset({ActionType.SEND_MESSAGE, ActionType.SEND_REMINDER, ActionType.SEND_DOCUMENT})


def _recipient(snapshot: Snapshot) -> tuple[uuid.UUID, uuid.UUID] | None:
    party = s(snapshot.value("party.buyer.id"))
    contact = s(snapshot.value("party.buyer.contact"))
    if party is None or contact is None:
        return None
    return uuid.UUID(party), uuid.UUID(contact)


def _owner(snapshot: Snapshot) -> uuid.UUID | None:
    owner = s(snapshot.value("req.owner"))
    return uuid.UUID(owner) if owner else None


def _day(value: object) -> str:
    return f"{value.day} {value:%b %Y}" if isinstance(value, date) else "-"


def _greeting(snapshot: Snapshot) -> str:
    name = s(snapshot.value("party.buyer.contact_name"))
    return C["greeting"].format(name=name) if name else C["greeting_plain"]


def message(
    snapshot: Snapshot,
    *,
    action: ActionType,
    to: tuple[uuid.UUID, uuid.UUID],
    summary: str,
    subject: str,
    body: str,
    reasoning: Reasoning,
    record: tuple[str, uuid.UUID] | None = None,
    attachments: Sequence[str] = (),
    money: MoneyIn | None = None,
) -> ProposalDraft:
    party, contact = to
    subject_type, subject_id = record or ("requirement", snapshot.subject_id)
    payload: dict[str, JsonValue] = {
        "subject": subject[:300],
        "body": f"{_greeting(snapshot)}\n\n{body}\n\n{C['sign_off']}",
        "attachments": list(attachments),
    }
    return ProposalDraft(
        action_type=action,
        summary=summary[:200],
        subject_type=subject_type,
        subject_id=subject_id,
        channel=Channel.EMAIL,
        recipient_party_id=party,
        recipient_contact_ids=(contact,),
        payload=payload,
        reasoning=reasoning,
        money=money,
    )


def _ask(
    snapshot: Snapshot, item: OpenItem, *, title: str, label: str, detail: str | None = None
) -> CandidateType:
    return ask_person(
        item,
        title=title[:200],
        label=label[:200],
        detail=detail,
        due_at=item.deadline,
        assignee_user_id=_owner(snapshot),
    )


def _waiting(
    item: OpenItem, now: datetime, label: str, *, not_before: datetime | None = None
) -> CandidateType | None:
    """Wait for the buyer until the item's deadline, and not before `not_before` (the case
    wakes then)."""
    until = max((t for t in (item.deadline, not_before) if t is not None), default=None)
    if until is not None and now < until:
        return wait(item, reason="waiting_on_buyer", label=label[:200], until=until)
    return None


def candidates_for(
    snapshot: Snapshot, items: Sequence[OpenItem], now: datetime
) -> list[CandidateType]:
    out: list[CandidateType] = []
    for item in items:
        code, _, part = item.key.partition(":")
        match code:
            case "rfq_gaps":
                out.append(_clarify(snapshot, item))
            case "clarifying_question_unanswered":
                out.append(_clarify_reminder(snapshot, item, now))
            case "quotation_to_draft":
                out.append(_draft(snapshot, item, part))
            case "quotation_draft_ready":
                n = quotation_index(snapshot, part)
                q = quote_name(snapshot, n) if n is not None else part
                out.append(
                    _ask(
                        snapshot,
                        item,
                        title=C["task_review"].format(quotation=q),
                        label=C["ask_review"].format(quotation=q),
                        detail=C["task_review_detail"],
                    )
                )
            case "quotation_unsent":
                out.append(_send_quotation(snapshot, item, part))
            case "quotation_expiring":
                out.append(_quotation_reminder(snapshot, item, part, now))
            case "counter_offer_open":
                n = quotation_index(snapshot, part)
                q = quote_name(snapshot, n) if n is not None else part
                out.append(
                    _ask(
                        snapshot,
                        item,
                        title=C["task_counter"].format(quotation=q, buyer=buyer_name(snapshot)),
                        label=C["ask_counter"].format(quotation=q),
                    )
                )
            case "po_received_to_compare":
                order = s(snapshot.value("so.ref")) or C["no_number"]
                out.append(
                    _ask(
                        snapshot,
                        item,
                        title=C["task_compare_po"].format(order=order),
                        label=C["ask_compare_po"],
                    )
                )
            case "po_differences_open":
                out += _po_differences(snapshot, item)
    return out


def _labels(gaps: Sequence[str]) -> list[str]:
    return [copy.DESK_SALES_FIELDS[g] for g in gaps if g in copy.DESK_SALES_FIELDS]


def _clarify(snapshot: Snapshot, item: OpenItem) -> CandidateType:
    ref = enquiry_ref(snapshot)
    buyer = buyer_name(snapshot)
    gaps = strs(snapshot.value("analysis.gaps"))
    labels = _labels(gaps)
    if snapshot.value("clarify.pending") is True:
        # The enquiry's analysis already proposed the question: it waits for a person.
        return wait(item, reason="already_requested", label=C["wait_clarify_pending"])
    to = _recipient(snapshot)
    # A person turned the analysis' question down: never ask the buyer again on our own.
    if snapshot.value("clarify.rejected") is True or to is None or not labels:
        return _ask(
            snapshot,
            item,
            title=C["task_clarify"].format(buyer=buyer, ref=ref, fields=", ".join(labels or gaps)),
            label=C["ask_clarify"].format(buyer=buyer),
        )
    label = C["send_clarify"].format(buyer=buyer)
    draft = message(
        snapshot,
        action=ActionType.SEND_MESSAGE,
        to=to,
        summary=label,
        subject=C["clarify_subject"].format(ref=ref),
        body=C["clarify_body"].format(ref=ref, questions="\n".join(f"- {line}" for line in labels)),
        reasoning=Reasoning(
            trigger=C["clarify_trigger"].format(ref=ref, fields=", ".join(labels)),
            reasoning=C["clarify_reasoning"],
            if_approved=C["clarify_if_approved"].format(buyer=buyer),
        ),
    )
    return propose(item, draft=draft, label=label, priority=10)


def _clarify_reminder(snapshot: Snapshot, item: OpenItem, now: datetime) -> CandidateType:
    ref = enquiry_ref(snapshot)
    buyer = buyer_name(snapshot)
    waiting = _waiting(item, now, C["wait_clarify"].format(buyer=buyer))
    if waiting is not None:
        return waiting
    to = _recipient(snapshot)
    if to is None:
        return _ask(
            snapshot,
            item,
            title=C["task_chase_clarify"].format(buyer=buyer, ref=ref),
            label=C["ask_chase"].format(buyer=buyer),
        )
    label = C["remind_clarify"].format(buyer=buyer)
    draft = message(
        snapshot,
        action=ActionType.SEND_REMINDER,
        to=to,
        summary=label,
        subject=C["clarify_reminder_subject"].format(ref=ref),
        body=C["clarify_reminder_body"].format(ref=ref),
        reasoning=Reasoning(
            trigger=C["clarify_reminder_trigger"].format(ref=ref),
            reasoning=C["clarify_reminder_reasoning"],
            if_approved=C["reminder_if_approved"].format(buyer=buyer),
        ),
    )
    return propose(item, draft=draft, label=label, priority=20)


def _draft(snapshot: Snapshot, item: OpenItem, part: str) -> CandidateType:
    ref = enquiry_ref(snapshot)
    if not part:
        return _ask(
            snapshot,
            item,
            title=C["task_draft"].format(ref=ref, buyer=buyer_name(snapshot)),
            label=C["ask_draft"],
            detail=C["task_draft_detail"],
        )
    n = quotation_index(snapshot, part)
    q = quote_name(snapshot, n) if n is not None else part
    return _ask(
        snapshot,
        item,
        title=C["task_finish"].format(quotation=q),
        label=C["ask_finish"].format(quotation=q),
        detail=C["task_draft_detail"],
    )


def _send_quotation(snapshot: Snapshot, item: OpenItem, part: str) -> CandidateType:
    """The quotation's own document to the buyer, with the quotation record's total as money;
    a task for a person when the document, the total or a contact is missing."""
    n = quotation_index(snapshot, part)
    q = quote_name(snapshot, n) if n is not None else part
    buyer = buyer_name(snapshot)
    if n is not None and snapshot.value(f"q.{n}.emailed") is True:
        # Emailed already: never proposed again (a new document changes the id, not the fact).
        return _ask(
            snapshot,
            item,
            title=C["task_mark_sent"].format(quotation=q),
            label=C["ask_mark_sent"].format(quotation=q),
        )
    if n is not None and snapshot.value(f"q.{n}.document_stale") is True:
        # The newest document no longer matches the quotation: regenerate before anything goes.
        return _ask(
            snapshot,
            item,
            title=C["task_regenerate"].format(quotation=q),
            label=C["ask_regenerate"].format(quotation=q),
        )
    to = _recipient(snapshot)
    amount = total(snapshot, n) if n is not None else None
    currency = s(snapshot.value(f"q.{n}.currency")) if n is not None else None
    document = s(snapshot.value(f"q.{n}.document")) if n is not None else None
    qid = s(snapshot.value(f"q.{n}.id")) if n is not None else None
    if to is None or amount is None or currency is None or document is None or qid is None:
        return _ask(
            snapshot,
            item,
            title=C["task_send"].format(quotation=q, buyer=buyer),
            label=C["ask_send"].format(quotation=q),
            detail=C["task_send_detail"],
        )
    label = C["send_quotation"].format(quotation=q, buyer=buyer)
    valid = snapshot.value(f"q.{n}.valid_until")
    draft = message(
        snapshot,
        action=ActionType.SEND_DOCUMENT,
        to=to,
        summary=label,
        subject=C["quotation_subject"].format(quotation=q, ref=enquiry_ref(snapshot)),
        body=C["quotation_body"].format(quotation=q, ref=enquiry_ref(snapshot), date=_day(valid)),
        reasoning=Reasoning(
            trigger=C["quotation_trigger"].format(quotation=q),
            reasoning=C["quotation_reasoning"],
            if_approved=C["quotation_if_approved"].format(quotation=q, buyer=buyer),
        ),
        record=("quotation", uuid.UUID(qid)),
        attachments=[document],
        money=MoneyIn(amount=amount, currency=currency),
    )
    return propose(item, draft=draft, label=label, priority=10)


def _quotation_reminder(
    snapshot: Snapshot, item: OpenItem, part: str, now: datetime
) -> CandidateType:
    n = quotation_index(snapshot, part)
    q = quote_name(snapshot, n) if n is not None else part
    buyer = buyer_name(snapshot)
    sent = snapshot.value(f"q.{n}.sent_at") if n is not None else None
    # Never on the turn of the send: at least a day after it, even when the validity is short.
    not_before = sent + SENT_GRACE if isinstance(sent, datetime) else None
    waiting = _waiting(
        item, now, C["wait_quotation"].format(quotation=q, buyer=buyer), not_before=not_before
    )
    if waiting is not None:
        return waiting
    to = _recipient(snapshot)
    qid = s(snapshot.value(f"q.{n}.id")) if n is not None else None
    valid = snapshot.value(f"q.{n}.valid_until") if n is not None else None
    if to is None or qid is None:
        return _ask(
            snapshot,
            item,
            title=C["task_chase_quotation"].format(buyer=buyer, quotation=q),
            label=C["ask_chase"].format(buyer=buyer),
        )
    label = C["remind_quotation"].format(buyer=buyer)
    draft = message(
        snapshot,
        action=ActionType.SEND_REMINDER,
        to=to,
        summary=label,
        subject=C["quotation_reminder_subject"].format(quotation=q),
        body=C["quotation_reminder_body"].format(quotation=q, date=_day(valid)),
        reasoning=Reasoning(
            trigger=C["quotation_reminder_trigger"].format(quotation=q, date=_day(valid)),
            reasoning=C["quotation_reminder_reasoning"],
            if_approved=C["reminder_if_approved"].format(buyer=buyer),
        ),
        record=("quotation", uuid.UUID(qid)),
    )
    return propose(item, draft=draft, label=label, priority=20)


def _po_differences(snapshot: Snapshot, item: OpenItem) -> list[CandidateType]:
    order = s(snapshot.value("so.ref")) or C["no_number"]
    out: list[CandidateType] = [
        _ask(
            snapshot,
            item,
            title=C["task_po_differences"].format(order=order),
            label=C["ask_po_differences"],
        )
    ]
    # Only what a person decided not to accept goes to the buyer as an amendment request.
    rejected = strs(snapshot.value("po.rejected"))
    to = _recipient(snapshot)
    so = s(snapshot.value("so.id"))
    if not rejected or to is None or so is None:
        return out
    lines = "\n".join(f"- {copy.DESK_SALES_PO_DIFFERENCES.get(c, c)}" for c in rejected)
    buyer = buyer_name(snapshot)
    label = C["send_po_amendment"].format(buyer=buyer)
    draft = message(
        snapshot,
        action=ActionType.SEND_MESSAGE,
        to=to,
        summary=label,
        subject=C["po_amendment_subject"].format(order=order),
        body=C["po_amendment_body"].format(order=order, lines=lines),
        reasoning=Reasoning(
            trigger=C["po_amendment_trigger"].format(order=order, count=len(rejected)),
            reasoning=C["po_amendment_reasoning"],
            if_approved=C["po_amendment_if_approved"].format(buyer=buyer),
        ),
        record=("sales_order", uuid.UUID(so)),
    )
    out.append(propose(item, draft=draft, label=label, priority=30))
    return out


__all__ = ["ACTIONS", "candidates_for", "message"]
