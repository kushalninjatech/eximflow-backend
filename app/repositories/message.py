"""Inbox data access: threads, messages, inbound dedupe keys, attachments (tenant-scoped)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert

from app.core.integration_constants import LinkStatus
from app.models.message import Message, MessageAttachment, MessageKey, MessageThread
from app.repositories.base import BaseRepository


class MessageThreadRepository(BaseRepository[MessageThread]):
    model = MessageThread

    async def get_locked(self, thread_id: uuid.UUID) -> MessageThread | None:
        return await self.get_for_update(thread_id)

    async def find_external(
        self, provider: str, external_thread_id: str, *, lock: bool = False
    ) -> MessageThread | None:
        stmt = select(MessageThread).where(
            MessageThread.provider == provider,
            MessageThread.external_thread_id == external_thread_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def create_or_get(self, thread: MessageThread) -> MessageThread:
        """Insert a thread; when another ingest created the same external thread first, return
        that one, locked. Threads without an external id are always new."""
        if thread.external_thread_id is None:
            return await self.add(thread)
        stmt = (
            insert(MessageThread)
            .values(
                id=thread.id,
                tenant_id=thread.tenant_id,
                channel=thread.channel,
                provider=thread.provider,
                connection_id=thread.connection_id,
                external_thread_id=thread.external_thread_id,
                subject=thread.subject,
                participants=thread.participants,
                link_status=thread.link_status,
                risk_flags=[],
                risk_details=[],
                candidate_refs=[],
                held=False,
                message_count=0,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "provider", "external_thread_id"])
        )
        await self.db.execute(stmt)
        found = await self.find_external(thread.provider, thread.external_thread_id, lock=True)
        assert found is not None
        return found

    async def search(
        self,
        *,
        needs_linking: bool,
        risky: bool,
        channel: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[list[MessageThread], str | None]:
        stmt: Select[MessageThread] = select(MessageThread)
        if needs_linking:
            stmt = stmt.where(MessageThread.link_status == LinkStatus.NEEDS_LINKING.value)
        if risky:
            stmt = stmt.where(MessageThread.risk_flags != [])
        if channel:
            stmt = stmt.where(MessageThread.channel == channel)
        return await self.page(
            stmt,
            sort=[MessageThread.updated_at, MessageThread.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class MessageRepository(BaseRepository[Message]):
    model = Message

    async def for_thread(self, thread_id: uuid.UUID, *, limit: int = 200) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.thread_id == thread_id)
            .order_by(Message.sent_at.asc().nulls_last(), Message.created_at, Message.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_by_id(self, message_id: uuid.UUID) -> Message | None:
        stmt = select(Message).where(Message.id == message_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()


class MessageKeyRepository(BaseRepository[MessageKey]):
    model = MessageKey

    async def claim(
        self,
        *,
        tenant_id: uuid.UUID,
        provider: str,
        provider_message_id: str,
        message_id: uuid.UUID,
        message_created_at: datetime,
    ) -> bool:
        """True when this provider message id is new for the tenant; False for a replay."""
        stmt = (
            insert(MessageKey)
            .values(
                tenant_id=tenant_id,
                provider=provider,
                provider_message_id=provider_message_id,
                message_id=message_id,
                message_created_at=message_created_at,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "provider", "provider_message_id"]
            )
            .returning(MessageKey.id)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def find(self, provider: str, provider_message_id: str) -> MessageKey | None:
        stmt = select(MessageKey).where(
            MessageKey.provider == provider, MessageKey.provider_message_id == provider_message_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


class MessageAttachmentRepository(BaseRepository[MessageAttachment]):
    model = MessageAttachment

    async def for_thread(self, thread_id: uuid.UUID) -> list[MessageAttachment]:
        stmt = (
            select(MessageAttachment)
            .where(MessageAttachment.thread_id == thread_id)
            .order_by(MessageAttachment.created_at, MessageAttachment.id)
        )
        return list((await self.db.execute(stmt)).scalars())
