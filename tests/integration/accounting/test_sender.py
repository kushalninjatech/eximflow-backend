"""Sending accounting sync items through the outbox (ADR 0395 "API and sending"): the worker step
queues one `accounting.push` outbox item per due pending item, the outbox dispatcher's action
sender calls the provider port, and each answer is recorded (done, refused, unreachable, sign-in
refused). The provider is the in-memory fake; all data is synthetic."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.accounting.base import (
    AccountingAuthError,
    AccountingUnavailableError,
    AccountingValidationError,
)
from app.clients.accounting.fake import FakeAccountingProvider
from app.clients.messaging.factory import build_action_senders
from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core import clock
from app.core.config import AppEnv, Settings
from app.models.accounting import AccountingSyncItem
from app.models.outbox import OutboxItem
from app.services.accounting.sender import ACCOUNTING_PUSH_KIND, AccountingPushSender, send_due
from app.services.outbox_dispatcher import DispatchSettings, OutboxDispatcher
from tests.integration.accounting.test_accounting_api import Rig, connect_books, rig  # noqa: F401
from tests.integration.accounting.test_reconcile import (
    USD_RATE,
    in_tx,
    items,
    map_all,
    tax_key,
    usd_invoice,
)
from tests.integration.conftest import Workspace
from tests.integration.payments.support import FX, post

LATER = timedelta(seconds=61)  # past the wait behind a dependency (the contact)


def dispatcher(
    ws: Workspace,
    provider: FakeAccountingProvider,
    *,
    max_attempts: int = 8,
    outbox_attempts: int | None = None,
) -> OutboxDispatcher:
    return OutboxDispatcher.on_sessions(
        ws.sessions,
        FakeMessagingSender(),
        MemoryRateLimiter(),
        settings=DispatchSettings(
            backoff_base_s=0,
            backoff_cap_s=0,
            max_attempts=outbox_attempts if outbox_attempts is not None else max_attempts,
        ),
        rand=lambda: 0.0,
        actions={
            ACCOUNTING_PUSH_KIND: AccountingPushSender(
                ws.sessions, lambda _key: provider, max_attempts=max_attempts
            )
        },
    )


async def run(
    ws: Workspace, provider: FakeAccountingProvider, *, at: timedelta = timedelta(0), **kw: Any
) -> int:
    """The worker step then the outbox dispatcher, `at` from now; returns how many were queued."""
    with clock.frozen_at(clock.now() + at):
        queued = await send_due(ws.sessions, ws.tenant_id, now=clock.now())
        await dispatcher(ws, provider, **kw).dispatch_tenant(ws.tenant_id)
    return queued


async def rows(ws: Workspace) -> dict[str, AccountingSyncItem]:
    """The sync items by record type (one each here)."""
    return {r.record_type: r for r in await items(ws)}


async def pushes(ws: Workspace) -> list[OutboxItem]:
    async def go(s: AsyncSession) -> list[OutboxItem]:
        stmt = (
            select(OutboxItem)
            .where(OutboxItem.kind == ACCOUNTING_PUSH_KIND)
            .order_by(OutboxItem.created_at, OutboxItem.id)
        )
        found = list((await s.execute(stmt)).scalars())
        s.expunge_all()
        return found

    return await in_tx(ws, go)


async def ready(client: httpx.AsyncClient, ws: Workspace) -> None:
    """Connected books, a full mapping and a USD invoice: a contact and an invoice pending."""
    await post(client, FX, USD_RATE, ws.headers())
    await connect_books(client, ws)
    _, inv = await usd_invoice(client, ws)
    await map_all(ws, tax_keys=tuple({"default", await tax_key(ws, inv["id"])}))
    await items(ws)  # the worker's reconcile timers queue the contact and the invoice


def calls(provider: FakeAccountingProvider, method: str) -> int:
    return len([c for c in provider.calls if c.method == method])


# ================================================================ AC3


async def test_ac3_sender_once(client: httpx.AsyncClient, ws: Workspace, rig: Rig) -> None:  # noqa: F811
    await ready(client, ws)
    xero = rig.xero

    # The contact goes first; the invoice waits behind it.
    assert await run(ws, xero) == 1
    found = await rows(ws)
    assert found["contact"].status == "done"
    assert found["contact"].external_id
    assert found["contact"].external_id.startswith("xero-contact")
    assert found["invoice"].status == "pending"
    # Running again before the invoice is due sends nothing.
    assert await run(ws, xero) == 0

    assert await run(ws, xero, at=LATER) == 1
    found = await rows(ws)
    invoice = found["invoice"]
    assert (invoice.status, invoice.attempts) == ("done", 1)
    assert invoice.external_id
    assert invoice.external_id.startswith("xero-invoice")
    assert calls(xero, "create_invoice") == 1
    [sent] = [c for c in xero.calls if c.method == "create_invoice"]
    assert getattr(sent.document, "idempotency_key", None) == invoice.idempotency_key

    # One outbox item per item, keyed by the item's key; another run sends nothing.
    assert await run(ws, xero, at=LATER * 2) == 0
    outbox = await pushes(ws)
    assert [o.idempotency_key for o in outbox] == [
        found["contact"].idempotency_key,
        invoice.idempotency_key,
    ]
    assert {o.status for o in outbox} == {"sent"}
    assert calls(xero, "create_invoice") == 1
    assert calls(xero, "upsert_contact") == 1


async def test_the_registered_sender_carries_accounting_pushes(ws: Workspace) -> None:
    """`build_action_senders` wires the sender once provider adapters can be built (the fake
    here); without them (live, no adapter yet) the kind isn't wired and no books can connect."""
    fake = Settings(  # type: ignore[call-arg]
        _env_file=None,
        app_env=AppEnv.TEST,
        messaging_provider="fake",
        mailer_provider="none",
        accounting_provider_mode="fake",
    )
    senders = build_action_senders(fake, sessions=ws.sessions)
    assert isinstance(senders[ACCOUNTING_PUSH_KIND], AccountingPushSender)
    live = fake.model_copy(update={"accounting_provider_mode": "live"})
    assert ACCOUNTING_PUSH_KIND not in build_action_senders(live, sessions=ws.sessions)


