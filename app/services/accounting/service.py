"""The accounting page (SET-13, modelled on TLY-01) for Zoho Books, Xero and QuickBooks Online
(ADR 0395 "API and sending"): status, connect (OAuth), disconnect, the provider's names to map
to, the mapping, the sync log and retry. Returns schemas; every write is audited and emits an
event.

The OAuth callback (`AccountingOAuthCallback`) is unauthenticated: the sealed, single-use,
10-minute `state` (`oauth_state`) alone names the workspace and member, and the member must still
be allowed to manage integrations when the browser comes back. Tokens and states are never
logged and never returned.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time
from urllib.parse import urlencode

from app.clients.accounting.base import (
    AccountingAuthError,
    AccountingError,
    AccountingProvider,
    ConnectionRef,
)
from app.clients.accounting.oauth import AccountingOAuth
from app.clients.kms.base import KeyEncryptionKeys
from app.core import clock, copy, tenancy
from app.core.accounting_constants import (
    DEFAULT_KEY,
    ITEM_REQUIRED,
    AccountingProviderKey,
    AccountingSyncStatus,
    AccountKey,
    ConnectionStatus,
    ItemKey,
    MappingKind,
    SyncErrorCode,
)
from app.core.constants import ActorType, AuditAction
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    UnprocessableError,
    UpstreamUnavailableError,
)
from app.core.http import ensure_version
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.accounting import AccountingConnection, AccountingMapping, AccountingSyncItem
from app.models.outbox import IdempotencyRecord
from app.repositories.accounting import AccountingRepositories, AccountingSyncLogRepository
from app.repositories.records import MemberDirectory
from app.repositories.reliability import IdempotencyRepository
from app.schemas.accounting import (
    AccountingConnectionState,
    AccountingConnectRead,
    AccountingCounts,
    AccountingMappingsRead,
    AccountingMappingsUpdate,
    AccountingOptionsRead,
    AccountingStatusRead,
    AccountingSyncItemRead,
    AccountingSyncLogPage,
    ExternalAccountRead,
    ExternalItemRead,
    ExternalTaxRateRead,
    MappedRef,
)
from app.services.accounting import builders as b
from app.services.accounting.engine import AccountingConnections
from app.services.accounting.oauth_state import InvalidStateError, issue_state, open_state
from app.services.payments_support import tenant_today, tenant_zone

log = get_logger("accounting.api")

ProviderFor = Callable[[AccountingProviderKey], AccountingProvider]
OAuthFor = Callable[[], AccountingOAuth]

UNKNOWN_PROVIDER = "unknown_provider"
NOT_CONNECTED = "provider_not_connected"
NOT_RETRYABLE = "item_not_retryable"
STATE_INVALID = "oauth_state_invalid"
ITEM_SUBJECT = "accounting_sync_item"
CONNECTION_SUBJECT = "accounting_connection"
# A person's retry sends these again; done and cancelled are final, sending is in flight.
RETRYABLE = frozenset({AccountingSyncStatus.FAILED.value, AccountingSyncStatus.WAITING.value})
_MAPPING_SECTIONS: tuple[tuple[str, MappingKind], ...] = (
    ("accounts", MappingKind.ACCOUNT),
    ("taxes", MappingKind.TAX),
    ("items", MappingKind.ITEM),
    ("bank_accounts", MappingKind.BANK_ACCOUNT),
)


def parse_provider(value: str) -> AccountingProviderKey:
    try:
        return AccountingProviderKey(value)
    except ValueError:
        raise UnprocessableError(
            copy.ACCOUNTING_API["unknown_provider"], details={"code": UNKNOWN_PROVIDER}
        ) from None


def item_read(item: AccountingSyncItem, ref: str | None) -> AccountingSyncItemRead:
    return AccountingSyncItemRead(
        id=item.id,
        provider=AccountingProviderKey(item.provider),
        record_type=item.record_type,
        record_id=item.record_id,
        record_ref=ref,
        action=item.action,
        status=item.status,
        attempts=item.attempts,
        external_id=item.external_id,
        error_code=item.error_code,
        error_message=item.error_message,
        next_attempt_at=item.next_attempt_at
        if item.status == AccountingSyncStatus.PENDING.value
        else None,
        done_at=item.done_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _not_connected(provider: AccountingProviderKey) -> NotFoundError:
    return NotFoundError(
        copy.ACCOUNTING_API["provider_not_connected"].format(
            provider=b.provider_label(provider.value)
        ),
        details={"code": NOT_CONNECTED, "provider": provider.value},
    )


@dataclass(frozen=True)
class PendingRevoke:
    """Tokens of a disconnected connection, to revoke at the provider (never logged)."""

    provider: AccountingProviderKey
    credentials: str = field(repr=False)


class AccountingService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: AccountingRepositories,
        log_repo: AccountingSyncLogRepository,
        *,
        providers: ProviderFor,
        oauth: OAuthFor,
        keys: KeyEncryptionKeys,
        member_id: uuid.UUID,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._log = log_repo
        self._providers = providers
        self._oauth = oauth
        self._keys = keys
        self._member_id = member_id

    def _connections(self) -> AccountingConnections:
        return AccountingConnections(self._ctx, self._r, self._r.audit, self._r.events)

    async def _active(self, provider: AccountingProviderKey) -> AccountingConnection:
        """The provider's connection while it is the workspace's books, else 404."""
        conn = await self._r.connections.by_provider(provider.value)
        if conn is None or conn.status == ConnectionStatus.DISCONNECTED.value:
            raise _not_connected(provider)
        return conn

    # ------------------------------------------------------------ status

    async def status(self, provider: AccountingProviderKey) -> AccountingStatusRead:
        conn = await self._r.connections.by_provider(provider.value)
        tenant = await self._r.sources.tenant(self._ctx.tenant_id)
        today = datetime.combine(tenant_today(tenant), time(0), tzinfo=tenant_zone(tenant))
        counts = await self._log.counts(provider.value, done_since=today)
        return AccountingStatusRead(
            provider=provider,
            status=(
                AccountingConnectionState(conn.status)
                if conn is not None
                else AccountingConnectionState.NOT_CONNECTED
            ),
            external_org_name=conn.external_org_name if conn is not None else None,
            connected_at=conn.connected_at if conn is not None else None,
            counts=AccountingCounts(
                pending=counts.get(AccountingSyncStatus.PENDING.value, 0)
                + counts.get(AccountingSyncStatus.SENDING.value, 0),
                waiting=counts.get(AccountingSyncStatus.WAITING.value, 0),
                failed=counts.get(AccountingSyncStatus.FAILED.value, 0),
                done_today=counts.get("done_today", 0),
            ),
            last_success_at=await self._log.last_success_at(provider.value),
        )

    # ------------------------------------------------------------ connect / disconnect

    async def connect(
        self, provider: AccountingProviderKey, *, redirect_uri: str
    ) -> AccountingConnectRead:
        """The provider's consent URL with a sealed state for this member. Refused up front when
        other books (or Tally) are the workspace's ledger."""
        await self._connections().ensure_can_connect(provider)
        state, _ = issue_state(
            self._keys,
            tenant_id=self._ctx.tenant_id,
            member_id=self._member_id,
            provider=provider,
            now=clock.now(),
        )
        url = self._oauth().authorize_url(provider, state=state, redirect_uri=redirect_uri)
        return AccountingConnectRead(redirect_url=url)

    async def disconnect(self, provider: AccountingProviderKey) -> PendingRevoke | None:
        """Stop syncing and forget the tokens; the log stays. Returns what to revoke at the
        provider once this transaction has committed (`revoke`), never under the row lock."""
        conn = await self._r.connections.by_provider(provider.value, lock=True)
        if conn is None:
            raise _not_connected(provider)
        if conn.status == ConnectionStatus.DISCONNECTED.value:
            return None
        credentials = conn.credentials_ref
        await self._connections().disconnect(provider)
        return PendingRevoke(provider, credentials) if credentials else None

    async def revoke(self, pending: PendingRevoke) -> None:
        """Best effort, after the disconnect committed: a failure is logged by its type only
        (the tokens are already forgotten; the person can also revoke at the provider)."""
        try:
            await self._oauth().revoke(pending.provider, pending.credentials)
        except Exception as exc:  # noqa: BLE001 - never undoes the disconnect
            log.warning(
                "accounting_revoke_failed",
                provider=pending.provider.value,
                error=type(exc).__name__,
            )

    # ------------------------------------------------------------ options

    async def options(self, provider: AccountingProviderKey) -> AccountingOptionsRead:
        """The accounts, tax rates and items in the provider's books (read, nothing written)."""
        conn = await self._active(provider)
        label = b.provider_label(provider.value)
        if conn.status == ConnectionStatus.NEEDS_RECONNECT.value:
            raise ConflictError(
                copy.ACCOUNTING_API["provider_needs_reconnect"].format(provider=label),
                details={"code": "provider_needs_reconnect"},
            )
        ref = ConnectionRef(
            connection_id=conn.id,
            tenant_id=self._ctx.tenant_id,
            provider=provider,
            external_org_id=conn.external_org_id,
            credentials=conn.credentials_ref,
        )
        port = self._providers(provider)
        try:
            accounts = await port.list_accounts(ref)
            taxes = await port.list_tax_rates(ref)
            items = await port.list_items(ref)
        except AccountingAuthError:
            raise ConflictError(
                copy.ACCOUNTING_API["provider_needs_reconnect"].format(provider=label),
                details={"code": "provider_needs_reconnect"},
            ) from None
        except AccountingError:
            raise UpstreamUnavailableError(
                copy.ACCOUNTING_API["provider_unreachable"].format(provider=label),
                details={"code": "provider_unreachable"},
            ) from None
        return AccountingOptionsRead(
            accounts=[
                ExternalAccountRead(
                    external_id=a.external_id, name=a.name, code=a.code, type=a.type
                )
                for a in accounts
            ],
            tax_rates=[
                ExternalTaxRateRead(external_id=t.external_id, name=t.name, rate=t.rate)
                for t in taxes
            ],
            items=[
                ExternalItemRead(external_id=i.external_id, name=i.name, code=i.code) for i in items
            ],
        )

    # ------------------------------------------------------------ mappings

    async def mappings(self, provider: AccountingProviderKey) -> AccountingMappingsRead:
        conn = await self._r.connections.by_provider(provider.value)
        rows = await self._r.mappings.for_provider(provider.value)
        return self._mappings_read(provider, conn, rows)

    def _mappings_read(
        self,
        provider: AccountingProviderKey,
        conn: AccountingConnection | None,
        rows: list[AccountingMapping],
    ) -> AccountingMappingsRead:
        sections: dict[str, dict[str, MappedRef]] = {name: {} for name, _ in _MAPPING_SECTIONS}
        kind_to_section = {kind.value: name for name, kind in _MAPPING_SECTIONS}
        for row in rows:
            section = kind_to_section.get(row.kind)
            if section is not None:
                sections[section][row.local_key] = MappedRef(
                    external_id=row.external_id, external_name=row.external_name
                )
        needed = [("accounts", "account", k.value) for k in AccountKey]
        needed += [("taxes", "tax", DEFAULT_KEY), ("bank_accounts", "bank_account", DEFAULT_KEY)]
        if provider in ITEM_REQUIRED:
            needed.append(("items", "item", ItemKey.SALES.value))
        missing = [f"{kind}:{key}" for section, kind, key in needed if key not in sections[section]]
        updated = max((r.updated_at for r in rows), default=None)
        return AccountingMappingsRead(
            provider=provider,
            version=conn.version if conn is not None else 0,
            accounts=sections["accounts"],
            taxes=sections["taxes"],
            items=sections["items"],
            bank_accounts=sections["bank_accounts"],
            missing=missing,
            updated_at=updated,
        )

    async def _check_keys(self, data: AccountingMappingsUpdate) -> None:
        bank_ids: dict[uuid.UUID, str] = {}
        for key in data.bank_accounts:
            if key == DEFAULT_KEY:
                continue
            try:
                bank_ids[uuid.UUID(key)] = key
            except ValueError:
                raise self._bad_key(key) from None
        if bank_ids:
            known = await self._r.sources.existing_bank_accounts(list(bank_ids))
            for bank_id, key in bank_ids.items():
                if bank_id not in known:
                    raise self._bad_key(key)

    @staticmethod
    def _bad_key(key: str) -> UnprocessableError:
        return UnprocessableError(
            copy.ACCOUNTING_API["mapping_key_invalid"].format(key=key[:64]),
            details={"code": "mapping_key_invalid", "key": key[:64]},
        )

    async def set_mappings(
        self,
        provider: AccountingProviderKey,
        data: AccountingMappingsUpdate,
        *,
        expected_version: int,
    ) -> AccountingMappingsRead:
        """Replace the provider's mapping (ETag: the connection's version). Entries that waited
        for a mapping are queued again; one still missing waits again with its reason."""
        conn = await self._r.connections.by_provider(provider.value, lock=True)
        if conn is None or conn.status == ConnectionStatus.DISCONNECTED.value:
            raise _not_connected(provider)
        ensure_version(expected_version, conn.version)
        await self._check_keys(data)
        wanted: dict[tuple[str, str], MappedRef] = {}
        for section, kind in _MAPPING_SECTIONS:
            values: dict[str, MappedRef] = {str(k): v for k, v in getattr(data, section).items()}
            for key, ref in values.items():
                wanted[(kind.value, key)] = ref
        rows = await self._r.mappings.for_provider(provider.value)
        before = {f"{r.kind}:{r.local_key}": r.external_id for r in rows}
        existing = {(r.kind, r.local_key): r for r in rows}
        for pair, old in existing.items():
            if pair not in wanted:
                await self._r.mappings.delete(old)
        for (kind_value, key), ref in wanted.items():
            row = existing.get((kind_value, key))
            if row is None:
                self._r.mappings.db.add(
                    AccountingMapping(
                        tenant_id=self._ctx.tenant_id,
                        provider=provider.value,
                        kind=kind_value,
                        local_key=key,
                        external_id=ref.external_id,
                        external_name=ref.external_name,
                        created_by=self._ctx.actor_id,
                        updated_by=self._ctx.actor_id,
                    )
                )
            elif (row.external_id, row.external_name) != (ref.external_id, ref.external_name):
                row.external_id = ref.external_id
                row.external_name = ref.external_name
                row.updated_by = self._ctx.actor_id
        conn.version += 1
        conn.updated_by = self._ctx.actor_id
        await self._r.connections.flush()
        now = clock.now()
        requeued = await self._r.items.requeue_waiting(
            provider.value, [SyncErrorCode.MAPPING_MISSING.value], now
        )
        after = {f"{k}:{key}": ref.external_id for (k, key), ref in wanted.items()}
        changes = {
            name: {"from": before.get(name), "to": after.get(name)}
            for name in sorted(set(before) | set(after))
            if before.get(name) != after.get(name)
        }
        label = b.provider_label(provider.value)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=CONNECTION_SUBJECT,
            subject_id=conn.id,
            summary=copy.ACCOUNTING_API["mappings_updated"].format(provider=label),
            changes=changes,
        )
        await self._r.events.append(
            self._ctx,
            type="accounting.mappings_updated",
            subject_type=CONNECTION_SUBJECT,
            subject_id=conn.id,
            payload={
                "label": copy.ACCOUNTING_EVENTS["accounting.mappings_updated"],
                "provider": provider.value,
                "provider_label": label,
                "requeued": requeued,
            },
        )
        rows = await self._r.mappings.for_provider(provider.value)
        return self._mappings_read(provider, conn, rows)

    # ------------------------------------------------------------ sync log

    async def sync_log(
        self,
        provider: AccountingProviderKey,
        *,
        status: AccountingSyncStatus | None,
        cursor: str | None,
        limit: int | None,
    ) -> AccountingSyncLogPage:
        rows, next_cursor = await self._log.search(
            provider.value,
            status=status.value if status else None,
            cursor=cursor,
            limit=limit,
        )
        refs = await self._log.record_refs(rows)
        return AccountingSyncLogPage(
            items=[item_read(r, refs.get(r.record_id)) for r in rows], next_cursor=next_cursor
        )

    async def retry(
        self, provider: AccountingProviderKey, item_id: uuid.UUID
    ) -> AccountingSyncItemRead:
        """Send a failed (or waiting) entry again, after fixing what its message says; also one
        left `sending` that nothing will send any more (its outbox item gave up)."""
        item = await self._log.get_one(item_id, lock=True)
        if item is None or item.provider != provider.value:
            raise NotFoundError(
                copy.ACCOUNTING_API["item_not_found"], details={"code": "item_not_found"}
            )
        if item.status == AccountingSyncStatus.PENDING.value:
            refs = await self._log.record_refs([item])
            return item_read(item, refs.get(item.record_id))
        stuck = (
            item.status == AccountingSyncStatus.SENDING.value
            and not await self._log.has_live_push(item)
        )
        if item.status not in RETRYABLE and not stuck:
            raise ConflictError(
                copy.ACCOUNTING_API["item_not_retryable"].format(status=item.status),
                details={"code": NOT_RETRYABLE, "status": item.status},
            )
        previous = item.status
        item.status = AccountingSyncStatus.PENDING.value
        item.next_attempt_at = clock.now()
        item.error_code = None
        item.error_message = None
        item.updated_by = self._ctx.actor_id
        await self._log.flush()
        await self._log.refresh(item)  # server-set `updated_at`, read before the response
        refs = await self._log.record_refs([item])
        what = b.describe(item.record_type, refs.get(item.record_id))
        label = b.provider_label(provider.value)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=ITEM_SUBJECT,
            subject_id=item.id,
            summary=copy.ACCOUNTING_API["retried"].format(what=what, provider=label)[:500],
            changes={"status": {"from": previous, "to": item.status}},
        )
        await self._r.events.append(
            self._ctx,
            type="accounting.sync_retried",
            subject_type=ITEM_SUBJECT,
            subject_id=item.id,
            payload={
                "label": copy.ACCOUNTING_EVENTS["accounting.sync_retried"],
                "provider": provider.value,
                "record_type": item.record_type,
            },
        )
        return item_read(item, refs.get(item.record_id))


