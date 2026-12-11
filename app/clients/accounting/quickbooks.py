"""QuickBooks Online adapter for the accounting port (ADR 0395, ticket #337): direct OAuth 2.0
with `httpx`.

Sources read on 2026-12-11 (Intuit's developer site renders its pages with JavaScript, so the
pages themselves came back empty here; the facts below are from the search excerpts of those
pages and from Intuit's own sample code, and the open ones stay flagged in the code and listed
in `docs/reference/verify_register.yaml`, id ENG-QUICKBOOKS):

- API base URLs and token endpoint (Intuit's official `intuit/oauth-jsclient`, `OAuthClient.js`,
  https://github.com/intuit/oauth-jsclient, accessed 2026-12-11): production
  `https://quickbooks.api.intuit.com`, sandbox `https://sandbox-quickbooks.api.intuit.com`; token
  endpoint `POST https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer`, form body
  `grant_type=refresh_token&refresh_token=...`, `Authorization: Basic base64(client_id:secret)`.
  Resource paths are `/v3/company/<realmId>/<entity>`.
- Refresh token rotation (Authorization FAQ,
  https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/faq,
  accessed 2026-12-11): a refresh returns a new refresh token every so often and the previous value
  then expires, so every response is stored. The response also carries `x_refresh_token_expires_in`.
- Minor versions (https://developer.intuit.com/app/developer/qbo/docs/learn/explore-the-quickbooks-online-api/minor-versions,
  accessed 2026-12-11): minor versions 1-74 ended on 2025-08-01; a request without `minorversion`,
  or with a lower one, is answered as 75. We send `minorversion=75`.
- Idempotency (https://developer.intuit.com/app/developer/qbo/docs/learn/rest-api-features and
  https://static.developer.intuit.com/output_html/qbo/docs/learn/learn-basic-field-definitions.html,
  accessed 2026-12-11): the `requestid` query parameter makes a write idempotent (a repeat gets the
  first answer); at most 50 characters (36 in a batch), unique per company. Invoices and credit
  memos are also looked up by `DocNumber` before they are created.
- Limits (https://developer.intuit.com/app/developer/qbo/docs/learn/limits-and-throttles, accessed
  2026-12-11): 500 requests per minute per company, 10 a second per company and app, batch 40 a
  minute; answered with HTTP 429.
- Void (Intuit blog "Voiding Invoice Objects", https://blogs.a.intuit.com/2016/04/06/voiding-invoice-objects,
  accessed 2026-12-11): `POST /v3/company/<realm>/invoice?operation=void` with `Id` and the current
  `SyncToken`. Delete is `?operation=delete` with the same two fields.
- Sales tax, https://developer.intuit.com/app/developer/qbo/docs/workflows/calculate-sales-tax/automated-sales-tax-for-us-locales
  and ...-for-non-us-locales (accessed 2026-12-11): a US company's tax is calculated by QuickBooks
  (automated sales tax) and `GlobalTaxCalculation` is not supported there; other editions take a
  `TaxCodeRef` per line and `GlobalTaxCalculation` (`TaxInclusive` / `TaxExcluded`).

QuickBooks money is exchanged as JSON numbers (never floats here: `Decimal` is written exactly).
A QuickBooks invoice line needs an item (its income account is the item's), so `account_ref` is not
sent.

Tokens are never logged and never appear in an error message.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final, cast

import httpx

from app.clients.accounting.base import (
    AccountingAuthError,
    AccountingContact,
    AccountingCreditNote,
    AccountingInvoice,
    AccountingLine,
    AccountingPayment,
    AccountingUnavailableError,
    AccountingValidationError,
    ConnectionRef,
    ExternalAccount,
    ExternalItem,
    ExternalKind,
    ExternalRef,
    ExternalTaxRate,
)
from app.core.accounting_constants import AccountingProviderKey
from app.core.clock import now as clock_now

BASE_URLS: Final[dict[str, str]] = {
    "production": "https://quickbooks.api.intuit.com",
    "sandbox": "https://sandbox-quickbooks.api.intuit.com",
}
TOKEN_URL: Final = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"  # noqa: S105
MINOR_VERSION: Final = "75"
REFRESH_SKEW: Final = timedelta(seconds=120)
PAGE_SIZE: Final = 1000
DEFAULT_RETRY_AFTER_S: Final = 60
PAYMENT_REF_MAX: Final = 21  # TODO(verify): PaymentRefNum is limited to 21 characters
_CENT: Final = Decimal("0.01")
OURS: Final = "EximFlow"  # PrivateNote prefix of the payments we make
CredentialsCallback = Callable[[ConnectionRef, str], Awaitable[None]]


class QuickBooksUnavailableError(AccountingUnavailableError):
    """Unavailable, with how long to wait (seconds) before the next try."""

    def __init__(self, message: str, retry_after_s: int = DEFAULT_RETRY_AFTER_S) -> None:
        super().__init__(f"{message} (retry after {retry_after_s}s)")
        self.retry_after_s = retry_after_s


class QuickBooksNotFoundError(AccountingValidationError):
    """QuickBooks has no such record in this company."""


@dataclass(frozen=True)
class QuickBooksCredentials:
    """The token blob stored encrypted in `accounting_connections.credentials_ref`."""

    realm_id: str
    environment: str  # "sandbox" | "production"
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime

    @classmethod
    def from_blob(
        cls, blob: str | None, *, realm_id: str | None = None, environment: str = "production"
    ) -> QuickBooksCredentials:
        if not blob:
            raise AccountingAuthError("QuickBooks is not connected; reconnect it.")
        try:
            raw = cast("dict[str, Any]", json.loads(blob))
            expires = raw.get("expires_at")
            when = (
                datetime.fromisoformat(str(expires)) if expires else datetime.fromtimestamp(0, UTC)
            )
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            env = str(raw.get("environment") or environment).lower()
            realm = str(raw.get("realm_id") or realm_id or "")
            if env not in BASE_URLS or not realm:
                raise ValueError("environment or realm")
            return cls(
                realm_id=realm,
                environment=env,
                access_token=str(raw.get("access_token") or ""),
                refresh_token=str(raw["refresh_token"]),
                expires_at=when,
            )
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise AccountingAuthError("QuickBooks credentials are unreadable; reconnect.") from exc

    def to_blob(self) -> str:
        return json.dumps(
            {
                "realm_id": self.realm_id,
                "environment": self.environment,
                "access_token": self.access_token,
                "refresh_token": self.refresh_token,
                "expires_at": self.expires_at.isoformat(),
            }
        )


@dataclass(frozen=True)
class _Books:
    country: str
    home_currency: str
    multi_currency: bool


def _dumps(value: Any) -> str:
    """JSON with money as exact decimal numbers (never floats)."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise AccountingValidationError("An amount is not a finite number.")
        return format(value, "f")
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(str(k))}:{_dumps(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list | tuple):
        return "[" + ",".join(_dumps(v) for v in value) + "]"
    return json.dumps(value)


def _cents(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _as_dict(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _quote(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _request_id(kind: str, key: str, local_id: uuid.UUID | None = None) -> str:
    """Intuit's `requestid` (at most 50 characters, unique per company): stable for one document so
    a retried send repeats it and gets the first answer."""
    raw = key or f"{kind}-{local_id}"
    return f"exf-{kind[:8]}-{hashlib.sha256(raw.encode()).hexdigest()[:32]}"


class QuickBooksProvider:
    """`AccountingProvider` for QuickBooks Online.

    Credentials come from `conn.credentials` (the JSON blob of `QuickBooksCredentials`); the company
    id is `conn.external_org_id` or the blob's `realm_id`. Every refreshed token (they rotate) is
    handed to `on_credentials_refreshed(conn, new_blob)` so the caller persists it (ADR 0395).
    """

    name = AccountingProviderKey.QUICKBOOKS

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        client_id: str | None,
        client_secret: str | None,
        default_environment: str = "production",
        clock: Callable[[], datetime] = clock_now,
        on_credentials_refreshed: CredentialsCallback | None = None,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._default_env = default_environment
        self._clock = clock
        self.on_credentials_refreshed = on_credentials_refreshed
        self._cache: dict[uuid.UUID, QuickBooksCredentials] = {}
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._books: dict[uuid.UUID, _Books] = {}
        # Request ids whose document we deleted again (a wrong total): Intuit would replay the
        # deleted document for the same id, so the next try of the same request gets a new one.
        self._burned: dict[str, int] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ credentials and tokens

    def _credentials(self, conn: ConnectionRef) -> QuickBooksCredentials:
        stored = QuickBooksCredentials.from_blob(
            conn.credentials, realm_id=conn.external_org_id, environment=self._default_env
        )
        cached = self._cache.get(conn.connection_id)
        if cached is not None and cached.expires_at > stored.expires_at:
            return cached
        return stored

    async def _fresh(self, conn: ConnectionRef) -> QuickBooksCredentials:
        creds = self._credentials(conn)
        if creds.access_token and self._clock() < creds.expires_at - REFRESH_SKEW:
            return creds
        return await self._refresh(conn, creds)

    async def _refresh(
        self, conn: ConnectionRef, stale: QuickBooksCredentials
    ) -> QuickBooksCredentials:
        lock = self._locks.setdefault(conn.connection_id, asyncio.Lock())
        async with lock:
            current = self._credentials(conn)
            if current.access_token != stale.access_token and current.expires_at > self._clock():
                return current  # someone else refreshed while we waited
            if not self._client_id or not self._client_secret:
                raise AccountingAuthError("QuickBooks is not configured on this server.")
            basic = base64.b64encode(f"{self._client_id}:{self._client_secret}".encode()).decode()
            try:
                resp = await self._http.post(
                    TOKEN_URL,
                    data={"grant_type": "refresh_token", "refresh_token": current.refresh_token},
                    headers={"Authorization": f"Basic {basic}", "Accept": "application/json"},
                )
            except httpx.HTTPError as exc:
                raise QuickBooksUnavailableError(
                    f"QuickBooks sign-in server unreachable ({type(exc).__name__})"
                ) from exc
            if resp.status_code == 429 or resp.status_code >= 500:
                raise QuickBooksUnavailableError(
                    f"QuickBooks sign-in server answered {resp.status_code}", _retry_after(resp)
                )
            body = _json(resp)
            token = body.get("access_token")
            if not isinstance(token, str) or not token:
                error = str(body.get("error") or resp.status_code)
                raise AccountingAuthError(
                    f"QuickBooks refused the saved sign-in ({error}); reconnect it."
                )
            expires_in = body.get("expires_in")
            seconds = int(expires_in) if isinstance(expires_in, int | float) else 3600
            new = QuickBooksCredentials(
                realm_id=current.realm_id,
                environment=current.environment,
                access_token=token,
                # The refresh token rotates: the previous one expires once a new one is issued.
                refresh_token=str(body.get("refresh_token") or current.refresh_token),
                expires_at=self._clock() + timedelta(seconds=seconds),
            )
            self._cache[conn.connection_id] = new
            if self.on_credentials_refreshed is not None:
                await self.on_credentials_refreshed(conn, new.to_blob())
            return new

    # ------------------------------------------------------------------------------ transport

    async def _call(
        self,
        conn: ConnectionRef,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        creds = await self._fresh(conn)
        realm = conn.external_org_id or creds.realm_id
        query = {**(params or {}), "minorversion": MINOR_VERSION}
        content = _dumps(body).encode() if body is not None else None
        resp: httpx.Response | None = None
        for attempt in (0, 1):
            headers = {
                "Authorization": f"Bearer {creds.access_token}",
                "Accept": "application/json",
            }
            if content is not None:
                headers["Content-Type"] = "application/json"
            try:
                resp = await self._http.request(
                    method,
                    f"{BASE_URLS[creds.environment]}/v3/company/{realm}{path}",
                    params=query,
                    content=content,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise QuickBooksUnavailableError(
                    f"QuickBooks unreachable ({type(exc).__name__})"
                ) from exc
            if resp.status_code == 401 and attempt == 0:
                creds = await self._refresh(conn, creds)
                continue
            break
        assert resp is not None
        return _check(resp)

    async def _select(
        self, conn: ConnectionRef, entity: str, where: str = ""
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        start = 1
        while True:
            sql = (
                f"select * from {entity}{' where ' + where if where else ''} "  # noqa: S608
                f"startposition {start} maxresults {PAGE_SIZE}"
            )
            data = await self._call(conn, "GET", "/query", params={"query": sql})
            page = _as_list(_as_dict(data.get("QueryResponse")).get(entity))
            rows.extend(page)
            if len(page) < PAGE_SIZE:
                return rows
            start += PAGE_SIZE

    # --------------------------------------------------------------------------------- helpers

    def _doc_request_id(
        self, kind: str, key: str, local_id: uuid.UUID, body: dict[str, Any]
    ) -> tuple[str, str]:
        """(request id, burn key). Stable for one document and body, so a retried send repeats it;
        it changes when the body does (a fixed mapping) or after we deleted the document it made."""
        base = f"{kind}|{key or local_id}|{_dumps(body)}"
        return _request_id(kind, f"{base}|{self._burned.get(base, 0)}"), base

    async def _company(self, conn: ConnectionRef, *, reread: bool = False) -> _Books:
        known = self._books.get(conn.connection_id)
        if known is not None and not reread:
            return known
        creds = await self._fresh(conn)
        realm = conn.external_org_id or creds.realm_id
        info = _as_dict(
            _as_dict(await self._call(conn, "GET", f"/companyinfo/{realm}")).get("CompanyInfo")
        )
        prefs = _as_dict(_as_dict(await self._call(conn, "GET", "/preferences")).get("Preferences"))
        currency = _as_dict(prefs.get("CurrencyPrefs"))
        books = _Books(
            country=str(info.get("Country") or "").upper(),
            home_currency=str(_as_dict(currency.get("HomeCurrency")).get("value") or "").upper(),
            multi_currency=currency.get("MultiCurrencyEnabled") is True,
        )
        self._books[conn.connection_id] = books
        return books

    async def _currency_fields(
        self,
        conn: ConnectionRef,
        currency: str,
        base_currency: str,
        rate: Decimal | None,
    ) -> dict[str, Any]:
        books = await self._company(conn)
        code = currency.upper()
        if code == books.home_currency:
            return {}
        if not books.multi_currency:
            # A company may have switched it on since we looked.
            books = await self._company(conn, reread=True)
        if not books.multi_currency:
            raise AccountingValidationError(
                f"QuickBooks can't take an invoice in {code}: turn on Multicurrency in "
                f"QuickBooks (Settings, Account and settings, Advanced) or use {books.home_currency}."
            )
        if base_currency.upper() != books.home_currency:
            raise AccountingValidationError(
                f"The QuickBooks home currency is {books.home_currency} but EximFlow books in "
                f"{base_currency.upper()}; they must match."
            )
        if rate is None:
            raise AccountingValidationError(f"An exchange rate is needed for {code}.")
        return {"CurrencyRef": {"value": code}, "ExchangeRate": rate}

    async def _lines(
        self, conn: ConnectionRef, lines: tuple[AccountingLine, ...], *, tax_inclusive: bool
    ) -> dict[str, Any]:
        books = await self._company(conn)
        us = books.country == "US"
        out: list[dict[str, Any]] = []
        for x in lines:
            if not x.item_ref:
                raise AccountingValidationError(
                    f"Map an item for “{x.description[:60]}”: QuickBooks lines need an item."
                )
            if us and x.tax_ref != "NON":
                # TODO(verify): US automated sales tax computes the tax itself (`TAX`, with
                # `TxnTaxDetail`) and refuses `GlobalTaxCalculation`, so a tax amount of ours
                # can't be sent; only non-taxable lines go through.
                raise AccountingValidationError(
                    "This QuickBooks company calculates US sales tax itself, so EximFlow's tax "
                    "can't be sent; map this line to the QuickBooks code NON (non-taxable)."
                )
            out.append(
                {
                    "DetailType": "SalesItemLineDetail",
                    "Description": x.description,
                    "Amount": _cents(x.quantity * x.unit_price),
                    "SalesItemLineDetail": {
                        "ItemRef": {"value": x.item_ref},
                        "Qty": x.quantity,
                        "UnitPrice": x.unit_price,
                        "TaxCodeRef": {"value": x.tax_ref},
                    },
                }
            )
        body: dict[str, Any] = {"Line": out}
        if not us:
            body["GlobalTaxCalculation"] = "TaxInclusive" if tax_inclusive else "TaxExcluded"
        return body

    # --------------------------------------------------------------------------------- contacts

    async def upsert_contact(self, conn: ConnectionRef, contact: AccountingContact) -> ExternalRef:
        marker = f"EximFlow ref: {contact.local_id}"
        notes = [marker] + [f"{kind}: {value}" for kind, value in contact.tax_ids]
        body: dict[str, Any] = {
            "DisplayName": contact.display_name or contact.name,
            "CompanyName": contact.name,
            "Notes": "\n".join(notes)[:4000],
        }
        if contact.email:
            body["PrimaryEmailAddr"] = {"Address": contact.email}
        if contact.currency:
            fields = await self._currency_fields(
                conn, contact.currency, (await self._company(conn)).home_currency, Decimal(1)
            )
            if fields:
                body["CurrencyRef"] = fields["CurrencyRef"]
        if contact.address is not None:
            a = contact.address
            body["BillAddr"] = {
                "Line1": a.lines[0] if a.lines else "",
                "Line2": ", ".join(a.lines[1:]),
                "City": a.city or "",
                "CountrySubDivisionCode": a.region or "",
                "PostalCode": a.postal_code or "",
                "Country": a.country or contact.country,
            }
        wanted = str(body["DisplayName"])
        found_id: str | None = contact.existing.external_id if contact.existing else None
        inactive = False
        if found_id is None:
            for row in await self._select(
                conn, "Customer", f"DisplayName = {_quote(wanted)} and Active in (true, false)"
            ):
                if str(row.get("DisplayName", "")).strip().lower() != wanted.strip().lower():
                    continue
                if marker not in str(row.get("Notes") or ""):
                    # A customer someone made by hand could be a different company.
                    raise AccountingValidationError(
                        f"A QuickBooks customer named {wanted} already exists; link it to the "
                        "EximFlow customer instead."
                    )
                found_id = str(row["Id"])
                inactive = row.get("Active") is False
                break
        if found_id is None:
            data = await self._call(
                conn,
                "POST",
                "/customer",
                params={
                    "requestid": _request_id("customer", contact.idempotency_key, contact.local_id)
                },
                body=body,
            )
            return ExternalRef(ExternalKind.CONTACT, str(_as_dict(data.get("Customer"))["Id"]))
        current = _as_dict(
            _as_dict(await self._call(conn, "GET", f"/customer/{found_id}")).get("Customer")
        )
        update = {
            **body,
            "Id": found_id,
            "SyncToken": str(current.get("SyncToken", "0")),
            "sparse": True,
            **({"Active": True} if inactive else {}),
        }
        await self._call(conn, "POST", "/customer", body=update)
        return ExternalRef(ExternalKind.CONTACT, found_id)

    # -------------------------------------------------------------------------------- invoices

    async def _by_number(
        self, conn: ConnectionRef, entity: str, number: str
    ) -> dict[str, Any] | None:
        rows = await self._select(conn, entity, f"DocNumber = {_quote(number)}")
        for row in rows:
            if str(row.get("DocNumber", "")) == number:
                return row
        return None

    @staticmethod
    def _check_total(kind: str, row: dict[str, Any], total: Decimal) -> None:
        got = row.get("TotalAmt")
        if got is not None and _cents(Decimal(str(got))) != _cents(total):
            raise AccountingValidationError(
                f"QuickBooks shows {kind} {row.get('DocNumber')} with total {got}, not {total}: "
                "check it in QuickBooks."
            )

    async def _remove_unfinished(
        self,
        conn: ConnectionRef,
        path: str,
        row: dict[str, Any],
        what: str,
        exc: Exception,
        burn: str,
    ) -> None:
        """A document we just made is wrong: remove it so a retry starts clean, then refuse. When it
        can't be removed say it may be in the books (never report it as certainly absent)."""
        try:
            await self._call(
                conn,
                "POST",
                path,
                params={"operation": "delete"},
                body={"Id": str(row["Id"]), "SyncToken": str(row.get("SyncToken", "0"))},
            )
        except QuickBooksNotFoundError:
            pass  # already gone
        except (AccountingValidationError, AccountingAuthError, AccountingUnavailableError) as c:
            raise QuickBooksUnavailableError(
                f"{what} may be in QuickBooks and could not be removed ({exc}); check it"
            ) from c
        self._burned[burn] = self._burned.get(burn, 0) + 1
        raise exc

    async def create_invoice(self, conn: ConnectionRef, invoice: AccountingInvoice) -> ExternalRef:
        row = await self._by_number(conn, "Invoice", invoice.number)
        created = row is None
        burn = ""
        if row is None:
            body = await self._lines(conn, invoice.lines, tax_inclusive=invoice.tax_inclusive)
            body.update(
                {
                    "DocNumber": invoice.number,
                    "TxnDate": invoice.issue_date.isoformat(),
                    "DueDate": invoice.due_date.isoformat(),
                    "CustomerRef": {"value": invoice.contact.external_id},
                    **await self._currency_fields(
                        conn, invoice.currency, invoice.base_currency, invoice.exchange_rate
                    ),
                }
            )
            if invoice.reference:
                body["PrivateNote"] = f"Reference: {invoice.reference}"
            rid, burn = self._doc_request_id(
                "invoice", invoice.idempotency_key, invoice.local_id, body
            )
            data = await self._call(conn, "POST", "/invoice", params={"requestid": rid}, body=body)
            row = _as_dict(data.get("Invoice"))
        try:
            self._check_total("invoice", row, invoice.total)
        except AccountingValidationError as exc:
            if created:
                await self._remove_unfinished(
                    conn, "/invoice", row, f"invoice {invoice.number}", exc, burn
                )
            raise
        return ExternalRef(
            ExternalKind.INVOICE, str(row["Id"]), str(row.get("DocNumber") or invoice.number)
        )

    async def create_credit_note(
        self, conn: ConnectionRef, note: AccountingCreditNote
    ) -> ExternalRef:
        row = await self._by_number(conn, "CreditMemo", note.number)
        created = row is None
        burn = ""
        if row is None:
            body = await self._lines(conn, note.lines, tax_inclusive=note.tax_inclusive)
            body.update(
                {
                    "DocNumber": note.number,
                    "TxnDate": note.note_date.isoformat(),
                    "CustomerRef": {"value": note.contact.external_id},
                    "PrivateNote": note.reason,
                    **await self._currency_fields(
                        conn, note.currency, note.base_currency, note.exchange_rate
                    ),
                }
            )
            rid, burn = self._doc_request_id(
                "creditmemo", note.idempotency_key, note.local_id, body
            )
            data = await self._call(
                conn, "POST", "/creditmemo", params={"requestid": rid}, body=body
            )
            row = _as_dict(data.get("CreditMemo"))
        memo_id = str(row["Id"])
        try:
            self._check_total("credit note", row, note.total)
        except AccountingValidationError as exc:
            if created:
                await self._remove_unfinished(
                    conn, "/creditmemo", row, f"credit note {note.number}", exc, burn
                )
            raise
        # TODO(verify): a credit memo is applied to an invoice by a zero-total Payment with two
        # lines, one linking the invoice and one the credit memo; only done when the memo still
        # has a balance.
        balance = Decimal(str(row.get("Balance", note.total)))
        if balance > 0:
            applied = min(balance, note.total)
            await self._call(
                conn,
                "POST",
                "/payment",
                params={"requestid": _request_id("cmapply", note.idempotency_key or memo_id)},
                body={
                    "CustomerRef": {"value": note.contact.external_id},
                    "TotalAmt": Decimal(0),
                    "TxnDate": note.note_date.isoformat(),
                    "PrivateNote": f"{OURS} credit application {memo_id}",
                    "Line": [
                        {
                            "Amount": applied,
                            "LinkedTxn": [
                                {"TxnId": note.applies_to.external_id, "TxnType": "Invoice"}
                            ],
                        },
                        {
                            "Amount": applied,
                            "LinkedTxn": [{"TxnId": memo_id, "TxnType": "CreditMemo"}],
                        },
                    ],
                },
            )
        return ExternalRef(
            ExternalKind.CREDIT_NOTE, memo_id, str(row.get("DocNumber") or note.number)
        )

    # ---------------------------------------------------------------------------------- payment

    async def record_payment(self, conn: ConnectionRef, payment: AccountingPayment) -> ExternalRef:
        if payment.bank_charges > 0 or payment.bank_charges_account_ref:
            # TODO(verify): QuickBooks has no bank-charge field on a Payment (a separate expense or
            # deposit line is needed); refuse rather than book the charges twice.
            raise AccountingValidationError(
                "Payments with bank charges can't be sent to QuickBooks yet."
            )
        invoice = _as_dict(
            _as_dict(await self._call(conn, "GET", f"/invoice/{payment.invoice.external_id}")).get(
                "Invoice"
            )
        )
        customer = str(_as_dict(invoice.get("CustomerRef")).get("value") or "")
        if not customer:
            raise AccountingValidationError(
                f"QuickBooks invoice {payment.invoice.external_id} has no customer."
            )
        body: dict[str, Any] = {
            "CustomerRef": {"value": customer},
            "TotalAmt": payment.amount,
            "TxnDate": payment.paid_on.isoformat(),
            "DepositToAccountRef": {"value": payment.deposit_account_ref},
            "PrivateNote": f"{OURS} payment {payment.local_id}",
            "Line": [
                {
                    "Amount": payment.amount,
                    "LinkedTxn": [{"TxnId": payment.invoice.external_id, "TxnType": "Invoice"}],
                }
            ],
            **await self._currency_fields(
                conn, payment.currency, payment.base_currency, payment.exchange_rate
            ),
        }
        if payment.reference:
            body["PaymentRefNum"] = payment.reference[:PAYMENT_REF_MAX]
        data = await self._call(
            conn,
            "POST",
            "/payment",
            params={"requestid": _request_id("payment", payment.idempotency_key, payment.local_id)},
            body=body,
        )
        row = _as_dict(data.get("Payment"))
        return ExternalRef(ExternalKind.PAYMENT, str(row["Id"]))

    # ------------------------------------------------------------------------------------- void

    async def void_document(self, conn: ConnectionRef, ref: ExternalRef, reason: str) -> None:
        # QuickBooks' void takes no reason; it is kept on our side. A document that is gone, or
        # already void, counts as void.
        entity, key, op = {
            ExternalKind.INVOICE: ("invoice", "Invoice", "void"),
            # TODO(verify): credit memos and payments are removed with `operation=delete`; Intuit
            # may also offer `void` for them.
            ExternalKind.CREDIT_NOTE: ("creditmemo", "CreditMemo", "delete"),
            ExternalKind.PAYMENT: ("payment", "Payment", "delete"),
        }.get(ref.kind, ("", "", ""))
        if not entity:
            raise AccountingValidationError("A QuickBooks customer cannot be voided.")
        try:
            current = _as_dict(
                _as_dict(await self._call(conn, "GET", f"/{entity}/{ref.external_id}")).get(key)
            )
            if (
                key == "Invoice"
                and Decimal(str(current.get("TotalAmt", 1))) == 0
                and Decimal(str(current.get("Balance", 1))) == 0
            ):
                return  # a voided invoice has total and balance 0
            if key in ("Invoice", "CreditMemo"):
                await self._unlink(conn, current)
                current = _as_dict(  # deleting a payment changes the document's SyncToken
                    _as_dict(await self._call(conn, "GET", f"/{entity}/{ref.external_id}")).get(key)
                )
            await self._call(
                conn,
                "POST",
                f"/{entity}",
                params={"operation": op},
                body={"Id": ref.external_id, "SyncToken": str(current.get("SyncToken", "0"))},
            )
        except QuickBooksNotFoundError:
            return  # nothing there, or already deleted: a retried void is done

    async def _unlink(self, conn: ConnectionRef, doc: dict[str, Any]) -> None:
        """Payments linked to a document block voiding or deleting it. Ours (EximFlow's own payments
        and credit applications) are deleted first; anyone else's are never touched."""
        ours: list[dict[str, Any]] = []
        for link in _as_list(doc.get("LinkedTxn")):
            if link.get("TxnType") != "Payment":
                continue
            pay = _as_dict(
                _as_dict(await self._call(conn, "GET", f"/payment/{link.get('TxnId')}")).get(
                    "Payment"
                )
            )
            if not str(pay.get("PrivateNote") or "").startswith(OURS):
                raise AccountingValidationError(
                    f"QuickBooks document {doc.get('DocNumber') or doc.get('Id')} has a payment or "
                    "credit applied that EximFlow didn't record; remove it in QuickBooks first."
                )
            ours.append(pay)
        for pay in ours:
            await self._call(
                conn,
                "POST",
                "/payment",
                params={"operation": "delete"},
                body={"Id": str(pay["Id"]), "SyncToken": str(pay.get("SyncToken", "0"))},
            )

    # ------------------------------------------------------------------------------ mapping lists

    async def list_accounts(self, conn: ConnectionRef) -> list[ExternalAccount]:
        return [
            ExternalAccount(
                external_id=str(r["Id"]),
                name=str(r.get("Name", "")),
                code=str(r["AcctNum"]) if r.get("AcctNum") else None,
                type=str(r["AccountType"]) if r.get("AccountType") else None,
            )
            for r in await self._select(conn, "Account", "Active = true")
        ]

    async def list_tax_rates(self, conn: ConnectionRef) -> list[ExternalTaxRate]:
        rates = {
            str(r["Id"]): Decimal(str(r["RateValue"]))
            for r in await self._select(conn, "TaxRate", "Active = true")
            if r.get("RateValue") is not None
        }
        out: list[ExternalTaxRate] = []
        for r in await self._select(conn, "TaxCode", "Active = true"):
            parts = _as_list(_as_dict(r.get("SalesTaxRateList")).get("TaxRateDetail"))
            refs = [str(_as_dict(p.get("TaxRateRef")).get("value")) for p in parts]
            total = sum((rates[x] for x in refs if x in rates), Decimal(0)) if refs else None
            out.append(
                ExternalTaxRate(external_id=str(r["Id"]), name=str(r.get("Name", "")), rate=total)
            )
        return out

    async def list_items(self, conn: ConnectionRef) -> list[ExternalItem]:
        return [
            ExternalItem(
                external_id=str(r["Id"]),
                name=str(r.get("Name", "")),
                code=str(r["Sku"]) if r.get("Sku") else None,
            )
            for r in await self._select(conn, "Item", "Active = true")
        ]


# -------------------------------------------------------------------------------- response checks


def _json(resp: httpx.Response) -> dict[str, Any]:
    try:
        return _as_dict(json.loads(resp.content, parse_float=Decimal))
    except ValueError:
        return {}


def _retry_after(resp: httpx.Response) -> int:
    raw = resp.headers.get("retry-after")
    if raw and raw.strip().isdigit():
        return max(1, int(raw.strip()))
    return DEFAULT_RETRY_AFTER_S


def _fault_text(body: dict[str, Any]) -> tuple[str, str]:
    """(readable message, error code) from Intuit's `Fault.Error[]`."""
    errors = _as_list(_as_dict(body.get("Fault")).get("Error"))
    if not errors:
        return "", ""
    first = errors[0]
    parts = [str(first.get("Message") or "").strip(), str(first.get("Detail") or "").strip()]
    return ": ".join(p for p in parts if p), str(first.get("code") or "")


def _check(resp: httpx.Response) -> dict[str, Any]:
    """Map a QuickBooks answer to its JSON or to one of the port's three errors."""
    status = resp.status_code
    body = _json(resp)
    message, code = _fault_text(body)
    if status == 429:
        raise QuickBooksUnavailableError("QuickBooks rate limit reached", _retry_after(resp))
    if status >= 500:
        raise QuickBooksUnavailableError(f"QuickBooks answered {status}", _retry_after(resp))
    if status == 401:
        raise AccountingAuthError("QuickBooks refused our sign-in; reconnect it.")
    if status == 403:
        raise AccountingAuthError(
            f"QuickBooks denied access{': ' + message if message else ''}; reconnect it."
        )
    if code == "6240":
        raise AccountingValidationError(
            "QuickBooks says that name is already used by a customer, vendor or employee "
            "(inactive ones count); rename it or link the existing one."
        )
    # TODO(verify): "Object Not Found" is error code 610 on an HTTP 400 (a plain 404 is also mapped)
    # and a duplicate name is 6240.
    if status == 404 or code == "610":
        raise QuickBooksNotFoundError(message or "QuickBooks has no such record.")
    if status >= 400 or "Fault" in body:
        if _as_dict(body.get("Fault")).get("type") == "SystemFault":
            raise QuickBooksUnavailableError(
                f"QuickBooks failed the request{': ' + message if message else ''}"
            )
        raise AccountingValidationError(message or f"QuickBooks refused the request ({status}).")
    return body
