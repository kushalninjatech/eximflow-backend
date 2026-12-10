"""The accounting page's API against Postgres (ADR 0395 "API and sending"): connect by OAuth and
its unauthenticated callback (signed, single-use, 10-minute state bound to workspace and member),
the provider's names, the mapping, the sync log and retry, disconnect, permissions and tenant
isolation. The provider and its sign-in are the in-memory fakes; all data is synthetic."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_accounting_oauth_port, get_accounting_providers
from app.clients.accounting.base import AccountingUnavailableError, AccountingValidationError
from app.clients.accounting.fake import FakeAccountingProvider
from app.clients.accounting.oauth import FakeAccountingOAuth
from app.clients.kms.fake import fake_key_encryption_keys
from app.core import clock
from app.core.accounting_constants import AccountingProviderKey
from app.core.config import get_settings
from app.core.constants import Role
from app.services.accounting.engine import SendOutcome
from app.services.accounting.oauth_state import issue_state
from tests.integration.accounting.test_reconcile import (
    USD_RATE,
    attempt,
    in_tx,
    items,
    map_all,
    prepare,
    send,
    usd_invoice,
)
from tests.integration.conftest import Workspace
from tests.integration.payments.support import API, FX, ok, post

ACCOUNTING = f"{API}/integrations/accounting"
XERO = f"{ACCOUNTING}/xero"
QBO = f"{ACCOUNTING}/quickbooks"


class Rig:
    def __init__(self) -> None:
        self.providers = {key: FakeAccountingProvider(name=key) for key in AccountingProviderKey}
        self.oauth = FakeAccountingOAuth()

    @property
    def xero(self) -> FakeAccountingProvider:
        return self.providers[AccountingProviderKey.XERO]


@pytest.fixture
def rig(app: FastAPI) -> Rig:
    rig = Rig()
    app.dependency_overrides[get_accounting_providers] = lambda: rig.providers.__getitem__
    app.dependency_overrides[get_accounting_oauth_port] = lambda: lambda: rig.oauth
    return rig


def web(path: str) -> str:
    return f"{get_settings().web_app_url.rstrip('/')}/integrations/accounting/{path}"


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


async def start(client: httpx.AsyncClient, ws: Workspace, base: str = XERO) -> dict[str, str]:
    """POST …/connect: the consent URL's query (state, redirect_uri)."""
    body = ok(await client.post(f"{base}/connect", headers=ws.headers()))
    return query(body["redirect_url"])


async def callback(client: httpx.AsyncClient, base: str = XERO, **params: str) -> str:
    """The browser coming back (no sign-in): where it is redirected."""
    r = await client.get(f"{base}/callback", params=params)
    assert r.status_code == 302, r.text
    return r.headers["location"]


async def connect_books(
    client: httpx.AsyncClient, ws: Workspace, base: str = XERO
) -> dict[str, str]:
    consent = await start(client, ws, base)
    assert await callback(client, base, code="good-code", state=consent["state"]) == web(
        f"{base.rsplit('/', 1)[1]}?connected=1"
    )
    return consent


async def status(client: httpx.AsyncClient, ws: Workspace, base: str = XERO) -> dict[str, Any]:
    return ok(await client.get(base, headers=ws.headers()))


