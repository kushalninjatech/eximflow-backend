"""Zoho Books adapter for the accounting port (ADR 0395, ticket #335): direct OAuth 2.0 with `httpx`.

Every endpoint below was read in the current Zoho Books API v3 reference on 2026-12-10 (the
published OpenAPI documents `https://www.zoho.com/books/api/v3/<group>/<group>.yml` and the pages
they belong to). Base path `/books/v3`; every call carries `?organization_id=<id>`; auth header
`Authorization: Zoho-oauthtoken <access token>`.

- Data centres and API base URIs (introduction, "Multiple Data Centers"), accessed 2026-12-10,
  https://www.zoho.com/books/api/v3/introduction/ : .com, .eu, .in, .com.au, .jp, .ca, .com.cn,
  .sa, .ae -> `https://www.zohoapis.<tld>/books/v3`. Limits (same page, "API Call Limit"): 100
  requests per minute per organization, 1000-10000 a day by plan, answered with HTTP 429 and
  `{"code": 44 | 45, "message": ...}`; 5-10 concurrent calls.
- OAuth, accessed 2026-12-10, https://www.zoho.com/books/api/v3/oauth/ : refresh with
  `POST {accounts}/oauth/v2/token` (`refresh_token`, `client_id`, `client_secret`,
  `grant_type=refresh_token`) -> `{"access_token", "api_domain", "token_type", "expires_in": 3600}`;
  access tokens last one hour; at most 10 new access tokens per refresh token per 10 minutes
  ("Token Validity"); a revoked refresh token answers `invalid_code`. Accounts servers
  (https://www.zoho.com/accounts/protocol/oauth/multi-dc.html and
  https://accounts.zoho.com/oauth/serverinfo, accessed 2026-12-10): accounts.zoho.com, .eu, .in,
  .com.au, .jp, .sa, .ae and accounts.zohocloud.ca (Canada).
- Contacts, https://www.zoho.com/books/api/v3/contacts/ (accessed 2026-12-10): `POST /contacts`,
  `PUT /contacts/{contact_id}`, `GET /contacts` (filter `contact_name`), `GET /contacts/{id}`.
- Invoices, https://www.zoho.com/books/api/v3/invoices/ (accessed 2026-12-10): `POST /invoices`
  (query `ignore_auto_number_generation`; body `customer_id`, `currency_id`, `invoice_number`,
  `reference_number`, `date`, `due_date`, `is_inclusive_tax`, `exchange_rate`, `line_items[]` with
  `item_id`, `name`, `description`, `rate`, `quantity`, `unit`, `tax_id`), `GET /invoices` (filters
  `invoice_number`, `reference_number`), `GET /invoices/{id}`, `POST /invoices/{id}/status/sent`,
  `POST /invoices/{id}/status/void`, `DELETE /invoices/{id}` (clean-up of a draft we just made).
- Credit notes, https://www.zoho.com/books/api/v3/credit-notes/ (accessed 2026-12-10):
  `POST /creditnotes` (body `customer_id`, `date`, `creditnote_number`, `reference_number`,
  `currency_id`, `exchange_rate`, `is_inclusive_tax`, `line_items[]` with `item_id`, `account_id`,
  `tax_id`, `name`, `description`, `rate`, `quantity`; query `ignore_auto_number_generation`),
  `GET /creditnotes` (filter `creditnote_number`), `POST /creditnotes/{id}/invoices` (body
  `invoices[{invoice_id, amount_applied}]`), `POST /creditnotes/{id}/status/void`.
- Customer payments, https://www.zoho.com/books/api/v3/customer-payments/ (accessed 2026-12-10):
  `POST /customerpayments` (body `customer_id`, `payment_mode`, `amount`, `date`,
  `reference_number`, `description`, `exchange_rate`, `bank_charges`, `account_id`,
  `invoices[{invoice_id, amount_applied}]`), `GET /customerpayments` (filter `reference_number`),
  `DELETE /customerpayments/{payment_id}`.
- Currencies, https://www.zoho.com/books/api/v3/currency/ : `GET /settings/currencies`.
- Chart of accounts, https://www.zoho.com/books/api/v3/chart-of-accounts/ : `GET /chartofaccounts`.
  Taxes, https://www.zoho.com/books/api/v3/taxes/ : `GET /settings/taxes`. Items,
  https://www.zoho.com/books/api/v3/items/ : `GET /items` (all accessed 2026-12-10).

Zoho has no idempotency header (none is documented), so a document is looked up by our number (the
invoice number is also sent as `reference_number`) before it is created, and a found document is
returned as is: a retried outbox send never books twice.

What the documentation does not settle stays marked and is listed in
`docs/reference/verify_register.yaml` (id ENG-ZOHO-BOOKS).

Tokens are never logged and never appear in an error message.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final, NoReturn, cast

import httpx

from app.clients.accounting.base import (
    AccountingAuthError,
    AccountingContact,
    AccountingCreditNote,
    AccountingError,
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

# data centre -> (API domain, accounts domain)
_DATA_CENTRES: Final[dict[str, tuple[str, str]]] = {
    "com": ("https://www.zohoapis.com", "https://accounts.zoho.com"),
    "eu": ("https://www.zohoapis.eu", "https://accounts.zoho.eu"),
    "in": ("https://www.zohoapis.in", "https://accounts.zoho.in"),
    "com.au": ("https://www.zohoapis.com.au", "https://accounts.zoho.com.au"),
    "jp": ("https://www.zohoapis.jp", "https://accounts.zoho.jp"),
    # Canada's accounts server is zohocloud.ca (multi-dc page), unlike the other .ca-style names.
    "ca": ("https://www.zohoapis.ca", "https://accounts.zohocloud.ca"),
    # TODO(verify): accounts server for the China data centre (not in Zoho's serverinfo list).
    "com.cn": ("https://www.zohoapis.com.cn", "https://accounts.zoho.com.cn"),
    "sa": ("https://www.zohoapis.sa", "https://accounts.zoho.sa"),
    "ae": ("https://www.zohoapis.ae", "https://accounts.zoho.ae"),
}
_ALIASES: Final[dict[str, str]] = {"us": "com", "au": "com.au", "cn": "com.cn"}

API_PATH: Final = "/books/v3"
REFRESH_SKEW: Final = timedelta(seconds=120)
PAGE_SIZE: Final = 200
DEFAULT_RETRY_AFTER_S: Final = 60
DAILY_LIMIT_RETRY_AFTER_S: Final = 3600
_CENT: Final = Decimal("0.01")


class ZohoUnavailableError(AccountingUnavailableError):
    """Unavailable, with how long to wait (seconds) before the next try."""

    def __init__(self, message: str, retry_after_s: int = DEFAULT_RETRY_AFTER_S) -> None:
        super().__init__(f"{message} (retry after {retry_after_s}s)")
        self.retry_after_s = retry_after_s


class ZohoNotFoundError(AccountingValidationError):
    """Zoho answered 404: the document is not in this organisation."""


def normalise_data_centre(value: str) -> str:
    key = value.strip().lower().lstrip(".")
    key = _ALIASES.get(key, key)
    if key not in _DATA_CENTRES:
        raise AccountingAuthError(f"Unknown Zoho data centre {value!r}; reconnect Zoho Books.")
    return key


@dataclass(frozen=True)
class ZohoCredentials:
    """The token blob stored encrypted in `accounting_connections.credentials_ref`."""

    data_centre: str
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime
    organization_id: str | None = None

    @classmethod
    def from_blob(cls, blob: str | None) -> ZohoCredentials:
        if not blob:
            raise AccountingAuthError("Zoho Books is not connected; reconnect it.")
        try:
            raw = cast("dict[str, Any]", json.loads(blob))
            expires = raw.get("expires_at")
            when = (
                datetime.fromisoformat(str(expires)) if expires else datetime.fromtimestamp(0, UTC)
            )
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            org = raw.get("organization_id")
            return cls(
                data_centre=normalise_data_centre(str(raw["data_centre"])),
                access_token=str(raw.get("access_token") or ""),
                refresh_token=str(raw["refresh_token"]),
                expires_at=when,
                organization_id=str(org) if org else None,
            )
        except AccountingAuthError:
            raise
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise AccountingAuthError("Zoho Books credentials are unreadable; reconnect.") from exc

    def to_blob(self) -> str:
        return json.dumps(
            {
                "data_centre": self.data_centre,
                "access_token": self.access_token,
                "refresh_token": self.refresh_token,
                "expires_at": self.expires_at.isoformat(),
                "organization_id": self.organization_id,
            }
        )


CredentialsCallback = Callable[[ConnectionRef, str], Awaitable[None]]


def _dumps(value: Any) -> str:
    """JSON with money as exact decimal numbers (never floats): `Decimal("0.30")` -> `0.30`."""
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
    return value.quantize(_CENT)


def _as_dict(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


class ZohoBooksProvider:
    """`AccountingProvider` for Zoho Books.

    Credentials come from `conn.credentials` (the JSON blob of `ZohoCredentials`) and the
    organisation id from `conn.external_org_id`; a constructor `credentials` overrides both
    (single-connection use). A refreshed token is kept in memory for the process and handed to
    `on_credentials_refreshed(conn, new_blob)` so the caller can persist it (ADR 0395).
    """

    name = AccountingProviderKey.ZOHO_BOOKS

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        client_id: str | None,
        client_secret: str | None,
        clock: Callable[[], datetime] = clock_now,
        credentials: ZohoCredentials | None = None,
        on_credentials_refreshed: CredentialsCallback | None = None,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._clock = clock
        self._override = credentials
        self.on_credentials_refreshed = on_credentials_refreshed
        self._cache: dict[uuid.UUID, ZohoCredentials] = {}
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._currencies: dict[str, dict[str, str]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ credentials and tokens

    def _credentials(self, conn: ConnectionRef) -> ZohoCredentials:
        stored = self._override or ZohoCredentials.from_blob(conn.credentials)
        cached = self._cache.get(conn.connection_id)
        if (
            cached is not None
            and cached.refresh_token == stored.refresh_token
            and cached.expires_at > stored.expires_at
        ):
            return cached
        return stored

    def _org(self, conn: ConnectionRef, creds: ZohoCredentials) -> str:
        org = conn.external_org_id or creds.organization_id
        if not org:
            raise AccountingAuthError("No Zoho Books organisation is selected; reconnect.")
        return org

    async def _fresh(self, conn: ConnectionRef) -> ZohoCredentials:
        creds = self._credentials(conn)
        if creds.access_token and self._clock() < creds.expires_at - REFRESH_SKEW:
            return creds
        return await self._refresh(conn, creds)

    async def _refresh(self, conn: ConnectionRef, stale: ZohoCredentials) -> ZohoCredentials:
        lock = self._locks.setdefault(conn.connection_id, asyncio.Lock())
        async with lock:
            # Someone else may have refreshed while we waited.
            current = self._credentials(conn)
            if current.access_token != stale.access_token and current.expires_at > self._clock():
                return current
            if not self._client_id or not self._client_secret:
                raise AccountingAuthError("Zoho Books is not configured on this server.")
            accounts = _DATA_CENTRES[stale.data_centre][1]
            # TODO(verify): sent refresh as a form body, not the documented query string, to keep the
            # secret out of URLs and httpx's request log; Zoho should accept both.
            try:
                resp = await self._http.post(
                    f"{accounts}/oauth/v2/token",
                    data={
                        "refresh_token": stale.refresh_token,
                        "client_id": self._client_id,
                        "client_secret": self._client_secret,
                        "grant_type": "refresh_token",
                    },
                )
            except httpx.HTTPError as exc:
                raise ZohoUnavailableError(
                    f"Zoho accounts server unreachable ({type(exc).__name__})"
                ) from exc
            if resp.status_code == 429 or resp.status_code >= 500:
                raise ZohoUnavailableError(
                    f"Zoho accounts server answered {resp.status_code}", _retry_after(resp)
                )
            body = _json(resp)
            token = body.get("access_token")
            if not isinstance(token, str) or not token:
                error = str(body.get("error") or "")
                if error.lower().replace(" ", "_") == "access_denied":
                    # Too many refreshes for this refresh token (10 per 10 minutes).
                    raise ZohoUnavailableError(
                        "Zoho refused a new access token (too many refreshes)", 600
                    )
                raise AccountingAuthError(
                    f"Zoho Books refused the saved sign-in ({error or resp.status_code}); "
                    "reconnect it."
                )
            expires_in = body.get("expires_in")
            seconds = int(expires_in) if isinstance(expires_in, int | float) else 3600
            new = ZohoCredentials(
                data_centre=stale.data_centre,
                access_token=token,
                refresh_token=str(body.get("refresh_token") or stale.refresh_token),
                expires_at=self._clock() + timedelta(seconds=seconds),
                organization_id=stale.organization_id,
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
        query = {**(params or {}), "organization_id": self._org(conn, creds)}
        content = _dumps(body).encode() if body is not None else None
        resp: httpx.Response | None = None
        for attempt in (0, 1):
            headers = {"Authorization": f"Zoho-oauthtoken {creds.access_token}"}
            if content is not None:
                headers["Content-Type"] = "application/json"
            try:
                resp = await self._http.request(
                    method,
                    f"{_DATA_CENTRES[creds.data_centre][0]}{API_PATH}{path}",
                    params=query,
                    content=content,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise ZohoUnavailableError(
                    f"Zoho Books unreachable ({type(exc).__name__})"
                ) from exc
            if resp.status_code == 401 and attempt == 0:
                creds = await self._refresh(conn, creds)
                continue
            break
        assert resp is not None
        return _check(resp)

    async def _list(
        self, conn: ConnectionRef, path: str, key: str, params: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        page = 1
        while True:
            data = await self._call(
                conn,
                "GET",
                path,
                params={**(params or {}), "page": str(page), "per_page": str(PAGE_SIZE)},
            )
            rows.extend(_as_list(data.get(key)))
            more = _as_dict(data.get("page_context")).get("has_more_page")
            if more is not True:
                return rows
            page += 1

    # --------------------------------------------------------------------------------- helpers

    async def _currency_id(self, conn: ConnectionRef, code: str) -> str:
        creds = self._credentials(conn)
        scope = f"{creds.data_centre}:{self._org(conn, creds)}"
        table = self._currencies.get(scope)
        found = table.get(code.upper()) if table is not None else None
        if found is None:  # not cached, or a currency added in Zoho since: read the list again
            rows = await self._list(conn, "/settings/currencies", "currencies")
            table = {
                str(r["currency_code"]).upper(): str(r["currency_id"])
                for r in rows
                if r.get("currency_code") and r.get("currency_id")
            }
            self._currencies[scope] = table
            found = table.get(code.upper())
        if found is None:
            raise AccountingValidationError(
                f"Currency {code} is not enabled in Zoho Books; add it under Settings, Currencies."
            )
        return found

    def _line(self, line: AccountingLine, *, with_account: bool) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": line.description[:100] or "Item",
            "description": line.description,
            "rate": line.unit_price,
            "quantity": line.quantity,
            "unit": line.unit,
            "tax_id": line.tax_ref,
        }
        if line.item_ref:
            out["item_id"] = line.item_ref
        if with_account and line.account_ref:
            # TODO(verify): the invoice line schema lists no `account_id` (credit-note lines do);
            # sent anyway so the DTO's mapped sales account is used where Zoho honours it.
            out["account_id"] = line.account_ref
        return out

    # --------------------------------------------------------------------------------- contacts

    async def upsert_contact(self, conn: ConnectionRef, contact: AccountingContact) -> ExternalRef:
        body: dict[str, Any] = {
            "contact_name": contact.display_name or contact.name,
            "company_name": contact.name,
            "contact_type": "customer",
            "customer_sub_type": "business",
        }
        marker = f"EximFlow ref: {contact.local_id}"
        notes: list[str] = []
        for kind, value in contact.tax_ids:
            key = kind.strip().lower()
            if key in {"gstin", "gst", "gst_no"}:
                body["gst_no"] = value
            elif key in {"trn", "tax_reg_no"}:
                body["tax_reg_no"] = value
            elif key in {"vat", "vat_reg_no"}:
                body["vat_reg_no"] = value
            else:
                notes.append(f"{kind}: {value}")
        body["notes"] = marker + ("\nTax ids: " + "; ".join(notes) if notes else "")
        if contact.currency:
            body["currency_id"] = await self._currency_id(conn, contact.currency)
        if contact.email:
            body["contact_persons"] = [{"email": contact.email, "is_primary_contact": True}]
        if contact.address is not None:
            addr = contact.address
            body["billing_address"] = {
                "address": addr.lines[0] if addr.lines else "",
                "street2": ", ".join(addr.lines[1:]),
                "city": addr.city or "",
                "state": addr.region or "",
                "zip": addr.postal_code or "",
                "country": addr.country or contact.country,
            }
        if contact.existing is not None:
            eid = contact.existing.external_id
            data = await self._call(conn, "PUT", f"/contacts/{eid}", body=body)
            got = _as_dict(data.get("contact"))
            return ExternalRef(ExternalKind.CONTACT, str(got.get("contact_id") or eid))
        wanted = str(body["contact_name"])
        # Zoho refuses a second contact with the same name, so a retry is found by name and
        # reused only when it carries our marker; a contact someone made by hand is never taken
        # over (it could be a different customer).
        for row in _as_list(
            (
                await self._call(
                    conn,
                    "GET",
                    "/contacts",
                    params={"contact_name": wanted, "contact_type": "customer"},
                )
            ).get("contacts")
        ):
            if str(row.get("contact_name", "")).strip().lower() == wanted.strip().lower():
                cid = str(row["contact_id"])
                detail = _as_dict(
                    (await self._call(conn, "GET", f"/contacts/{cid}")).get("contact")
                )
                if marker not in str(detail.get("notes") or ""):
                    raise AccountingValidationError(
                        f"A Zoho Books contact named {wanted} already exists; link it to the "
                        "EximFlow customer instead."
                    )
                await self._call(conn, "PUT", f"/contacts/{cid}", body=body)
                return ExternalRef(ExternalKind.CONTACT, cid)
        data = await self._call(conn, "POST", "/contacts", body=body)
        created = _as_dict(data.get("contact"))
        return ExternalRef(ExternalKind.CONTACT, str(created["contact_id"]))

    # ---------------------------------------------------------------------------------- invoice

    async def _find(
        self,
        conn: ConnectionRef,
        path: str,
        key: str,
        params: dict[str, str],
        field_: str,
        number: str,
    ) -> dict[str, Any] | None:
        for row in _as_list((await self._call(conn, "GET", path, params=params)).get(key)):
            if str(row.get(field_, "")) == number:
                return row
        return None

    @staticmethod
    async def _unfinished(
        exc: AccountingError,
        *,
        created: bool,
        what: str,
        cleanup: Callable[[], Awaitable[Any]],
    ) -> NoReturn:
        """A document is in Zoho Books but could not be finished. Never report it as refused (the
        sender would treat it as certainly not in the books): remove what we just made and then
        refuse, or, when that fails or the document was not ours to remove, say it may be there."""
        if created:
            try:
                await cleanup()
            except AccountingError as cleanup_error:
                raise ZohoUnavailableError(
                    f"{what} may be in Zoho Books and could not be removed ({exc}); check it"
                ) from cleanup_error
            raise exc
        raise ZohoUnavailableError(
            f"{what} is in Zoho Books but cannot be finished: {exc}"
        ) from exc

    @staticmethod
    def _check_total(kind: str, row: dict[str, Any], total: Decimal) -> None:
        got = row.get("total")
        if got is None:
            return
        if _cents(Decimal(str(got))) != _cents(total):
            raise AccountingValidationError(
                f"Zoho Books shows {kind} {row.get('invoice_number') or row.get('creditnote_number')}"
                f" with total {got}, not {total}: check it in Zoho Books."
            )

    async def create_invoice(self, conn: ConnectionRef, invoice: AccountingInvoice) -> ExternalRef:
        row = await self._find(
            conn,
            "/invoices",
            "invoices",
            {"reference_number": invoice.number},
            "reference_number",
            invoice.number,
        ) or await self._find(
            conn,
            "/invoices",
            "invoices",
            {"invoice_number": invoice.number},
            "invoice_number",
            invoice.number,
        )
        created = row is None
        if row is None:
            body: dict[str, Any] = {
                "customer_id": invoice.contact.external_id,
                "currency_id": await self._currency_id(conn, invoice.currency),
                "invoice_number": invoice.number,
                "reference_number": invoice.number,
                "date": invoice.issue_date.isoformat(),
                "due_date": invoice.due_date.isoformat(),
                "is_inclusive_tax": invoice.tax_inclusive,
                "line_items": [self._line(x, with_account=True) for x in invoice.lines],
            }
            if invoice.exchange_rate is not None:
                body["exchange_rate"] = invoice.exchange_rate
            if invoice.reference:
                body["notes"] = f"Reference: {invoice.reference}"
            data = await self._call(
                conn,
                "POST",
                "/invoices",
                params={"ignore_auto_number_generation": "true"},
                body=body,
            )
            row = _as_dict(data.get("invoice"))
        invoice_id = str(row["invoice_id"])
        try:
            self._check_total("invoice", row, invoice.total)
            if str(row.get("status", "")) == "draft":
                # An API-made invoice is a draft; only a sent one is in the ledger and can be voided.
                await self._call(conn, "POST", f"/invoices/{invoice_id}/status/sent")
        except (AccountingValidationError, AccountingAuthError) as exc:
            await self._unfinished(
                exc,
                created=created,
                what=f"invoice {invoice.number}",
                cleanup=lambda: self._call(conn, "DELETE", f"/invoices/{invoice_id}"),
            )
        return ExternalRef(
            ExternalKind.INVOICE, invoice_id, str(row.get("invoice_number") or invoice.number)
        )

    # ------------------------------------------------------------------------------ credit note

    async def create_credit_note(
        self, conn: ConnectionRef, note: AccountingCreditNote
    ) -> ExternalRef:
        row = await self._find(
            conn,
            "/creditnotes",
            "creditnotes",
            {"creditnote_number": note.number},
            "creditnote_number",
            note.number,
        )
        created = row is None
        if row is None:
            body: dict[str, Any] = {
                "customer_id": note.contact.external_id,
                "currency_id": await self._currency_id(conn, note.currency),
                "creditnote_number": note.number,
                "reference_number": note.applies_to.number or note.number,
                "date": note.note_date.isoformat(),
                "is_inclusive_tax": note.tax_inclusive,
                # TODO(verify): the UAE edition requires `reason_for_credit_debit_note` from a fixed
                # list; the free-text reason goes in `notes` only.
                "notes": note.reason,
                "line_items": [self._line(x, with_account=True) for x in note.lines],
            }
            if note.exchange_rate is not None:
                body["exchange_rate"] = note.exchange_rate
            data = await self._call(
                conn,
                "POST",
                "/creditnotes",
                params={"ignore_auto_number_generation": "true"},
                body=body,
            )
            row = _as_dict(data.get("creditnote"))
        note_id = str(row["creditnote_id"])
        try:
            self._check_total("credit note", row, note.total)
            balance = Decimal(str(row.get("balance", note.total)))
            if balance > 0:
                await self._call(
                    conn,
                    "POST",
                    f"/creditnotes/{note_id}/invoices",
                    body={
                        "invoices": [
                            {
                                "invoice_id": note.applies_to.external_id,
                                "amount_applied": min(balance, note.total),
                            }
                        ]
                    },
                )
        except (AccountingValidationError, AccountingAuthError) as exc:
            await self._unfinished(
                exc,
                created=created,
                what=f"credit note {note.number}",
                cleanup=lambda: self._call(conn, "POST", f"/creditnotes/{note_id}/status/void"),
            )
        return ExternalRef(
            ExternalKind.CREDIT_NOTE, note_id, str(row.get("creditnote_number") or note.number)
        )

    # ---------------------------------------------------------------------------------- payment

    async def record_payment(self, conn: ConnectionRef, payment: AccountingPayment) -> ExternalRef:
        # Our own unique reference, never the bank's: two payments may share a bank reference and
        # one must not swallow the other.
        if payment.bank_charges > 0 or payment.bank_charges_account_ref:
            # TODO(verify): whether Zoho's `amount` is gross or net of `bank_charges`, in which
            # currency the charges are, and how to choose their account; until then refuse rather
            # than risk booking the charges twice.
            raise AccountingValidationError(
                "Payments with bank charges can't be sent to Zoho Books yet."
            )
        reference = f"EXF-{payment.local_id}"
        invoice = _as_dict(
            (await self._call(conn, "GET", f"/invoices/{payment.invoice.external_id}")).get(
                "invoice"
            )
        )
        customer_id = str(invoice.get("customer_id") or "")
        if not customer_id:
            raise AccountingValidationError(
                f"Zoho Books invoice {payment.invoice.external_id} has no customer."
            )
        found = await self._find(
            conn,
            "/customerpayments",
            "customerpayments",
            {"reference_number": reference, "customer_id": customer_id},
            "reference_number",
            reference,
        )
        if found is None:
            body: dict[str, Any] = {
                "customer_id": customer_id,
                "payment_mode": "banktransfer",
                "amount": payment.amount,
                "date": payment.paid_on.isoformat(),
                "reference_number": reference,
                "description": f"Payment received{' (' + payment.reference + ')' if payment.reference else ''}",
                "account_id": payment.deposit_account_ref,
                "invoices": [
                    {
                        "invoice_id": payment.invoice.external_id,
                        "amount_applied": payment.amount,
                    }
                ],
            }
            if payment.exchange_rate is not None:
                body["exchange_rate"] = payment.exchange_rate
            data = await self._call(conn, "POST", "/customerpayments", body=body)
            found = _as_dict(data.get("payment"))
        return ExternalRef(ExternalKind.PAYMENT, str(found["payment_id"]), reference)

    # ------------------------------------------------------------------------------------- void

    async def void_document(self, conn: ConnectionRef, ref: ExternalRef, reason: str) -> None:
        # Zoho's void calls take no reason; it is kept on our side (the sync item's log). A
        # document that is gone counts as void.
        if ref.kind == ExternalKind.INVOICE:
            try:
                current = await self._call(conn, "GET", f"/invoices/{ref.external_id}")
            except ZohoNotFoundError:
                return  # nothing there to void
            if _as_dict(current.get("invoice")).get("status") == "void":
                return
            await self._call(conn, "POST", f"/invoices/{ref.external_id}/status/void")
        elif ref.kind == ExternalKind.CREDIT_NOTE:
            try:
                current = await self._call(conn, "GET", f"/creditnotes/{ref.external_id}")
            except ZohoNotFoundError:
                return
            if _as_dict(current.get("creditnote")).get("status") == "void":
                return
            await self._call(conn, "POST", f"/creditnotes/{ref.external_id}/status/void")
        elif ref.kind == ExternalKind.PAYMENT:
            try:
                await self._call(conn, "DELETE", f"/customerpayments/{ref.external_id}")
            except ZohoNotFoundError:
                return  # already deleted: a retried void is done
        else:
            raise AccountingValidationError("A Zoho Books contact cannot be voided.")

    # ------------------------------------------------------------------------------- mapping lists

    async def list_accounts(self, conn: ConnectionRef) -> list[ExternalAccount]:
        rows = await self._list(
            conn, "/chartofaccounts", "chartofaccounts", {"filter_by": "AccountType.Active"}
        )
        return [
            ExternalAccount(
                external_id=str(r["account_id"]),
                name=str(r.get("account_name", "")),
                code=str(r["account_code"]) if r.get("account_code") else None,
                type=str(r["account_type"]) if r.get("account_type") else None,
            )
            for r in rows
            if r.get("is_active", True)
        ]

    async def list_tax_rates(self, conn: ConnectionRef) -> list[ExternalTaxRate]:
        rows = await self._list(conn, "/settings/taxes", "taxes")
        return [
            ExternalTaxRate(
                external_id=str(r["tax_id"]),
                name=str(r.get("tax_name", "")),
                rate=Decimal(str(r["tax_percentage"]))
                if r.get("tax_percentage") is not None
                else None,
            )
            for r in rows
        ]

    async def list_items(self, conn: ConnectionRef) -> list[ExternalItem]:
        rows = await self._list(conn, "/items", "items", {"filter_by": "Status.Active"})
        return [
            ExternalItem(
                external_id=str(r["item_id"]),
                name=str(r.get("name", "")),
                code=str(r["sku"]) if r.get("sku") else None,
            )
            for r in rows
        ]


# -------------------------------------------------------------------------------- response checks


def _json(resp: httpx.Response) -> dict[str, Any]:
    try:
        return _as_dict(resp.json())
    except ValueError:
        return {}


def _retry_after(resp: httpx.Response) -> int:
    raw = resp.headers.get("retry-after")
    if raw and raw.strip().isdigit():
        return max(1, int(raw.strip()))
    if _json(resp).get("code") == 45:  # the daily limit: no point trying again within the hour
        return DAILY_LIMIT_RETRY_AFTER_S
    return DEFAULT_RETRY_AFTER_S


def _check(resp: httpx.Response) -> dict[str, Any]:
    """Map a Zoho API answer to its JSON or to one of the port's three errors."""
    status = resp.status_code
    body = _json(resp)
    message = str(body.get("message") or "").strip()
    code = body.get("code")
    if status == 429:
        raise ZohoUnavailableError(
            f"Zoho Books rate limit reached{': ' + message if message else ''}", _retry_after(resp)
        )
    if status >= 500:
        raise ZohoUnavailableError(f"Zoho Books answered {status}", _retry_after(resp))
    if status == 401:
        raise AccountingAuthError("Zoho Books refused our sign-in; reconnect it.")
    if status == 403:
        raise AccountingAuthError(
            f"Zoho Books denied access{': ' + message if message else ''}; reconnect it."
        )
    # TODO(verify): that a missing record is always HTTP 404; the Zoho error table also lists
    # code 1002 ("does not exist") and some modules may answer it with a 400.
    if status == 404 or code == 1002:
        raise ZohoNotFoundError(message or "Zoho Books has no such record.")
    if status >= 400 or (code not in (None, 0)):
        raise AccountingValidationError(message or f"Zoho Books refused the request ({status}).")
    return body
