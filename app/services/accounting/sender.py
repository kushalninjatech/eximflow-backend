"""Sending accounting sync items to the workspace's books (ADR 0395 §8, "API and sending").

Two steps, so no transaction is held across a provider call and every push goes through the
outbox (hard rule 4):

1. `AccountingSendQueue.enqueue_due` (a worker task per workspace, from a beat scan): pending items
   that are due and can be built now (`engine.prepare`: a missing mapping or rate makes the item
   wait with its reason instead) become `sending`, each with one `accounting.push` outbox item
   keyed by the item's idempotency key. An item that is `sending` is never queued twice.
2. `AccountingPushSender` (the outbox action sender for `accounting.push`): builds the document from
   the current records and mapping, sends it through the provider port with the item's own
   idempotency key, and records the answer: done with the provider's id; refused → failed with
   the provider's words (no retry); our sign-in refused → the item waits, the connection is
   `needs_reconnect` (audited and announced: people who manage integrations are notified);
   unreachable → the outbox retries with its own backoff, and the item fails after the outbox's
   last attempt.

Pushing a workspace's own documents into its own books is not "leaving the company" (hard rule 2),
as for Tally: no approval per item.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime

from pydantic import BaseModel, JsonValue, ValidationError

from app.clients.accounting.base import (
    AccountingContact,
    AccountingCreditNote,
    AccountingDocument,
    AccountingError,
    AccountingInvoice,
    AccountingPayment,
    AccountingProvider,
    AccountingUnavailableError,
    AccountingVoid,
    ConnectionRef,
    ExternalRef,
)
from app.clients.channels.base import SendError, SendResult
from app.core import clock, copy, tenancy
from app.core.accounting_constants import (
    AccountingProviderKey,
    AccountingSyncStatus,
    ConnectionStatus,
    SyncErrorCode,
)
from app.core.constants import ActorType
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.accounting import AccountingSyncItem
from app.repositories.accounting import AccountingRepositories, AccountingSyncLogRepository
from app.repositories.maintenance import MaintenanceRepository
from app.repositories.reliability import OutboxRepository
from app.services.accounting import builders as b
from app.services.accounting.engine import AccountingSyncEngine, SendOutcome

log = get_logger("accounting.sender")

ACCOUNTING_PUSH_KIND = "accounting.push"
SEND_DUE_TASK = "eximflow.accounting.send_due"
ITEM_SUBJECT = "accounting_sync_item"
BATCH = 100
MAX_TENANTS = 100_000
OUTBOX_KEY_MAX = 200  # outbox.idempotency_key

ProviderFor = Callable[[AccountingProviderKey], AccountingProvider]


def system_context(tenant_id: uuid.UUID) -> TenantContext:
    return TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)


class _PushPayload(BaseModel):
    sync_item_id: uuid.UUID


class AccountingSendQueue:
    """Step 1: due pending items become `sending`, one outbox item each."""

    def __init__(self, ctx: TenantContext, repos: AccountingRepositories, outbox: OutboxRepository):
        self._ctx = ctx
        self._r = repos
        self._log = AccountingSyncLogRepository(repos.items.db)
        self._outbox = outbox

    async def enqueue_due(self, *, now: datetime, limit: int = BATCH) -> int:
        """How many outbox items were queued. Nothing while the books aren't connected (an item
        waits through `needs_reconnect` and goes once someone signs in again)."""
        conn = await self._r.connections.active()
        if conn is None or conn.status != ConnectionStatus.CONNECTED.value:
            return 0
        await self._recover_stuck(conn.provider)
        engine = AccountingSyncEngine(self._ctx, self._r)
        queued = 0
        for item in await self._log.due(conn.provider, now=now, limit=limit):
            document = await engine.prepare(item)
            if document is None:
                continue  # waits with its reason, or stays pending behind what it needs
            refs = await self._log.record_refs([item])
            what = b.describe(item.record_type, refs.get(item.record_id))
            item.status = AccountingSyncStatus.SENDING.value
            item.updated_by = self._ctx.actor_id
            key = await self._outbox_key(item)
            push = await self._outbox.enqueue(
                tenant_id=self._ctx.tenant_id,
                kind=ACCOUNTING_PUSH_KIND,
                payload={
                    "sync_item_id": str(item.id),
                    "provider": item.provider,
                    "summary": copy.ACCOUNTING_API["push_summary"].format(
                        what=what, provider=b.provider_label(item.provider)
                    )[:300],
                },
                idempotency_key=key,
                now=now,
                subject_type=ITEM_SUBJECT,
                subject_id=item.id,
            )
            if push.payload.get("sync_item_id") != str(item.id) or push.attempts != 0:
                # The key was already used: this item would stay `sending` with nothing to send
                # it. Fail the whole run (rolled back) instead.
                raise OutboxKeyTakenError(key)
            queued += 1
        await self._log.flush()
        return queued

    async def _outbox_key(self, item: AccountingSyncItem) -> str:
        """The item's own key for its first send; `<key>#<random>` for every later one (after a
        person's retry), within the column's length. The provider always gets the item's key."""
        base = item.idempotency_key
        if not await self._log.outbox_key_taken(base):
            return base
        suffix = f"#{secrets.token_hex(6)}"
        return base[: OUTBOX_KEY_MAX - len(suffix)] + suffix

    async def _recover_stuck(self, provider: str) -> None:
        """An item left `sending` with no outbox item still to send it (the outbox gave up on
        an unexpected error, or its item was removed) fails visibly, so a person can retry it.
        The provider may hold the document (`maybe_in_books`), so a cancellation voids it."""
        label = b.provider_label(provider)
        for item in await self._log.stuck_sending(provider, limit=BATCH):
            item.status = AccountingSyncStatus.FAILED.value
            item.error_code = SyncErrorCode.PROVIDER_UNREACHABLE.value
            item.error_message = copy.ACCOUNTING_SYNC_ERRORS["provider_unreachable"].format(
                provider=label, attempts=item.attempts
            )
            item.updated_by = self._ctx.actor_id
            log.warning("accounting_item_stuck", item_id=str(item.id))
        await self._log.flush()