# ================================================================ AC4


async def test_ac4_error_outcomes(client: httpx.AsyncClient, ws: Workspace, rig: Rig) -> None:  # noqa: F811
    await ready(client, ws)
    xero = rig.xero

    # Unavailable: retried by the outbox (the item stays `sending`), then done.
    xero.fail_next(AccountingUnavailableError("timeout"))
    await run(ws, xero)
    contact = (await rows(ws))["contact"]
    assert (contact.status, contact.error_code) == ("sending", "provider_unreachable")
    [push] = await pushes(ws)
    assert (push.status, push.attempts) == ("pending", 1)
    await run(ws, xero)
    contact = (await rows(ws))["contact"]
    assert (contact.status, contact.attempts, contact.error_code) == ("done", 2, None)
    assert calls(xero, "upsert_contact") == 2

    # Refused: failed with the provider's words, no retry.
    xero.fail_next(AccountingValidationError("Account code 200 is archived in Xero"))
    await run(ws, xero, at=LATER)
    invoice = (await rows(ws))["invoice"]
    assert invoice.status == "failed"
    assert invoice.error_message == "Xero refused this: Account code 200 is archived in Xero"
    await run(ws, xero, at=LATER * 2)
    assert calls(xero, "create_invoice") == 1
    assert {p.status for p in await pushes(ws)} == {"sent"}

    # A person retries it; this time our sign-in is refused: the item waits, the connection
    # needs reconnecting, and the people who manage integrations are told.
    retried = await client.post(
        f"/api/v1/integrations/accounting/xero/sync-log/{invoice.id}/retry", headers=ws.headers()
    )
    assert retried.status_code == 200
    xero.fail_next(AccountingAuthError("refresh token revoked"))
    await run(ws, xero, at=LATER * 3)
    invoice = (await rows(ws))["invoice"]
    assert (invoice.status, invoice.error_code) == ("waiting", "needs_reconnect")
    status = (await client.get("/api/v1/integrations/accounting/xero", headers=ws.headers())).json()
    assert status["status"] == "needs_reconnect"

    async def notified(s: AsyncSession) -> list[tuple[str, str, str]]:
        found = await s.execute(
            text("SELECT kind, recipient_id::text, title FROM notifications ORDER BY created_at")
        )
        return [(str(k), str(r), str(t)) for k, r, t in found.all()]

    notes = [n for n in await in_tx(ws, notified) if n[0] == "integration_failed"]
    assert notes == [("integration_failed", str(ws.owner_id), "Xero stopped working")]
    # Nothing is sent while the books need signing in again.
    assert await run(ws, xero, at=LATER * 4) == 0

    # Signing in again sends what waited.
    await connect_books(client, ws)
    assert await run(ws, xero, at=LATER * 5) == 1
    invoice = (await rows(ws))["invoice"]
    assert invoice.status == "done"
    assert calls(xero, "create_invoice") == 3


