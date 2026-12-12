"""Inbox data access: threads, messages, inbound dedupe keys, attachments (tenant-scoped)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Select, and_, func, not_, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.core.integration_constants import LinkStatus
from app.models.message import Message, MessageAttachment, MessageKey, MessageThread
from app.models.orders import SalesOrder
from app.models.shipment import Shipment
from app.repositories.base import BaseRepository


class MessageThreadRepository(BaseRepository[MessageThread]):
    model = MessageThread

    async def get_locked(self, thread_id: uuid.UUID) -> MessageThread | None:
        return await self.get_for_update(thread_id)

    async def link_targets_exist(
        self, shipment_id: uuid.UUID | None, order_id: uuid.UUID | None
    ) -> tuple[bool, bool]:
        """Whether the shipment / sales order a conversation is linked to exist (ADR 0040)."""
        shipment_ok = (
            shipment_id is None
            or (
                await self.db.execute(
                    select(Shipment.id).where(
                        Shipment.id == shipment_id, Shipment.archived_at.is_(None)
                    )
                )
            ).scalar_one_or_none()
            is not None
        )
        order_ok = (
            order_id is None
            or (
                await self.db.execute(select(SalesOrder.id).where(SalesOrder.id == order_id))
            ).scalar_one_or_none()
            is not None
        )
        return shipment_ok, order_ok

    async def find_external(
        self, provider: str, external_thread_id: str, *, lock: bool = False
    ) -> MessageThread | None:
        stmt = select(MessageThread).where(
            MessageThread.provider == provider,
            MessageThread.external_thread_id == external_thread_id,
        )
        # Identity lookup for ingestion/sending (#618): the one row per provider thread id, so a
        # write never creates a duplicate; it goes back to the write path, not to a response.
        stmt = stmt.execution_options(entity_scope=False)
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
        assigned_to: uuid.UUID | None = None,
        mine: bool = False,
        unread: bool = False,
        archived: bool = False,
    ) -> tuple[list[MessageThread], str | None]:
        stmt: Select[MessageThread] = select(MessageThread)
        # Archived conversations come back when a newer message arrives (ADR 0097).
        is_archived = and_(
            MessageThread.archived_at.is_not(None),
            or_(
                MessageThread.last_message_at.is_(None),
                MessageThread.last_message_at <= MessageThread.archived_at,
            ),
        )
        stmt = stmt.where(is_archived if archived else not_(is_archived))
        if mine:
            stmt = stmt.where(MessageThread.assigned_to == assigned_to)
        if unread:
            stmt = stmt.where(
                MessageThread.last_message_at.is_not(None),
                or_(
                    MessageThread.read_at.is_(None),
                    MessageThread.read_at < MessageThread.last_message_at,
                ),
            )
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

    # --- #17 nav counts
    async def count(self, *, unread: bool, archived: bool) -> int:
        """How many conversations `search(unread=, archived=)` lists. The two predicates repeat
        the ones in `search` (ADR 0097): keep them in step."""
        stmt = select(func.count(MessageThread.id))
        is_archived = and_(
            MessageThread.archived_at.is_not(None),
            or_(
                MessageThread.last_message_at.is_(None),
                MessageThread.last_message_at <= MessageThread.archived_at,
            ),
        )
        stmt = stmt.where(is_archived if archived else not_(is_archived))
        if unread:
            stmt = stmt.where(
                MessageThread.last_message_at.is_not(None),
                or_(
                    MessageThread.read_at.is_(None),
                    MessageThread.read_at < MessageThread.last_message_at,
                ),
            )
        return int((await self.db.execute(stmt)).scalar_one())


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
        # Joined to its thread so a message follows the thread's entity scope (ADR 0130, #618).
        stmt = (
            select(Message)
            .join(MessageThread, MessageThread.id == Message.thread_id)
            .where(Message.id == message_id)
        )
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
            .on_conflict_do_nothing(index_elements=["tenant_id", "provider", "provider_message_id"])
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