class OutboxKeyTakenError(RuntimeError):
    """An outbox key for a new send was already used (never expected)."""


async def send_due(sessions: SessionMaker, tenant_id: uuid.UUID, *, now: datetime) -> int:
    """The per-workspace worker step."""
    ctx = system_context(tenant_id)
    with tenancy.use(ctx):
        async with tenant_session(ctx, sessions) as s:
            return await AccountingSendQueue(
                ctx, AccountingRepositories.on(s), OutboxRepository(s)
            ).enqueue_due(now=now)


async def workspaces(sessions: SessionMaker) -> list[uuid.UUID]:
    """Active workspaces (tenant ids only, from the global tenants table) the scan fans out to."""
    async with system_session(sessions) as s:
        return await MaintenanceRepository(s).active_tenant_ids(limit=MAX_TENANTS)


async def _call(
    port: AccountingProvider, conn: ConnectionRef, document: AccountingDocument
) -> ExternalRef | None:
    match document:
        case AccountingContact():
            return await port.upsert_contact(conn, document)
        case AccountingInvoice():
            return await port.create_invoice(conn, document)
        case AccountingCreditNote():
            return await port.create_credit_note(conn, document)
        case AccountingPayment():
            return await port.record_payment(conn, document)
        case AccountingVoid():
            await port.void_document(conn, document.ref, document.reason)
            return document.ref
    raise TypeError(type(document).__name__)  # pragma: no cover - the union is exhaustive