async def test_unreachable_after_the_last_attempt_fails(
    client: httpx.AsyncClient,
    ws: Workspace,
    rig: Rig,  # noqa: F811
) -> None:
    await ready(client, ws)
    xero = rig.xero
    for _ in range(2):
        xero.fail_next(AccountingUnavailableError("timeout"))
    await run(ws, xero, max_attempts=2)
    await run(ws, xero, max_attempts=2)
    contact = (await rows(ws))["contact"]
    assert (contact.status, contact.error_code) == ("failed", "provider_unreachable")
    assert contact.error_message == "Xero could not be reached after 2 attempts."
    assert [p.status for p in await pushes(ws)] == ["sent"]
    # A person's retry is a new outbox item (the provider still gets the item's own key).
    r = await client.post(
        f"/api/v1/integrations/accounting/xero/sync-log/{contact.id}/retry", headers=ws.headers()
    )
    assert r.status_code == 200
    await run(ws, xero)
    first, again = [p.idempotency_key for p in await pushes(ws)]
    assert first == contact.idempotency_key
    assert again.startswith(f"{contact.idempotency_key}#")
    assert len(again) <= 200
    assert (await rows(ws))["contact"].status == "done"


async def test_an_item_the_outbox_gave_up_on_never_stays_sending(
    client: httpx.AsyncClient,
    ws: Workspace,
    rig: Rig,  # noqa: F811
) -> None:
    """The outbox fails its item (here: it allows one attempt where the sender expected more)
    while the sync item is still `sending`: a person can retry it, and the next run fails it
    visibly if nobody did."""
    await ready(client, ws)
    xero = rig.xero
    retry_url = "/api/v1/integrations/accounting/xero/sync-log/{}/retry"

    # While its outbox item is still live, a sending item can't be retried.
    xero.fail_next(AccountingUnavailableError("timeout"))
    await run(ws, xero)
    contact = (await rows(ws))["contact"]
    assert contact.status == "sending"
    r = await client.post(retry_url.format(contact.id), headers=ws.headers())
    assert r.status_code == 409

    # The outbox gives up (one attempt allowed): the item is stuck `sending`; a retry takes it.
    xero.fail_next(AccountingUnavailableError("timeout"))
    await run(ws, xero, outbox_attempts=1)
    assert (await rows(ws))["contact"].status == "sending"
    assert [p.status for p in await pushes(ws)] == ["failed"]
    r = await client.post(retry_url.format(contact.id), headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["status"] == "pending"
    await run(ws, xero)
    assert (await rows(ws))["contact"].status == "done"

    # Nobody retries: the next run fails the stuck item with a readable reason.
    xero.fail_next(AccountingUnavailableError("timeout"))
    await run(ws, xero, at=LATER, outbox_attempts=1)
    assert (await rows(ws))["invoice"].status == "sending"
    await run(ws, xero, at=LATER)
    invoice = (await rows(ws))["invoice"]
    assert (invoice.status, invoice.error_code) == ("failed", "provider_unreachable")
    assert invoice.error_message == "Xero could not be reached after 1 attempts."