# ================================================================ the OAuth callback


def _nonce_key(nonce: str) -> str:
    return "accounting_oauth_state:" + hashlib.sha256(nonce.encode()).hexdigest()


class CallbackRefusedError(Exception):
    """The callback ends with `?error=<code>` on the accounting page."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AccountingOAuthCallback:
    """Completes a connect when the provider sends the browser back. Opens its own tenant
    transactions (the request has no signed-in member) and never holds one across the code
    exchange."""

    def __init__(
        self,
        sessions: SessionMaker,
        *,
        oauth: OAuthFor,
        keys: KeyEncryptionKeys,
        web_app_url: str,
    ) -> None:
        self._sessions = sessions
        self._oauth = oauth
        self._keys = keys
        self._web = web_app_url.rstrip("/")

    def _page(self, provider: str | None, **query: str) -> str:
        path = f"{self._web}/integrations/accounting"
        if provider is not None:
            path += f"/{provider}"
        return f"{path}?{urlencode(query)}"

    async def complete(
        self,
        provider_value: str,
        *,
        code: str | None,
        state: str | None,
        error: str | None,
        redirect_uri: str,
    ) -> str:
        """Where to send the browser: the accounting page, `?connected=1` or `?error=<code>`."""
        try:
            provider = AccountingProviderKey(provider_value)
        except ValueError:
            return self._page(None, error=UNKNOWN_PROVIDER)
        try:
            await self._complete(provider, code, state, error, redirect_uri)
        except CallbackRefusedError as refused:
            log.info("accounting_oauth_refused", provider=provider.value, reason=refused.code)
            return self._page(provider.value, error=refused.code)
        except Exception as exc:  # noqa: BLE001 - the browser gets a page, never a trace
            log.warning(
                "accounting_oauth_failed", provider=provider.value, error=type(exc).__name__
            )
            return self._page(provider.value, error="oauth_failed")
        return self._page(provider.value, connected="1")

    async def _complete(
        self,
        provider: AccountingProviderKey,
        code: str | None,
        state_token: str | None,
        error: str | None,
        redirect_uri: str,
    ) -> None:
        now = clock.now()
        try:
            state = open_state(self._keys, state_token or "", provider=provider, now=now)
        except InvalidStateError:
            raise CallbackRefusedError(STATE_INVALID) from None
        ctx = TenantContext(
            tenant_id=state.tenant_id, actor_type=ActorType.HUMAN, actor_id=state.member_id
        )
        with tenancy.use(ctx):
            # 1. The state is spent (single use), whatever happens next; the member must still
            #    manage this workspace's integrations, and no other books may be connected.
            async with tenant_session(ctx, self._sessions) as s:
                member = (await MemberDirectory(s).by_ids([state.member_id])).get(state.member_id)
                if member is None or Permission.INTEGRATIONS_MANAGE not in member.permissions:
                    raise CallbackRefusedError(STATE_INVALID)
                spent = IdempotencyRepository(s)
                key = _nonce_key(state.nonce)
                if await spent.find_live(key, now=now) is not None:
                    raise CallbackRefusedError(STATE_INVALID)
                await spent.add(
                    IdempotencyRecord(
                        tenant_id=state.tenant_id,
                        key=key,
                        method="GET",
                        path=f"/integrations/accounting/{provider.value}/callback",
                        request_hash=key.rsplit(":", 1)[1],
                        response_status=302,
                        response_body={},
                        expires_at=state.expires_at,
                    )
                )
            if error is not None:
                # The person declined at the provider: nothing to connect (the state is spent).
                raise CallbackRefusedError("oauth_denied")
            try:
                async with tenant_session(ctx, self._sessions) as s:
                    await self._connections(AccountingRepositories.on(s), ctx).ensure_can_connect(
                        provider
                    )
            except ConflictError:
                raise CallbackRefusedError("accounting_already_connected") from None
            # 2. The code is exchanged outside any transaction.
            if not code:
                raise CallbackRefusedError(STATE_INVALID)
            try:
                grant = await self._oauth().exchange_code(
                    provider, code=code, redirect_uri=redirect_uri
                )
            except AccountingError:
                raise CallbackRefusedError("oauth_exchange_failed") from None
            # 3. The connection, with the tokens encrypted at rest.
            try:
                async with tenant_session(ctx, self._sessions) as s:
                    await self._connections(AccountingRepositories.on(s), ctx).connect(
                        provider,
                        credentials_ref=grant.credentials,
                        external_org_id=grant.external_org_id,
                        external_org_name=grant.external_org_name,
                    )
            except ConflictError:
                raise CallbackRefusedError("accounting_already_connected") from None

    @staticmethod
    def _connections(repos: AccountingRepositories, ctx: TenantContext) -> AccountingConnections:
        return AccountingConnections(ctx, repos, repos.audit, repos.events)