class AccountingPushSender:
    """Step 2: carries `accounting.push` outbox items (an action sender registered in
    `build_action_senders`). Idempotent: an item that is no longer `sending` is not sent again,
    and a re-send after a lost answer carries the item's idempotency key to the provider."""

    def __init__(
        self, sessions: SessionMaker, providers: ProviderFor, *, max_attempts: int
    ) -> None:
        self._sessions = sessions
        self._providers = providers
        self._max_attempts = max_attempts

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset({ACCOUNTING_PUSH_KIND})

    async def send(
        self,
        ctx: TenantContext,
        kind: str,
        payload: Mapping[str, JsonValue],
        *,
        idempotency_key: str,
    ) -> SendResult:
        try:
            item_id = _PushPayload.model_validate(dict(payload)).sync_item_id
        except ValidationError as exc:
            raise SendError("malformed accounting push", retryable=False) from exc
        ctx = system_context(ctx.tenant_id)
        with tenancy.use(ctx):
            ready = await self._prepare(ctx, item_id, idempotency_key)
            if ready is None:
                return SendResult(provider=None, provider_message_id=None)
            conn, document, outbox_attempt = ready
            try:
                ref = await _call(self._providers(conn.provider), conn, document)
                outcome = SendOutcome.done(ref)
            except AccountingError as exc:
                outcome = SendOutcome.failed(exc)
            except Exception as exc:  # noqa: BLE001 - an adapter bug is retried, never lost
                log.warning("accounting_push_error", error=type(exc).__name__)
                outcome = SendOutcome.failed(AccountingUnavailableError(type(exc).__name__))
            retry = await self._record(ctx, item_id, outcome, outbox_attempt)
        if retry:
            raise SendError("accounting provider unreachable", retryable=True)
        return SendResult(provider=None, provider_message_id=f"accounting:{item_id}")

    async def _prepare(
        self, ctx: TenantContext, item_id: uuid.UUID, outbox_key: str
    ) -> tuple[ConnectionRef, AccountingDocument, int] | None:
        async with tenant_session(ctx, self._sessions) as s:
            repos = AccountingRepositories.on(s)
            items = AccountingSyncLogRepository(s)
            item = await items.get_one(item_id, lock=True)
            if item is None or item.status != AccountingSyncStatus.SENDING.value:
                return None
            conn = await repos.connections.active(lock=True)
            if conn is None or conn.provider != item.provider:
                # Disconnected meanwhile: back in the queue, sent if these books come back.
                self._requeue(item)
                return None
            if conn.status != ConnectionStatus.CONNECTED.value:
                item.status = AccountingSyncStatus.WAITING.value
                item.error_code = SyncErrorCode.NEEDS_RECONNECT.value
                item.error_message = copy.ACCOUNTING_SYNC_ERRORS["needs_reconnect"].format(
                    provider=b.provider_label(item.provider)
                )
                return None
            engine = AccountingSyncEngine(ctx, repos)
            document = await engine.prepare(item)
            if document is None:
                return None
            await engine.mark_sending(item)
            attempt = await items.outbox_attempts(outbox_key)
            ref = ConnectionRef(
                connection_id=conn.id,
                tenant_id=ctx.tenant_id,
                provider=AccountingProviderKey(conn.provider),
                external_org_id=conn.external_org_id,
                credentials=conn.credentials_ref,
            )
            return ref, document, attempt

    @staticmethod
    def _requeue(item: AccountingSyncItem) -> None:
        item.status = AccountingSyncStatus.PENDING.value
        item.next_attempt_at = clock.now()

    async def _record(
        self, ctx: TenantContext, item_id: uuid.UUID, outcome: SendOutcome, outbox_attempt: int
    ) -> bool:
        """Record the answer; True when the outbox should try again."""
        async with tenant_session(ctx, self._sessions) as s:
            repos = AccountingRepositories.on(s)
            item = await repos.items.get_one(item_id, lock=True)
            if item is None or item.status != AccountingSyncStatus.SENDING.value:
                return False
            if isinstance(outcome.error, AccountingUnavailableError):
                provider = b.provider_label(item.provider)
                item.error_code = SyncErrorCode.PROVIDER_UNREACHABLE.value
                if outbox_attempt < self._max_attempts:
                    # Still `sending`: the outbox sends it again after its backoff.
                    item.error_message = None
                    await repos.items.flush()
                    return True
                item.status = AccountingSyncStatus.FAILED.value
                item.error_message = copy.ACCOUNTING_SYNC_ERRORS["provider_unreachable"].format(
                    provider=provider, attempts=item.attempts
                )
                await repos.items.flush()
                return False
            await AccountingSyncEngine(ctx, repos).apply_result(item, outcome, now=clock.now())
            return False
