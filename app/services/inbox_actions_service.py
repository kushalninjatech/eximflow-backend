"""The inbox by hand (INB-01, INB-02, INB-04; ADR 0097): the manual twins of Smart inbox.

- `PATCH /inbox/threads/{id}`: assign to a member, archive, mark read (team-wide state, with an
  `If-Match` on the conversation's version). A newer message brings an archived conversation back
  to the inbox and makes it unread.
- `POST /inbox/threads/{id}/replies`: a reply written by a person. It goes through the composer
  (`MessageService.send`): recipients are the conversation's party contacts from master data (the
  sender's own contact record when it has one, else the party's primary), the person's send is the
  approval, and the outbox sends it inside the same provider thread where it can.
- `POST /inbox/messages/{id}/attachments/{attachment_id}/save`: the attachment becomes a document
  on a record (stored, scanned and versioned like any upload; files of other kinds are refused).
"""

from __future__ import annotations

import uuid
from typing import Any

from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.document_constants import DocumentSource
from app.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from app.core.http import ensure_version
from app.core.integration_constants import MessageDirection, ThreadChannel
from app.core.message_constants import MessageChannel
from app.core.permissions import Permission, permissions_for
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.message import MessageThread
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.intake import IntakeLookupRepository
from app.repositories.message import (
    MessageAttachmentRepository,
    MessageRepository,
    MessageThreadRepository,
)
from app.repositories.messaging import OutboundMessageRepository
from app.repositories.records import MemberDirectory
from app.schemas.document import DocumentUploadMeta, DocumentUploadResult, UploadedFile
from app.schemas.inbox import ThreadSummary
from app.schemas.messaging import (
    AttachmentSave,
    MessageCreate,
    OutboundMessageRead,
    ReplyCreate,
    ThreadUpdate,
)
from app.services.document_record_service import DocumentRecordService
from app.services.inbox_service import thread_summary
from app.services.message_service import MessageService
from app.services.subject_access import SubjectAccess

SUBJECT = "message_thread"
EXCERPT_CHARS = 4000