def code_of(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


# ================================================================ AC1


async def test_ac1_connect_and_callback_state(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    assert (await status(client, ws))["status"] == "not_connected"

    consent = await start(client, ws)
    assert consent["redirect_uri"].endswith("/api/v1/integrations/accounting/xero/callback")
    state = consent["state"]
    assert str(ws.tenant_id) not in state

    # A valid code and state: connected, then back to the web app.
    location = await callback(client, code="good-code", state=state)
    assert location == web("xero?connected=1")
    current = await status(client, ws)
    assert current["status"] == "connected"
    assert current["external_org_name"] == "Synthetic Books Ltd"
    assert current["connected_at"] is not None
    assert current["counts"] == {"pending": 0, "waiting": 0, "failed": 0, "done_today": 0}
    assert rig.oauth.exchanged == [(AccountingProviderKey.XERO, consent["redirect_uri"])]

    # The tokens are stored encrypted (the raw column holds no token) and never returned.
    async def raw(s: AsyncSession) -> str:
        return str(
            (await s.execute(text("SELECT credentials_ref FROM accounting_connections"))).scalar()
        )

    stored = await in_tx(ws, raw)
    assert "synthetic-access" not in stored
    assert "refresh" not in stored
    assert "synthetic-access" not in str(current)
    assert "token" not in str(current)

    # The same state again (a replay): refused, nothing exchanged.
    assert await callback(client, code="good-code", state=state) == web(
        "xero?error=oauth_state_invalid"
    )
    assert len(rig.oauth.exchanged) == 1

    # Expired (minted 11 minutes ago), tampered, missing, or for another provider: refused.
    old, _ = issue_state(
        fake_key_encryption_keys(),
        tenant_id=ws.tenant_id,
        member_id=ws.owner_id,
        provider=AccountingProviderKey.XERO,
        now=clock.now() - timedelta(minutes=11),
    )
    fresh = (await start(client, ws))["state"]
    tampered = fresh[:-2] + ("AA" if not fresh.endswith("AA") else "BB")
    for bad in (old, tampered, "", "garbage"):
        assert await callback(client, code="good-code", state=bad) == web(
            "xero?error=oauth_state_invalid"
        )
    assert await callback(client, QBO, code="good-code", state=fresh) == web(
        "quickbooks?error=oauth_state_invalid"
    )
    assert len(rig.oauth.exchanged) == 1

    # The person declined at the provider, or the provider refused the code.
    declined = (await start(client, ws))["state"]
    assert await callback(client, error="access_denied", state=declined) == web(
        "xero?error=oauth_denied"
    )
    refused = (await start(client, ws))["state"]
    assert await callback(client, code=FakeAccountingOAuth.REFUSED_CODE, state=refused) == web(
        "xero?error=oauth_exchange_failed"
    )
    # Unknown provider on the callback: a page, not a trace.
    r = await client.get(f"{ACCOUNTING}/sage/callback", params={"code": "x", "state": fresh})
    assert r.status_code == 302
    assert r.headers["location"].endswith("/integrations/accounting?error=unknown_provider")

    # Reconnecting the same provider (a new sign-in) refreshes it; other books are refused.
    await connect_books(client, ws)
    r = await client.post(f"{QBO}/connect", headers=ws.headers())
    assert r.status_code == 409
    assert code_of(r) == "accounting_already_connected"
    r = await client.post(f"{ACCOUNTING}/sage/connect", headers=ws.headers())
    assert r.status_code == 422
    assert code_of(r) == "unknown_provider"


# ================================================================ AC2


async def test_ac2_options_and_mappings(client: httpx.AsyncClient, ws: Workspace, rig: Rig) -> None:
    # Nothing to list or map before the books are connected.
    r = await client.get(f"{XERO}/options", headers=ws.headers())
    assert r.status_code == 404
    assert code_of(r) == "provider_not_connected"
    empty = await client.get(f"{XERO}/mappings", headers=ws.headers())
    assert ok(empty)["version"] == 0
    assert empty.headers["ETag"] == 'W/"0"'

    await post(client, FX, USD_RATE, ws.headers())
    await connect_books(client, ws)
    options = ok(await client.get(f"{XERO}/options", headers=ws.headers()))
    assert [a["external_id"] for a in options["accounts"]] == [
        "acc-200",
        "acc-260",
        "acc-404",
        "acc-090",
    ]
    assert options["tax_rates"][0] == {
        "external_id": "tax-zero",
        "name": "Zero Rated Exports",
        "rate": "0",
    }
    assert options["items"][0]["external_id"] == "item-sales"

    # An invoice that can't be sent: its contact went, its mapping is missing, so it waits.
    await usd_invoice(client, ws)
    rows = await items(ws)
    contact = next(r for r in rows if r.record_type == "contact")
    invoice = next(r for r in rows if r.record_type == "invoice")
    await send(ws, contact.id, "contact", "xero-contact-1")
    doc, after = await prepare(ws, invoice.id)
    assert doc is None
    assert after[:2] == ("waiting", "mapping_missing")

    r = await client.get(f"{XERO}/mappings", headers=ws.headers())
    current, etag = ok(r), r.headers["ETag"]
    assert "account:export_sales" in current["missing"]
    assert "tax:default" in current["missing"]

    full = {
        "accounts": {
            k: {"external_id": "acc-200", "external_name": "Sales"}
            for k in ("export_sales", "domestic_sales", "credit_notes", "debit_notes")
        }
        | {"bank_charges": {"external_id": "acc-404", "external_name": "Bank Fees"}},
        "taxes": {"default": {"external_id": "tax-zero"}},
        "bank_accounts": {"default": {"external_id": "acc-090"}},
        "items": {"sales": {"external_id": "item-sales"}},
    }
    # If-Match is required, and must be current.
    r = await client.put(f"{XERO}/mappings", json=full, headers=ws.headers())
    assert r.status_code == 428
    stale = {**ws.headers(), "If-Match": 'W/"0"'}
    assert (await client.put(f"{XERO}/mappings", json=full, headers=stale)).status_code == 412
    # A bank account that isn't the workspace's is refused with its code.
    bad = {**full, "bank_accounts": {str(uuid.uuid4()): {"external_id": "acc-090"}}}
    r = await client.put(f"{XERO}/mappings", json=bad, headers={**ws.headers(), "If-Match": etag})
    assert r.status_code == 422
    assert code_of(r) == "mapping_key_invalid"

    r = await client.put(f"{XERO}/mappings", json=full, headers={**ws.headers(), "If-Match": etag})
    saved = ok(r)
    assert saved["missing"] == []
    assert saved["accounts"]["bank_charges"] == {
        "external_id": "acc-404",
        "external_name": "Bank Fees",
    }
    assert r.headers["ETag"] == f'W/"{saved["version"]}"'
    assert r.headers["ETag"] != etag
    # The waiting invoice is pending again.
    [again] = [r for r in await items(ws) if r.id == invoice.id]
    assert (again.status, again.error_code) == ("pending", None)

    # Replacing drops what was left out.
    fewer = {**full, "items": {}}
    r = await client.put(
        f"{XERO}/mappings", json=fewer, headers={**ws.headers(), "If-Match": r.headers["ETag"]}
    )
    assert ok(r)["items"] == {}


# ================================================================ AC5


async def test_ac5_log_and_retry(client: httpx.AsyncClient, ws: Workspace, rig: Rig) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect_books(client, ws)
    await map_all(ws)
    _, inv = await usd_invoice(client, ws)
    rows = await items(ws)
    contact = next(r for r in rows if r.record_type == "contact")
    invoice = next(r for r in rows if r.record_type == "invoice")
    await send(ws, contact.id, "contact", "xero-contact-1")
    await attempt(
        ws,
        invoice.id,
        SendOutcome.failed(AccountingValidationError("Account code 200 is archived in Xero")),
    )

    page = ok(await client.get(f"{XERO}/sync-log", headers=ws.headers()))
    assert [i["record_type"] for i in page["items"]] == ["invoice", "contact"]  # newest first
    failed = ok(
        await client.get(f"{XERO}/sync-log", params={"status": "failed"}, headers=ws.headers())
    )
    [item] = failed["items"]
    assert item["record_ref"] == inv["ref"]
    assert (item["action"], item["status"], item["attempts"]) == ("create", "failed", 1)
    assert item["error_message"] == "Xero refused this: Account code 200 is archived in Xero"
    assert failed["next_cursor"] is None
    first = ok(await client.get(f"{XERO}/sync-log", params={"limit": 1}, headers=ws.headers()))
    assert len(first["items"]) == 1
    assert first["next_cursor"]
    rest = ok(
        await client.get(
            f"{XERO}/sync-log",
            params={"limit": 1, "cursor": first["next_cursor"]},
            headers=ws.headers(),
        )
    )
    assert [i["record_type"] for i in rest["items"]] == ["contact"]

    status_now = await status(client, ws)
    assert status_now["counts"] == {"pending": 0, "waiting": 0, "failed": 1, "done_today": 1}
    assert status_now["last_success_at"] is not None

    # Retry re-queues the failed item; a done one can't be retried.
    retried = ok(await client.post(f"{XERO}/sync-log/{item['id']}/retry", headers=ws.headers()))
    assert (retried["status"], retried["error_message"]) == ("pending", None)
    r = await client.post(f"{XERO}/sync-log/{contact.id}/retry", headers=ws.headers())
    assert r.status_code == 409
    assert code_of(r) == "item_not_retryable"
    # Unknown item, or one at another provider: 404.
    r = await client.post(f"{XERO}/sync-log/{uuid.uuid4()}/retry", headers=ws.headers())
    assert r.status_code == 404
    r = await client.post(f"{QBO}/sync-log/{item['id']}/retry", headers=ws.headers())
    assert r.status_code == 404


# ================================================================ AC6


async def test_ac6_disconnect(client: httpx.AsyncClient, ws: Workspace, rig: Rig) -> None:
    r = await client.delete(XERO, headers=ws.headers())
    assert r.status_code == 404
    assert code_of(r) == "provider_not_connected"

    await post(client, FX, USD_RATE, ws.headers())
    await connect_books(client, ws)
    await usd_invoice(client, ws)
    before = len(await items(ws))
    assert before == 2

    assert (await client.delete(XERO, headers=ws.headers())).status_code == 204
    current = await status(client, ws)
    assert current["status"] == "disconnected"
    # The provider's tokens were revoked and forgotten.
    assert [p for p, _ in rig.oauth.revoked] == [AccountingProviderKey.XERO]

    async def raw(s: AsyncSession) -> object:
        return (
            await s.execute(text("SELECT credentials_ref FROM accounting_connections"))
        ).scalar()

    assert await in_tx(ws, raw) is None
    # History stays; a second disconnect changes nothing; options need connected books.
    log = ok(await client.get(f"{XERO}/sync-log", headers=ws.headers()))
    assert len(log["items"]) == before
    assert (await client.delete(XERO, headers=ws.headers())).status_code == 204
    r = await client.get(f"{XERO}/options", headers=ws.headers())
    assert r.status_code == 404

    # Another provider can be connected now (one ledger at a time).
    await connect_books(client, ws, QBO)
    assert (await status(client, ws, QBO))["status"] == "connected"

    # A provider that can't revoke (down) doesn't undo the disconnect: it is saved first, and
    # the revoke runs after it, best effort.
    rig.oauth.fail_next(AccountingUnavailableError("revoke endpoint down"))
    assert (await client.delete(QBO, headers=ws.headers())).status_code == 204
    assert (await status(client, ws, QBO))["status"] == "disconnected"
    assert [p for p, _ in rig.oauth.revoked] == [AccountingProviderKey.XERO]


# ================================================================ AC7


async def test_ac7_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, rig: Rig
) -> None:
    await post(client, FX, USD_RATE, ws.headers())
    await connect_books(client, ws)
    await usd_invoice(client, ws)
    [first, *_] = await items(ws)
    item_url = f"{XERO}/sync-log/{first.id}/retry"

    finance = await ws.add_member(Role.FINANCE)
    sales = await ws.add_member(Role.SALES)
    admin = await ws.add_member(Role.ADMIN)
    body = {"accounts": {}}
    etag = (await client.get(f"{XERO}/mappings", headers=ws.headers())).headers["ETag"]

    # finance:read reads status, mapping and the log; it can't connect, map or re-send.
    for url in (XERO, f"{XERO}/mappings", f"{XERO}/sync-log"):
        assert (await client.get(url, headers=finance)).status_code == 200
        assert (await client.get(url, headers=sales)).status_code == 403
    denied = [
        client.post(f"{XERO}/connect", headers=finance),
        client.get(f"{XERO}/options", headers=finance),
        client.put(f"{XERO}/mappings", json=body, headers={**finance, "If-Match": etag}),
        client.post(item_url, headers=finance),
        client.delete(XERO, headers=finance),
        client.post(f"{XERO}/connect", headers=sales),
    ]
    for call in denied:
        assert (await call).status_code == 403
    # integrations:manage (an admin) can.
    assert (await client.get(f"{XERO}/options", headers=admin)).status_code == 200
    assert (await client.post(item_url, headers=admin)).status_code == 200

    # Another workspace sees none of it: its status, log, and this item id.
    assert (await status(client, other_ws))["status"] == "not_connected"
    log = ok(await client.get(f"{XERO}/sync-log", headers=other_ws.headers()))
    assert log["items"] == []
    r = await client.post(item_url, headers=other_ws.headers())
    assert r.status_code == 404

    # The callback can't attach books to another workspace: the state names the workspace and
    # member it was made for, and a member of one workspace can't connect another.
    forged, _ = issue_state(
        fake_key_encryption_keys(),
        tenant_id=other_ws.tenant_id,
        member_id=ws.owner_id,
        provider=AccountingProviderKey.XERO,
        now=clock.now(),
    )
    assert await callback(client, code="good-code", state=forged) == web(
        "xero?error=oauth_state_invalid"
    )
    assert (await status(client, other_ws))["status"] == "not_connected"
    # A state made in other_ws connects other_ws only.
    await connect_books(client, other_ws)
    assert (await status(client, other_ws))["status"] == "connected"
    assert (await status(client, ws))["external_org_name"] == "Synthetic Books Ltd"
