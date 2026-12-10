"""The documentation desk's candidates, built by code per open item (pure, ADR 0456
"Documentation desk (#80)").

Recipients are the forwarder, carrier, supplier or bank party and its contact from master data
(snapshot facts `party.<role>.*`); wording is our own templates (`copy.DESK_DOCUMENTATION`) with
values from records. Commands are only those the desk allows; outward actions are proposals
(`ApprovalService.propose` and the autonomy gates decide who approves). With no contact on file
the candidate is a task for a person instead. Ids come from the helpers, so the same action has
the same id turn after turn.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta

from pydantic import JsonValue

from app.ai.desks.candidates import (
    CandidateType,
    OpenItem,
    ProposalDraft,
    ask_person,
    propose,
    submit_command,
    wait,
)
from app.ai.desks.documentation.items import (
    CERTIFICATE_CODES,
    bank_set_ready,
    document_name,
    draft_findings,
    finding_text,
    lc_number,
    transport_name,
)
from app.ai.desks.documentation.snapshot import code_key
from app.ai.desks.snapshot import Snapshot
from app.core import copy
from app.core.approval_constants import ActionType
from app.core.constants import Channel
from app.core.desk_constants import HANDOFF_COMMAND, DeskKey
from app.schemas.approval import Reasoning

C = copy.DESK_DOCUMENTATION
# Ask for the transport document draft this long before the documents cut-off.
DRAFT_REMINDER_LEAD = timedelta(hours=48)
REQUIREMENTS_REFRESH = "shipment.requirements_refresh"
# Who provides a required document -> whose master-data contact a reminder goes to.
PROVIDER_ROLE = {"forwarder": "forwarder", "carrier": "carrier", "supplier": "supplier"}


def _s(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _recipient(snapshot: Snapshot, role: str) -> tuple[uuid.UUID, uuid.UUID, str] | None:
    """The party, its contact and its name, when master data has a contact with an email."""
    party = _s(snapshot.value(f"party.{role}.id"))
    contact = _s(snapshot.value(f"party.{role}.contact"))
    if party is None or contact is None:
        return None
    name = _s(snapshot.value(f"party.{role}.name")) or role
    return uuid.UUID(party), uuid.UUID(contact), name


def _party_name(snapshot: Snapshot, role: str) -> str:
    return _s(snapshot.value(f"party.{role}.name")) or role


def _ref(snapshot: Snapshot) -> str:
    return _s(snapshot.value("shipment.ref")) or str(snapshot.subject_id)


def _message(
    snapshot: Snapshot,
    *,
    action: ActionType,
    to: tuple[uuid.UUID, uuid.UUID, str],
    summary: str,
    subject: str,
    body: str,
    reasoning: Reasoning,
    attachments: Sequence[str] = (),
) -> ProposalDraft:
    party, contact, _ = to
    payload: dict[str, JsonValue] = {
        "subject": subject[:300],
        "body": body,
        "attachments": list(attachments),
    }
    return ProposalDraft(
        action_type=action,
        summary=summary[:200],
        subject_type="shipment",
        subject_id=snapshot.subject_id,
        channel=Channel.EMAIL,
        recipient_party_id=party,
        recipient_contact_ids=(contact,),
        payload=payload,
        reasoning=reasoning,
    )


def _reminder(
    item: OpenItem,
    snapshot: Snapshot,
    *,
    document: str,
    to: tuple[uuid.UUID, uuid.UUID, str],
    trigger: str,
    reasoning: str,
) -> CandidateType:
    ref = _ref(snapshot)
    name = to[2]
    due = C["reminder_due"].format(date=item.deadline.date().isoformat()) if item.deadline else ""
    label = C["remind_party"].format(party=name, document=document)
    draft = _message(
        snapshot,
        action=ActionType.SEND_REMINDER,
        to=to,
        summary=label,
        subject=C["reminder_subject"].format(ref=ref, document=document),
        body=C["reminder_body"].format(ref=ref, document=document, due=due),
        reasoning=Reasoning(
            trigger=trigger,
            reasoning=reasoning,
            if_approved=C["reminder_if_approved"].format(party=name),
        ),
    )
    return propose(item, draft=draft, label=label, priority=20)


def _ask(item: OpenItem, *, title: str, label: str, detail: str | None = None) -> CandidateType:
    return ask_person(
        item, title=title[:200], label=label[:200], detail=detail, due_at=item.deadline
    )


def candidates_for(
    snapshot: Snapshot, items: Sequence[OpenItem], now: datetime
) -> list[CandidateType]:
    out: list[CandidateType] = []
    ref = _ref(snapshot)
    for item in items:
        code, _, part = item.key.partition(":")
        match code:
            case "requirements_stale":
                out.append(
                    submit_command(
                        item,
                        command=REQUIREMENTS_REFRESH,
                        args={"shipment_id": str(snapshot.subject_id)},
                        label=C["refresh_requirements"],
                    )
                )
            case "required_doc_missing" | "required_doc_overdue" | "coo_or_certificate_missing":
                out += _required(snapshot, item, code, part, ref)
            case "bl_draft_awaited" | "bl_final_awaited":
                out.append(_transport_wait(snapshot, item, code, ref, now))
            case "bl_draft_to_check":
                doc = transport_name(snapshot)
                version = snapshot.value("td.version")
                out.append(
                    _ask(
                        item,
                        title=C["task_check_draft"].format(document=doc, version=version, ref=ref),
                        label=C["ask_check_draft"].format(document=doc, version=version),
                    )
                )
            case "bl_correction_pending":
                out.append(_correction(snapshot, item, ref))
            case "consistency_finding_open":
                out.append(_finding(snapshot, item, part, ref))
            case "lc_presentation_window":
                out += _presentation(snapshot, item, ref)
            case "collections_handoff":
                out.append(_handoff(snapshot, item, part))
    return out


def _required(
    snapshot: Snapshot, item: OpenItem, code: str, part: str, ref: str
) -> list[CandidateType]:
    original = next(
        (c for c in _list(snapshot.value("req.missing")) if code_key(c) == part), part.upper()
    )
    document = document_name(original, snapshot)
    out: list[CandidateType] = [
        _ask(
            item,
            title=C["task_upload"].format(document=document, ref=ref),
            label=C["ask_upload"].format(document=document),
        )
    ]
    if code != "required_doc_overdue" or original in CERTIFICATE_CODES:
        return out
    provider = _s(snapshot.value(f"req.{part}.provider")) or ""
    role = PROVIDER_ROLE.get(provider)
    to = _recipient(snapshot, role) if role else None
    if to is not None:
        out.append(
            _reminder(
                item,
                snapshot,
                document=document,
                to=to,
                trigger=C["reminder_trigger"].format(document=document, ref=ref),
                reasoning=C["reminder_reasoning"].format(party=to[2]),
            )
        )
    return out


def _list(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _transport_wait(
    snapshot: Snapshot, item: OpenItem, code: str, ref: str, now: datetime
) -> CandidateType:
    """Wait for the forwarder until the reminder time, then remind it (a person when master
    data has no contact)."""
    doc = transport_name(snapshot)
    role = "forwarder" if _recipient(snapshot, "forwarder") else "carrier"
    party = _party_name(snapshot, role)
    if code == "bl_draft_awaited":
        remind_at = item.deadline - DRAFT_REMINDER_LEAD if item.deadline else None
        wait_label = C["wait_draft"].format(document=doc, party=party)
        trigger = C["draft_trigger"].format(document=doc, ref=ref)
        reasoning = C["draft_reasoning"]
    else:
        remind_at = item.deadline
        wait_label = C["wait_final"].format(document=doc, party=party)
        trigger = C["final_trigger"].format(document=doc, ref=ref)
        reasoning = C["final_reasoning"]
    if remind_at is None or now < remind_at:
        return wait(item, reason="waiting_on_forwarder", label=wait_label, until=remind_at)
    to = _recipient(snapshot, role)
    if to is None:
        return _ask(
            item,
            title=C["task_chase"].format(party=party, document=doc, ref=ref),
            label=C["ask_chase"].format(party=party, document=doc),
        )
    return _reminder(item, snapshot, document=doc, to=to, trigger=trigger, reasoning=reasoning)


def _correction(snapshot: Snapshot, item: OpenItem, ref: str) -> CandidateType:
    """A correction request to the forwarder listing each finding and the value our records
    expect."""
    doc = transport_name(snapshot)
    version = snapshot.value("td.version")
    role = "forwarder" if _recipient(snapshot, "forwarder") else "carrier"
    to = _recipient(snapshot, role)
    if to is None:
        party = _party_name(snapshot, role)
        return _ask(
            item,
            title=C["task_amendment"].format(party=party, document=doc, ref=ref),
            label=C["ask_amendment"].format(document=doc),
        )
    findings = draft_findings(snapshot)
    lines = []
    for n in findings:
        field = _s(snapshot.value(f"finding.{n}.field")) or ""
        label = copy.FIELD_LABELS.get(field, field)
        reference = _s(snapshot.value(f"finding.{n}.reference")) or "MASTER"
        source = copy.SOURCE_LABELS.get(reference, reference)
        expected = _s(snapshot.value(f"finding.{n}.expected"))
        found = _s(snapshot.value(f"finding.{n}.found"))
        if expected and found:
            line = C["amendment_line"].format(
                field=label, found=found, expected=expected, source=source
            )
        elif expected:
            line = C["amendment_line_expected"].format(
                field=label, expected=expected, source=source
            )
        else:
            line = C["amendment_line_plain"].format(field=label, source=source)
        lines.append(line)
    label = C["request_amendment"].format(party=to[2])
    draft = _message(
        snapshot,
        action=ActionType.REQUEST_AMENDMENT,
        to=to,
        summary=label,
        subject=C["amendment_subject"].format(ref=ref, document=doc),
        body=C["amendment_body"].format(
            document=doc, version=version, ref=ref, lines="\n".join(lines)
        ),
        reasoning=Reasoning(
            trigger=C["amendment_trigger"].format(
                count=len(findings), document=doc, version=version, ref=ref
            ),
            reasoning=C["amendment_reasoning"],
            if_approved=C["amendment_if_approved"].format(party=to[2]),
        ),
    )
    return propose(item, draft=draft, label=label, priority=10)


def _finding(snapshot: Snapshot, item: OpenItem, finding_id: str, ref: str) -> CandidateType:
    count = snapshot.value("finding.count")
    n = next(
        (
            i
            for i in range(count if isinstance(count, int) else 0)
            if snapshot.value(f"finding.{i}.id") == finding_id
        ),
        0,
    )
    return _ask(
        item,
        title=C["task_finding"].format(ref=ref, finding=finding_text(snapshot, n)),
        label=C["ask_finding"],
    )


def _presentation(snapshot: Snapshot, item: OpenItem, ref: str) -> list[CandidateType]:
    lc = lc_number(snapshot)
    when = item.deadline.date().isoformat() if item.deadline else "-"
    out: list[CandidateType] = [
        _ask(
            item,
            title=C["task_present"].format(ref=ref, lc=lc, date=when),
            label=C["ask_present"].format(lc=lc),
            detail=C["task_present_detail"].format(date=when) if item.deadline else None,
        )
    ]
    to = _recipient(snapshot, "bank")
    if to is None or not bank_set_ready(snapshot):
        return out
    doc = transport_name(snapshot)
    label = C["send_bank_set"].format(bank=to[2])
    draft = _message(
        snapshot,
        action=ActionType.SEND_DOCUMENT,
        to=to,
        summary=label,
        subject=C["bank_set_subject"].format(ref=ref, lc=lc),
        body=C["bank_set_body"].format(ref=ref, lc=lc, date=when),
        reasoning=Reasoning(
            trigger=C["bank_set_trigger"].format(document=doc, ref=ref),
            reasoning=C["bank_set_reasoning"].format(lc=lc, date=when),
            if_approved=C["bank_set_if_approved"].format(bank=to[2]),
        ),
        attachments=_list(snapshot.value("lc.bank_set")),
    )
    out.append(propose(item, draft=draft, label=label, priority=10))
    return out


def _handoff(snapshot: Snapshot, item: OpenItem, invoice_id: str) -> CandidateType:
    count = snapshot.value("invoice.count")
    ref = (
        next(
            (
                _s(snapshot.value(f"invoice.{i}.ref"))
                for i in range(count if isinstance(count, int) else 0)
                if snapshot.value(f"invoice.{i}.id") == invoice_id
            ),
            None,
        )
        or C["no_invoice_number"]
    )
    return submit_command(
        item,
        command=HANDOFF_COMMAND,
        args={
            "subject_type": "invoice",
            "subject_id": invoice_id,
            "to_desk": DeskKey.COLLECTIONS.value,
            "reason": "bl_issued",
        },
        label=C["handoff"].format(invoice=ref),
    )


__all__ = ["candidates_for", "finding_text"]