class InboxActionsService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        threads: MessageThreadRepository,
        messages: MessageRepository,
        attachments: MessageAttachmentRepository,
        outbound: OutboundMessageRepository,
        lookup: IntakeLookupRepository,
        members: MemberDirectory,
        storage: ObjectStorage,
        audit: AuditRepository,
        events: EventRepository,
        *,
        sender: MessageService,
        documents: DocumentRecordService,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._threads = threads
        self._messages = messages
        self._attachments = attachments
        self._outbound = outbound
        self._lookup = lookup
        self._members = members
        self._storage = storage
        self._audit = audit
        self._events = events
        self._sender = sender
        self._documents = documents

    # ---------------------------------------------------------------- assign, archive, read

    async def update(
        self, thread_id: uuid.UUID, data: ThreadUpdate, *, expected_version: int
    ) -> ThreadSummary:
        thread = await self._require(thread_id, lock=True)
        ensure_version(expected_version, thread.version)
        now = clock.now()
        sent = data.model_fields_set
        changes: dict[str, dict[str, Any]] = {}
        lines: list[str] = []
        if "assigned_to" in sent and data.assigned_to != thread.assigned_to:
            name = None
            if data.assigned_to is not None:
                member = (await self._members.by_ids([data.assigned_to])).get(data.assigned_to)
                if member is None or Permission.TRADE_READ not in permissions_for(member.role):
                    raise ValidationFailedError(
                        copy.INBOX_ACTIONS["assignee_not_member"],
                        details={"code": "assignee_not_member", "field": "assigned_to"},
                    )
                name = member.full_name or member.email
            changes["assigned_to"] = {
                "from": str(thread.assigned_to) if thread.assigned_to else None,
                "to": str(data.assigned_to) if data.assigned_to else None,
            }
            thread.assigned_to = data.assigned_to
            thread.assigned_at = now if data.assigned_to else None
            lines.append(
                copy.INBOX_ACTIONS["assigned"].format(name=name)
                if name
                else copy.INBOX_ACTIONS["unassigned"]
            )
        if data.archived is not None and data.archived != is_archived(thread):
            changes["archived_at"] = {
                "from": thread.archived_at.isoformat() if thread.archived_at else None,
                "to": now.isoformat() if data.archived else None,
            }
            thread.archived_at = now if data.archived else None
            lines.append(copy.INBOX_ACTIONS["archived" if data.archived else "unarchived"])
        if data.read is not None and data.read != (not is_unread(thread)):
            changes["read_at"] = {
                "from": thread.read_at.isoformat() if thread.read_at else None,
                "to": now.isoformat() if data.read else None,
            }
            thread.read_at = now if data.read else None
            thread.read_by = self._ctx.actor_id if data.read else None
            lines.append(copy.INBOX_ACTIONS["read" if data.read else "unread"])
        if not changes:
            return thread_summary(thread)
        thread.version += 1
        await self._threads.flush()
        await self._threads.refresh(thread)
        line = "; ".join(lines)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=thread.id,
            summary=line[:500],
            changes=changes,
        )
        payload: dict[str, Any] = {"fields": sorted(changes), "line": line}
        if "assigned_to" in changes and thread.assigned_to is not None:
            # Only the assignee needs to hear about it live (ADR 0028 audience).
            payload["assigned_to"] = str(thread.assigned_to)
        await self._events.append(
            self._ctx,
            type="inbox.thread_updated",
            subject_type=SUBJECT,
            subject_id=thread.id,
            payload=payload,
        )
        return thread_summary(thread)

    # ---------------------------------------------------------------- reply by hand

    async def reply(self, thread_id: uuid.UUID, data: ReplyCreate) -> OutboundMessageRead:
        thread = await self._require(thread_id, lock=True)
        if thread.party_id is None:
            raise ConflictError(copy.MESSAGES["thread_no_party"], details={"code": "no_party"})
        channel = (
            MessageChannel.WHATSAPP
            if thread.channel == ThreadChannel.WHATSAPP.value
            else MessageChannel.EMAIL
        )
        inbound = await self._outbound.inbound_texts(thread.id)
        contact_ids = list(data.contact_ids)
        if not contact_ids:
            sender = inbound[0].from_address if inbound else None
            contact = await self._lookup.reply_contact(thread.party_id, sender, channel.value)
            if contact is None:
                party = await self._lookup.party(thread.party_id)
                raise ConflictError(
                    copy.MESSAGES["thread_no_contact"].format(
                        party=(party.display_name or party.legal_name) if party else "",
                        channel=copy.MESSAGES[f"channel_{channel.value}"],
                    ),
                    details={"code": "no_recipient"},
                )
            contact_ids = [contact.id]
        fields = data.model_fields_set
        subject = data.subject
        if "subject" not in fields and data.template_id is None and channel is MessageChannel.EMAIL:
            subject = (
                copy.MESSAGES["reply_subject"].format(subject=thread.subject)[:300]
                if thread.subject and not thread.subject.lower().startswith("re:")
                else thread.subject
            )
        message = MessageCreate(
            subject_type=SubjectType.MESSAGE_THREAD,
            subject_id=thread.id,
            channel=channel,
            party_id=thread.party_id,
            contact_ids=contact_ids,
            template_id=data.template_id,
            body=data.body,
            document_ids=list(data.document_ids),
            send_at=data.send_at,
            confirm_first_contact=data.confirm_first_contact,
            **({"subject": subject} if subject is not None or "subject" in fields else {}),
        )
        read = await self._sender.send(
            message, thread=thread, inbound_excerpts=await self._excerpts(inbound)
        )
        # Replying means the conversation was read.
        if is_unread(thread):
            thread.read_at = clock.now()
            thread.read_by = self._ctx.actor_id
            thread.version += 1
            await self._threads.flush()
        return read

    async def _excerpts(self, inbound: list[Any]) -> list[str]:
        """The latest inbound texts, for the scanner's copied-instructions check (untrusted)."""
        out: list[str] = []
        for message in inbound:
            text = message.preview
            if message.body_text_key:
                try:
                    raw = await self._storage.get(self._ctx, message.body_text_key)
                    text = raw.decode("utf-8", "replace")
                except NotFoundError:
                    text = message.preview
            out.append(text[:EXCERPT_CHARS])
        return out

    # ---------------------------------------------------------------- save an attachment

    async def save_attachment(
        self, message_id: uuid.UUID, attachment_id: uuid.UUID, data: AttachmentSave
    ) -> DocumentUploadResult:
        message = await self._messages.get_by_id(message_id)
        if message is None:
            raise NotFoundError(copy.INBOX["message_not_found"])
        attachment = await self._attachments.get(attachment_id)
        if attachment is None or attachment.message_id != message.id:
            raise NotFoundError(copy.INBOX_ACTIONS["attachment_not_found"])
        if attachment.risk_reason:
            raise ConflictError(
                copy.INBOX_ACTIONS["attachment_risky"], details={"code": "attachment_risky"}
            )
        if attachment.storage_key is None:
            raise ConflictError(
                copy.INBOX_ACTIONS["attachment_not_stored"],
                details={"code": "attachment_not_stored"},
            )
        raw = await self._storage.get(self._ctx, attachment.storage_key)
        result = await self._documents.upload(
            DocumentUploadMeta(
                document_type_code=data.document_type_code,
                source=DocumentSource.RECEIVED,
                received_via_message_id=message.id
                if message.direction == MessageDirection.INBOUND.value
                else None,
            ),
            UploadedFile(attachment.filename, attachment.mime_type, raw),
            subject_type=data.subject_type,
            subject_id=data.subject_id,
        )
        if attachment.document_id is None:
            attachment.document_id = result.document.id
            await self._attachments.flush()
        line = copy.INBOX_ACTIONS["attachment_saved"].format(name=attachment.filename)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=attachment.thread_id,
            summary=line[:500],
            changes={"document": {"from": None, "to": str(result.document.id)}},
        )
        await self._events.append(
            self._ctx,
            type="inbox.attachment_saved",
            subject_type=SUBJECT,
            subject_id=attachment.thread_id,
            payload={
                "attachment_id": str(attachment.id),
                "document_id": str(result.document.id),
                "subject_type": data.subject_type.value,
                "subject_id": str(data.subject_id),
                "line": line,
            },
        )
        return result

    # ---------------------------------------------------------------- helpers

    async def _require(self, thread_id: uuid.UUID, *, lock: bool = False) -> MessageThread:
        thread = await (
            self._threads.get_locked(thread_id) if lock else self._threads.get(thread_id)
        )
        if thread is None:
            raise NotFoundError(
                copy.INBOX["thread_not_found"], context={"thread_id": str(thread_id)}
            )
        return thread


def is_archived(thread: MessageThread) -> bool:
    """Archived, unless a message arrived after it was archived."""
    if thread.archived_at is None:
        return False
    return thread.last_message_at is None or thread.last_message_at <= thread.archived_at


def is_unread(thread: MessageThread) -> bool:
    if thread.last_message_at is None:
        return False
    return thread.read_at is None or thread.read_at < thread.last_message_at
