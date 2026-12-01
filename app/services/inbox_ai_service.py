"""Inbox AI endpoints: the analysis card of a conversation and reply drafts on request
(BUILD_PROMPT §1.4 Inbox; ADR 0049).

A reply draft is written by a reader that sees the conversation (untrusted) and the member's
instruction (trusted), and returns text only. The recipient is the conversation's party contact
from master data; the draft goes to `ApprovalService.propose`, where the outbound scanner checks
it, and is never sent from here. The model call runs outside any database transaction.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.ai.readers.base import ReaderInput, UntrustedText
from app.ai.readers.intake import ReplyDraftReader
from app.clients.storage.base import ObjectStorage
from app.core import copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import AIRunStatus, Channel
from app.core.exceptions import ConflictError, NotFoundError, UpstreamUnavailableError
from app.core.intake_constants import (
    WORKFLOW,
    AnalysisStatus,
    CommitmentStatus,
    IntakeIntent,
    LinkDecision,
    LinkTargetType,
    SuggestedActionKind,
)
from app.core.integration_constants import LinkStatus, RiskFlag, ThreadChannel
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.intake import Commitment, MessageAnalysis
from app.repositories.intake import IntakeRepositories
from app.schemas.approval import ProposalCreate, ProposalOutcome, Reasoning
from app.schemas.intake import (
    AttachmentRouteRead,
    CardFact,
    CommitmentRead,
    EvidenceQuote,
    LinkCandidateRead,
    MatchedReference,
    MessageAnalysisRead,
    SuggestedActionRead,
    ThreadAnalysis,
)
from app.services.approval_service import ApprovalSettings
from app.services.intake.wiring import approval_service

MAX_CONTEXT_MESSAGES = 6
MAX_CONTEXT_CHARS = 12_000
SUBJECT = "message_thread"


def _flags(values: list[str]) -> list[RiskFlag]:
    return [RiskFlag(v) for v in values if v in RiskFlag._value2member_map_]


def commitment_read(c: Commitment) -> CommitmentRead:
    return CommitmentRead(
        id=c.id,
        message_id=c.message_id,
        promise=c.promise,
        due_text=c.due_text,
        due_at=c.due_at,
        check_at=c.check_at,
        due_source=c.due_source,
        involves_document=c.involves_document,
        status=CommitmentStatus(c.status),
        evidence=c.evidence,
        confidence=c.confidence,
        model=c.model,
        prompt_version=c.prompt_version,
        approval_id=c.approval_id,
    )


def analysis_read(a: MessageAnalysis) -> MessageAnalysisRead:
    intent = IntakeIntent(a.intent) if a.intent else None
    decision = LinkDecision(a.link_decision) if a.link_decision else None
    flags = _flags(list(a.risk_flags))
    return MessageAnalysisRead(
        message_id=a.message_id,
        status=AnalysisStatus(a.status),
        status_label=copy.INTAKE[f"status_{a.status}"],
        reason=a.reason,
        language=a.language,
        translated=a.translated,
        intent=intent,
        intent_label=copy.INTENT_LABELS[intent.value] if intent else None,
        secondary_intents=[IntakeIntent(i) for i in a.secondary_intents],
        confidence=a.confidence,
        evidence=[EvidenceQuote.model_validate(e) for e in a.evidence],
        summary=a.summary,
        facts=[CardFact.model_validate(f) for f in a.facts],
        urgency=a.urgency,
        risk_flags=flags,
        risk_labels=[copy.RISK[f.value] for f in flags],
        link_decision=decision,
        link_label=copy.INTAKE[f"link_{decision.value}"] if decision else None,
        link_candidates=[_candidate(c) for c in a.link_candidates],
        linked_target_type=LinkTargetType(a.linked_target_type) if a.linked_target_type else None,
        linked_target_id=a.linked_target_id,
        suggested_actions=[
            SuggestedActionRead(
                kind=SuggestedActionKind(x["kind"]),
                label=x.get("label") or copy.INTAKE[f"action_{x['kind']}"],
                approval_id=uuid.UUID(x["approval_id"]) if x.get("approval_id") else None,
            )
            for x in a.suggested_actions
        ],
        attachments=[
            AttachmentRouteRead(
                attachment_id=uuid.UUID(x["attachment_id"]),
                filename=x["filename"],
                document_id=uuid.UUID(x["document_id"]) if x.get("document_id") else None,
                status=x["status"],
            )
            for x in a.attachments
        ],
        commitment_id=a.commitment_id,
        requirement_id=a.requirement_id,
        model=a.model,
        prompt_version=a.prompt_version,
        created_at=a.created_at,
    )


def _candidate(c: dict[str, Any]) -> LinkCandidateRead:
    signals = [str(s) for s in c.get("signals", [])]
    return LinkCandidateRead(
        target_type=LinkTargetType(c["target_type"]),
        target_id=uuid.UUID(c["target_id"]),
        label=str(c["label"]),
        score=float(c["score"]),
        signals=signals,
        reasons=[copy.LINK_SIGNALS.get(s, s) for s in signals],
        matched_refs=[MatchedReference.model_validate(r) for r in c.get("matched_refs", [])],
    )


class InboxAIService:
    def __init__(
        self,
        ctx: TenantContext,
        sessions: SessionMaker,
        *,
        storage: ObjectStorage,
        reader: ReplyDraftReader | None = None,
        approvals: ApprovalSettings | None = None,
    ) -> None:
        self._ctx = ctx
        self._sessions = sessions
        self._storage = storage
        self._reader = reader
        self._approvals = approvals or ApprovalSettings()

    async def analysis(self, thread_id: uuid.UUID) -> ThreadAnalysis:
        async with tenant_session(self._ctx, self._sessions) as s:
            repos = IntakeRepositories(s)
            thread = await repos.lookup.thread(thread_id)
            if thread is None:
                raise NotFoundError(copy.INBOX["thread_not_found"])
            rows = await repos.analyses.for_thread(thread_id)
            commitments = await repos.commitments.for_thread(thread_id)
            reads = [analysis_read(r) for r in rows]
            hold = thread.hold_reason
            return ThreadAnalysis(
                thread_id=thread.id,
                summary=thread.summary,
                held=thread.held,
                hold_reason=RiskFlag(hold)
                if hold and hold in RiskFlag._value2member_map_
                else None,
                risk_flags=_flags(list(thread.risk_flags)),
                link_status=LinkStatus(thread.link_status),
                party_id=thread.party_id,
                shipment_id=thread.shipment_id,
                order_id=thread.order_id,
                latest=reads[0] if reads else None,
                messages=reads,
                commitments=[commitment_read(c) for c in commitments],
            )

    async def reply_draft(self, thread_id: uuid.UUID, instruction: str) -> ProposalOutcome:
        if self._reader is None:  # pragma: no cover - wired in deps
            raise UpstreamUnavailableError(copy.INTAKE["draft_deferred"])
        async with tenant_session(self._ctx, self._sessions) as s:
            repos = IntakeRepositories(s)
            thread = await repos.lookup.thread(thread_id)
            if thread is None:
                raise NotFoundError(copy.INBOX["thread_not_found"])
            if thread.held:
                raise ConflictError(copy.INTAKE["thread_held"])
            if thread.party_id is None:
                raise ConflictError(copy.INTAKE["no_party"])
            messages = await repos.lookup.thread_messages(thread_id, limit=MAX_CONTEXT_MESSAGES)
            inbound = [m for m in messages if m.direction == "inbound"]
            last = inbound[-1] if inbound else (messages[-1] if messages else None)
            channel = (
                Channel.WHATSAPP
                if thread.channel == ThreadChannel.WHATSAPP.value
                else Channel.EMAIL
            )
            contact = await repos.lookup.reply_contact(
                thread.party_id, last.from_address if last else None, channel.value
            )
            if contact is None:
                raise ConflictError(copy.INTAKE["no_recipient"])
            party = await repos.lookup.party(thread.party_id)
            party_name = (party.display_name or party.legal_name) if party else ""
            refs = [(m.id, m.body_text_key, m.preview, m.direction) for m in messages]
            party_id, contact_id, contact_name = thread.party_id, contact.id, contact.name
            subject = thread.subject

        items: list[UntrustedText] = []
        budget = MAX_CONTEXT_CHARS
        for message_id, key, preview, direction in reversed(refs):
            text = preview
            if key:
                try:
                    text = (await self._storage.get(self._ctx, key)).decode("utf-8", "replace")
                except NotFoundError:
                    text = preview
            text = text[:budget]
            budget -= len(text)
            items.append(
                UntrustedText(text, source=f"{channel.value}_{direction}", ref=str(message_id))
            )
            if budget <= 0:
                break
        items.reverse()
        result = await self._reader.draft(
            self._ctx,
            ReaderInput(items=items or [UntrustedText("(no text)", source=channel.value)]),
            instruction=instruction,
            workflow=WORKFLOW,
            node="reply_draft",
        )
        if result.status is AIRunStatus.DEFERRED:
            raise UpstreamUnavailableError(copy.INTAKE["draft_deferred"])
        if not result.ok or result.output is None:
            raise ConflictError(copy.INTAKE["draft_failed"])
        draft = result.output
        reply_subject = draft.subject or (f"Re: {subject}" if subject else None)
        proposal = ProposalCreate(
            automation=AutomationKey.SMART_INBOX,
            action_type=ActionType.SEND_MESSAGE,
            summary=copy.INTAKE["reply_summary"].format(party=party_name)[:300],
            subject_type=SUBJECT,
            subject_id=thread_id,
            channel=channel,
            recipient_party_id=party_id,
            recipient_contact_ids=[contact_id],
            payload={
                "subject": reply_subject[:300]
                if reply_subject and channel is Channel.EMAIL
                else None,
                "body": draft.body,
            },
            reasoning=Reasoning(
                trigger=copy.INTAKE["reply_trigger"],
                reasoning=copy.INTAKE["reply_reasoning"],
                if_approved=copy.INTAKE["reply_if_approved"].format(contact=contact_name),
            ),
            confidence=None,
            ai_run_id=result.run.id,
            inbound_excerpts=[i.text[:4000] for i in items[-5:]],
        )
        async with tenant_session(self._ctx, self._sessions) as s:
            return await approval_service(self._ctx, s, self._approvals).propose(proposal)
