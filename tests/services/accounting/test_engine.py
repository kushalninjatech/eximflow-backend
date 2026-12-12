"""Accounting sync engine, hermetic parts (ADR 0395): keys, rates, readable reasons, outcome
transitions, the one-ledger check and the hook's events. The flows against Postgres are in
`tests/integration/accounting`. All data is synthetic."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest

from app.clients.accounting.base import (
    AccountingAuthError,
    AccountingUnavailableError,
    AccountingValidationError,
    ExternalKind,
    ExternalRef,
)
from app.core import copy
from app.core.accounting_constants import (
    MAX_ATTEMPTS,
    AccountingProviderKey,
    AccountingSyncStatus,
    ConnectionStatus,
    MappingKind,
    SyncRecordType,
)
from app.core.constants import ActorType
from app.core.exceptions import ConflictError
from app.core.tenancy import TenantContext
from app.models.accounting import AccountingConnection, AccountingSyncItem
from app.models.payments import Invoice, PaymentReceived
from app.repositories import event_hooks
from app.repositories.accounting import AccountingRepositories
from app.repositories.activity import AuditRepository, EventRepository
from app.services.accounting import builders as b
from app.services.accounting import hooks
from app.services.accounting.engine import (
    AccountingConnections,
    AccountingSyncEngine,
    SendOutcome,
    maybe_in_books,
)
from app.services.tally import hooks as tally_hooks
from app.services.timer_handlers import TimerHandlerRegistry, default_registry

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)


# ---------------------------------------------------------------- stubs


@dataclass
class _Items:
    flushed: int = 0

    async def flush(self) -> None:
        self.flushed += 1


@dataclass
class _Connections:
    current: AccountingConnection | None = None

    async def active(self, *, lock: bool = False) -> AccountingConnection | None:
        return self.current

    async def flush(self) -> None:
        return None


@dataclass
class _Audit:
    rows: list[dict[str, Any]] = field(default_factory=list)

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.rows.append(kw)


@dataclass
class _Events:
    rows: list[dict[str, Any]] = field(default_factory=list)

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.rows.append(kw)


@dataclass
class _Sources:
    tally: bool = False

    async def tally_enabled(self) -> bool:
        return self.tally


@dataclass
class _Repos:
    connections: _Connections = field(default_factory=_Connections)
    items: _Items = field(default_factory=_Items)
    sources: _Sources = field(default_factory=_Sources)
    audit: _Audit = field(default_factory=_Audit)
    events: _Events = field(default_factory=_Events)


def _engine(repos: _Repos) -> AccountingSyncEngine:
    return AccountingSyncEngine(CTX, cast(AccountingRepositories, repos), rand=lambda: 0.0)


def _connection(provider: str = "xero", status: str = "connected") -> AccountingConnection:
    return AccountingConnection(
        id=uuid.uuid4(),
        tenant_id=CTX.tenant_id,
        provider=provider,
        status=status,
        connected_at=NOW,
        version=1,
    )


def _item(**kw: Any) -> AccountingSyncItem:
    record_id = uuid.uuid4()
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": CTX.tenant_id,
        "provider": "xero",
        "record_type": "invoice",
        "record_id": record_id,
        "action": "create",
        "record_version": 3,
        "idempotency_key": f"xero:invoice:{record_id}:create:3",
        "status": AccountingSyncStatus.SENDING.value,
        "attempts": 1,
        "next_attempt_at": NOW,
    }
    values.update(kw)
    return AccountingSyncItem(**values)


# ---------------------------------------------------------------- keys, rates, messages


def test_idempotency_key_has_the_contract_shape() -> None:
    record = uuid.UUID("01900000-0000-7000-8000-000000000098")
    assert b.idempotency_key("xero", "invoice", record, "create", 3) == (
        "xero:invoice:01900000-0000-7000-8000-000000000098:create:3"
    )


def test_missing_mapping_names_what_to_map() -> None:
    problem = b.missing_mapping(MappingKind.ACCOUNT, "xero", label="Export sales")
    assert problem.code.value == "mapping_missing"
    assert problem.message == "Map the 'Export sales' account to a Xero account."
    tax = b.missing_mapping(MappingKind.TAX, "quickbooks", label="Export under LUT")
    assert tax.message == (
        "Map the tax treatment 'Export under LUT' to a QuickBooks Online tax rate."
    )
    bank = b.missing_mapping(MappingKind.BANK_ACCOUNT, "zoho_books", currency="USD")
    assert "USD payments" in bank.message
    assert "Zoho Books" in bank.message


def _invoice(currency: str, rate: str | None = None, base: str | None = None) -> Invoice:
    return Invoice(
        currency=currency,
        booked_fx_rate=Decimal(rate) if rate else None,
        booked_base_currency=base,
    )


def test_invoices_go_at_the_rate_eximflow_booked() -> None:
    assert b.booked_rate(_invoice("INR"), "INR") is None
    assert b.booked_rate(_invoice("USD", "83.12", "INR"), "INR") == Decimal("83.12")
    with pytest.raises(LookupError):
        b.booked_rate(_invoice("USD"), "INR")
    with pytest.raises(LookupError):  # booked against another base: not ours to reuse
        b.booked_rate(_invoice("USD", "0.92", "EUR"), "INR")


def test_receipts_go_at_the_bank_rate_else_the_recorded_rate() -> None:
    converted = PaymentReceived(
        currency="USD", converted_currency="INR", fx_rate=Decimal("83.40"), amount=Decimal(1)
    )
    plain = PaymentReceived(currency="USD", amount=Decimal(1))
    assert b.payment_rate(converted, "INR", "INR", None) is None
    assert b.payment_rate(converted, "USD", "INR", Decimal("83.00")) == Decimal("83.40")
    assert b.payment_rate(plain, "USD", "INR", Decimal("83.00")) == Decimal("83.00")
    with pytest.raises(LookupError):
        b.payment_rate(plain, "USD", "INR", None)


def test_void_kinds_and_reasons() -> None:
    assert b.external_kind(SyncRecordType.DEBIT_NOTE.value) == ExternalKind.INVOICE
    assert b.external_kind(SyncRecordType.CREDIT_NOTE.value) == ExternalKind.CREDIT_NOTE
    assert b.external_kind(SyncRecordType.PAYMENT.value) == ExternalKind.PAYMENT
    ref = ExternalRef(ExternalKind.INVOICE, "x-1")
    assert b.void(ref, "wrong buyer", key="k").reason == "Cancelled in EximFlow: wrong buyer"
    assert b.void(ref, None, key="k").reason == "Cancelled in EximFlow"


def test_copy_never_says_agent() -> None:
    for table in (
        copy.ACCOUNTING,
        copy.ACCOUNTING_SYNC_ERRORS,
        copy.ACCOUNTING_EVENTS,
        copy.ACCOUNTING_ACCOUNT_LABELS,
        copy.ACCOUNTING_RECORD_LABELS,
        copy.ACCOUNTING_PROVIDER_LABELS,
    ):
        for text in table.values():
            assert "agent" not in text.lower()
    assert set(copy.ACCOUNTING_PROVIDER_LABELS) == {p.value for p in AccountingProviderKey}


# ---------------------------------------------------------------- outcomes


async def test_success_is_final_with_the_providers_id() -> None:
    repos = _Repos()
    item = _item(error_code="provider_unreachable")
    ref = ExternalRef(ExternalKind.INVOICE, "xero-invoice-1")
    await _engine(repos).apply_result(item, SendOutcome.done(ref), now=NOW)
    assert (item.status, item.external_id, item.done_at, item.error_code) == (
        "done",
        "xero-invoice-1",
        NOW,
        None,
    )


async def test_a_refusal_fails_with_the_providers_words() -> None:
    item = _item()
    error = AccountingValidationError("Account code '200' is not a valid code\n for this document")
    await _engine(_Repos()).apply_result(item, SendOutcome.failed(error), now=NOW)
    assert item.status == "failed"
    assert item.error_code == "provider_rejected"
    assert item.error_message == (
        "Xero refused this: Account code '200' is not a valid code for this document"
    )


async def test_unreachable_retries_with_backoff_then_fails() -> None:
    item = _item(attempts=1)
    outcome = SendOutcome.failed(AccountingUnavailableError("503"))
    await _engine(_Repos()).apply_result(item, outcome, now=NOW)
    assert item.status == "pending"
    assert item.next_attempt_at == NOW + timedelta(seconds=15)  # equal jitter, rand=0
    item.attempts = MAX_ATTEMPTS
    item.status = "sending"
    await _engine(_Repos()).apply_result(item, outcome, now=NOW)
    assert item.status == "failed"
    assert item.error_message == "Xero could not be reached after 8 attempts."


async def test_a_refused_sign_in_waits_and_flags_the_connection() -> None:
    conn = _connection()
    repos = _Repos(connections=_Connections(conn))
    item = _item()
    await _engine(repos).apply_result(
        item, SendOutcome.failed(AccountingAuthError("invalid_grant")), now=NOW
    )
    assert (item.status, item.error_code) == ("waiting", "needs_reconnect")
    assert item.error_message == (
        "Xero needs you to sign in again. Reconnect it under Integrations."
    )
    assert (conn.status, conn.version) == (ConnectionStatus.NEEDS_RECONNECT.value, 2)
    # Audited and announced, as connecting and disconnecting are.
    [audit] = repos.audit.rows
    assert audit["summary"] == "Xero needs signing in again"
    assert audit["changes"] == {"status": {"from": "connected", "to": "needs_reconnect"}}
    [event] = repos.events.rows
    assert event["type"] == "accounting.needs_reconnect"
    assert event["payload"]["label"] == copy.ACCOUNTING_EVENTS["accounting.needs_reconnect"]
    # A second refused item doesn't flag it again.
    await _engine(repos).apply_result(
        _item(), SendOutcome.failed(AccountingAuthError("invalid_grant")), now=NOW
    )
    assert (conn.version, len(repos.audit.rows), len(repos.events.rows)) == (2, 1, 1)


def test_what_may_be_in_the_books() -> None:
    """A cancelled record's create is cancelled only when the provider certainly holds nothing;
    an unanswered attempt (a timeout after the write) may have created the document."""
    never = _item(status="pending", attempts=0)
    waiting = _item(status="waiting", attempts=0, error_code="mapping_missing")
    refused = _item(status="failed", attempts=1, error_code="provider_rejected")
    sign_in = _item(status="waiting", attempts=1, error_code="needs_reconnect")
    for item in (never, waiting, refused, sign_in, _item(status="cancelled", attempts=0)):
        assert not maybe_in_books(item), item.status
    timed_out = _item(status="pending", attempts=1, error_code="provider_unreachable")
    gave_up = _item(status="failed", attempts=MAX_ATTEMPTS, error_code="provider_unreachable")
    # Refused after an unanswered attempt: perhaps as a duplicate of what that attempt made.
    refused_later = _item(status="failed", attempts=2, error_code="provider_rejected")
    for item in (_item(), _item(status="done"), timed_out, gave_up, refused_later):
        assert maybe_in_books(item), item.status


async def test_mark_sending_counts_the_attempt() -> None:
    item = _item(status="pending", attempts=0)
    await _engine(_Repos()).mark_sending(item)
    assert (item.status, item.attempts) == ("sending", 1)


# ---------------------------------------------------------------- one ledger


def _guard(repos: _Repos) -> AccountingConnections:
    return AccountingConnections(
        CTX,
        cast(AccountingRepositories, repos),
        cast(AuditRepository, None),
        cast(EventRepository, None),
    )


async def test_ac5_one_active_ledger() -> None:
    repos = _Repos(connections=_Connections(_connection("xero")))
    with pytest.raises(ConflictError) as raised:
        await _guard(repos).ensure_can_connect(AccountingProviderKey.QUICKBOOKS)
    assert raised.value.http_status == 409
    assert raised.value.details == {"code": "accounting_already_connected", "provider": "xero"}
    assert "Xero is already connected" in raised.value.message
    # The same provider may sign in again.
    await _guard(repos).ensure_can_connect(AccountingProviderKey.XERO)
    # A connection that needs signing in again still holds the books.
    flagged = _Repos(connections=_Connections(_connection("zoho_books", "needs_reconnect")))
    with pytest.raises(ConflictError):
        await _guard(flagged).ensure_can_connect(AccountingProviderKey.XERO)
    # Tally sync on: no second ledger either.
    tally = _Repos(sources=_Sources(tally=True))
    with pytest.raises(ConflictError) as raised:
        await _guard(tally).ensure_can_connect(AccountingProviderKey.XERO)
    assert raised.value.details == {"code": "accounting_already_connected", "provider": "tally"}
    assert "Tally sync is on" in raised.value.message
    await _guard(_Repos()).ensure_can_connect(AccountingProviderKey.XERO)


# ---------------------------------------------------------------- triggers


def test_hook_watches_the_events_tally_reconciles_on() -> None:
    assert hooks.EVENT_SOURCES == tally_hooks.EVENT_SOURCES
    hooks.install()
    hooks.install()  # idempotent
    assert hooks.HOOK_NAME in event_hooks.registered()
    types, _ = event_hooks._hooks[hooks.HOOK_NAME]
    assert types == frozenset(tally_hooks.EVENT_SOURCES)


def test_events_become_reconcile_timers_like_tallys() -> None:
    """Reconciles run as durable timers (retried, parked after the last attempt), not inline in
    the event's hook, so a transient failure never loses a record's items (ADR 0395 §7)."""
    registry = TimerHandlerRegistry()
    hooks.register_accounting_timers(registry)
    assert registry.kinds() == {"accounting.reconcile"}
    assert "accounting.reconcile" in default_registry().kinds()
    assert copy.TIMER_KIND_LABELS["accounting.reconcile"] == "an accounting sync update"
