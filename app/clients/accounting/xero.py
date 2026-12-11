"""Xero adapter for the accounting port (ADR 0395, ticket #336): direct OAuth 2.0 with `httpx`.

Every endpoint below was read on 2026-12-11 in Xero's published Accounting API OpenAPI document,
https://raw.githubusercontent.com/XeroAPI/Xero-OpenAPI/master/xero_accounting.yaml (operations,
parameters, schemas and enums), and in the pages named here. Xero's developer pages are rendered
in the browser, so the figures that only they state were taken from the search snippets of the
same pages and are flagged as open in the register (id ENG-XERO).

- Tenant header, same OpenAPI document (parameter `requiredHeader`): every Accounting call carries
  `xero-tenant-id: <tenant id>` and `Authorization: Bearer <access token>`.
- Invoices (`/Invoices`): `PUT /Invoices` creates, `POST /Invoices/{InvoiceID}` updates (the way
  to void: `Status: VOIDED`), `GET /Invoices?InvoiceNumbers=...` looks one up; query
  `summarizeErrors`; header `Idempotency-Key` (description there: "safely retry requests without
  the risk of duplicate processing. 128 character max."). `Type: ACCREC` is a sales invoice;
  `Status` AUTHORISED puts it in the ledger. `CurrencyRate` ("max length = [18].[6]"; Xero's
  multicurrency guide,
  https://developer.xero.com/documentation/best-practices/data-integrity/multicurrency/,
  accessed 2026-12-11) is units of the invoice currency per ONE unit of the organisation's base
  currency, the inverse of the port's `exchange_rate`; it is inverted here.
- Credit notes (`/CreditNotes`, `Type: ACCRECCREDIT`), `POST /CreditNotes/{CreditNoteID}` (void),
  `PUT /CreditNotes/{CreditNoteID}/Allocations` (apply to an invoice).
- Payments (`/Payments`): `PUT /Payments` with `Invoice.InvoiceID`, `Account.Code`, `Date`,
  `Amount`, `Reference`, `CurrencyRate`; `POST /Payments/{PaymentID}` with `Status: DELETED`
  removes one (enum AUTHORISED, DELETED).
- Contacts: `PUT /Contacts` creates, `POST /Contacts/{ContactID}` updates, `GET /Contacts`
  (`where`). Masters: `GET /Accounts`, `GET /TaxRates`, `GET /Items`, `GET /Currencies`.
- Auth flow, https://developer.xero.com/documentation/guides/oauth2/auth-flow/ (accessed
  2026-12-11): refresh with `POST https://identity.xero.com/connect/token`, HTTP Basic client
  id and secret, form `grant_type=refresh_token&refresh_token=...`; the answer carries a new
  `access_token`, `refresh_token`, `expires_in` (1800). Refresh tokens rotate: the old one is
  honoured for a 30 minute grace period only (https://developer.xero.com/faq/oauth2). Tenants:
  `GET https://api.xero.com/connections` lists them (`tenantId`, `tenantName`); the API ticket's
  callback chooses the first and stores it as `xero_tenant_id`.
- Limits, https://developer.xero.com/documentation/guides/oauth2/limits/ (accessed 2026-12-11):
  60 calls a minute and 5000 a day per tenant, 5 at once; HTTP 429 with `Retry-After` (seconds)
  and `X-Rate-Limit-Problem`.

Accounts, tax rates and items are referred to by Xero's own codes, which the invoice lines take:
`ExternalAccount.external_id` is the account `Code`, `ExternalTaxRate.external_id` the `TaxType`,
`ExternalItem.external_id` the item `Code`.

A retried create does not duplicate: the document is looked up by our number first, and the
create carries `Idempotency-Key` (our key, or one made from the local id).

What the pages do not settle is flagged in the code and listed in
`docs/reference/verify_register.yaml` (id ENG-XERO). Tokens are never logged and never appear in an
error message.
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

API_BASE: Final = "https://api.xero.com/api.xro/2.0"
TOKEN_URL: Final = "https://identity.xero.com/connect/token"  # noqa: S105
REFRESH_SKEW: Final = timedelta(seconds=120)
# TODO(verify): the limits (60 a minute, 5000 a day per tenant, 5 at once) are from search snippets of
# Xero's limits page, not the page itself.
DEFAULT_RETRY_AFTER_S: Final = 60
DEFAULT_EXPIRES_IN_S: Final = 1800  # TODO(verify): access tokens last 30 minutes
IDEMPOTENCY_KEY_MAX: Final = 128
_CENT: Final = Decimal("0.01")
_RATE_PLACES: Final = Decimal("0.000001")
# TODO(verify): Xero's CurrencyRate precision. The spec says "max length = [18].[6]" (6 decimals);
# whether Xero rejects or rounds more decimals is unknown, so we never send more.
RATE_TOLERANCE: Final = Decimal("0.0001")  # 0.01% of the base amount
UNIT_DP: Final = {"unitdp": "4"}  # keep four decimals on UnitAmount (spec: opt-in)

CredentialsCallback = Callable[[ConnectionRef, str], Awaitable[None]]


class XeroUnavailableError(AccountingUnavailableError):
    """Unavailable, with how long to wait (seconds) before the next try."""

    def __init__(self, message: str, retry_after_s: int = DEFAULT_RETRY_AFTER_S) -> None:
        super().__init__(f"{message} (retry after {retry_after_s}s)")
        self.retry_after_s = retry_after_s


class XeroNotFoundError(AccountingValidationError):
    """Xero answered 404: the document is not in this organisation."""


@dataclass(frozen=True)
class XeroCredentials:
    """The token blob stored encrypted in `accounting_connections.credentials_ref`."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: datetime
    xero_tenant_id: str | None = None

    @classmethod
    def from_blob(cls, blob: str | None) -> XeroCredentials:
        if not blob:
            raise AccountingAuthError("Xero is not connected; reconnect it.")
        try:
            raw = cast("dict[str, Any]", json.loads(blob))
            expires = raw.get("expires_at")
            when = (
                datetime.fromisoformat(str(expires)) if expires else datetime.fromtimestamp(0, UTC)
            )
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            tenant = raw.get("xero_tenant_id")
            return cls(
                access_token=str(raw.get("access_token") or ""),
                refresh_token=str(raw["refresh_token"]),
                expires_at=when,
                xero_tenant_id=str(tenant) if tenant else None,
            )
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise AccountingAuthError("Xero credentials are unreadable; reconnect.") from exc

    def to_blob(self) -> str:
        return json.dumps(
            {
                "access_token": self.access_token,
                "refresh_token": self.refresh_token,
                "expires_at": self.expires_at.isoformat(),
                "xero_tenant_id": self.xero_tenant_id,
            }
        )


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


def xero_rate(exchange_rate: Decimal) -> Decimal:
    """The port's rate is base units per 1 foreign unit; Xero wants foreign units per 1 base."""
    if exchange_rate <= 0:
        raise AccountingValidationError("The exchange rate must be above zero.")
    rate = (Decimal(1) / exchange_rate).quantize(_RATE_PLACES)
    # Xero takes at most 6 decimals (CurrencyRate "max length = [18].[6]"), so a rate for a
    # large-unit base currency (VND, IDR) can lose real precision: refuse rather than book a
    # base amount that is off by more than the tolerance.
    if rate <= 0 or abs(Decimal(1) / rate - exchange_rate) / exchange_rate > RATE_TOLERANCE:
        raise AccountingValidationError(
            f"The exchange rate {exchange_rate} cannot be sent to Xero exactly: Xero keeps "
            "6 decimals for the rate, which would change the base-currency amount by more than "
            "0.01%. Enter this document in Xero by hand."
        )
    return rate


def _key(explicit: str, prefix: str, local_id: uuid.UUID) -> str:
    return (explicit or f"EXF-{prefix}-{local_id}")[:IDEMPOTENCY_KEY_MAX]


def _where_text(value: str) -> str:
    if '"' in value or "\\" in value:
        raise AccountingValidationError(f"{value!r} cannot be looked up in Xero.")
    return value


class XeroProvider:
    """`AccountingProvider` for Xero.

    Credentials come from `conn.credentials` (the JSON blob of `XeroCredentials`); a constructor
    `credentials` overrides it (single-connection use). A refreshed token pair is kept in memory
    and handed to `on_credentials_refreshed(conn, new_blob)` before it is used, so a rotated
    refresh token is never lost (ADR 0395).
    """

    name = AccountingProviderKey.XERO

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        client_id: str | None,
        client_secret: str | None,
        clock: Callable[[], datetime] = clock_now,
        credentials: XeroCredentials | None = None,
        on_credentials_refreshed: CredentialsCallback | None = None,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._clock = clock
        self._override = credentials
        self.on_credentials_refreshed = on_credentials_refreshed
        self._cache: dict[uuid.UUID, XeroCredentials] = {}
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._currencies: dict[str, set[str]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ credentials and tokens

    def _credentials(self, conn: ConnectionRef) -> XeroCredentials:
        stored = self._override or XeroCredentials.from_blob(conn.credentials)
        cached = self._cache.get(conn.connection_id)
        if cached is not None and cached.expires_at > stored.expires_at:
            return cached
        return stored

    @staticmethod
    def _tenant(conn: ConnectionRef, creds: XeroCredentials) -> str:
        tenant = creds.xero_tenant_id or conn.external_org_id
        if not tenant:
            raise AccountingAuthError("No Xero organisation is selected; reconnect.")
        return tenant

    async def _fresh(self, conn: ConnectionRef) -> XeroCredentials:
        creds = self._credentials(conn)
        if creds.access_token and self._clock() < creds.expires_at - REFRESH_SKEW:
            return creds
        return await self._refresh(conn, creds)

    async def _refresh(self, conn: ConnectionRef, stale: XeroCredentials) -> XeroCredentials:
        lock = self._locks.setdefault(conn.connection_id, asyncio.Lock())
        async with lock:
            # Someone else may have refreshed while we waited.
            current = self._credentials(conn)
            if current.access_token != stale.access_token and current.expires_at > self._clock():
                return current
            if not self._client_id or not self._client_secret:
                raise AccountingAuthError("Xero is not configured on this server.")
            try:
                resp = await self._http.post(
                    TOKEN_URL,
                    auth=(self._client_id, self._client_secret),
                    data={"grant_type": "refresh_token", "refresh_token": current.refresh_token},
                )
            except httpx.HTTPError as exc:
                raise XeroUnavailableError(
                    f"Xero sign-in server unreachable ({type(exc).__name__})"
                ) from exc
            if resp.status_code == 429 or resp.status_code >= 500:
                raise XeroUnavailableError(
                    f"Xero sign-in server answered {resp.status_code}", _retry_after(resp)
                )
            body = _json(resp)
            token = body.get("access_token")
            if resp.status_code >= 400 or not isinstance(token, str) or not token:
                error = str(body.get("error") or resp.status_code)
                raise AccountingAuthError(
                    f"Xero refused the saved sign-in ({error}); reconnect it."
                )
            expires_in = body.get("expires_in")
            seconds = (
                int(expires_in) if isinstance(expires_in, int | float) else DEFAULT_EXPIRES_IN_S
            )
            new = XeroCredentials(
                access_token=token,
                # Rotating: the new refresh token replaces the old one every time.
                refresh_token=str(body.get("refresh_token") or current.refresh_token),
                expires_at=self._clock() + timedelta(seconds=seconds),
                xero_tenant_id=current.xero_tenant_id,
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
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        creds = await self._fresh(conn)
        tenant = self._tenant(conn, creds)
        content = _dumps(body).encode() if body is not None else None
        resp: httpx.Response | None = None
        for attempt in (0, 1):
            headers = {
                "Authorization": f"Bearer {creds.access_token}",
                "xero-tenant-id": tenant,
                "Accept": "application/json",
            }
            if content is not None:
                headers["Content-Type"] = "application/json"
            if idempotency_key:
                headers["Idempotency-Key"] = idempotency_key
            try:
                resp = await self._http.request(
                    method,
                    f"{API_BASE}{path}",
                    params=params,
                    content=content,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise XeroUnavailableError(f"Xero unreachable ({type(exc).__name__})") from exc
            if resp.status_code == 401 and attempt == 0:
                creds = await self._refresh(conn, creds)
                continue
            break
        assert resp is not None
        return _check(resp)

    # --------------------------------------------------------------------------------- helpers

    async def _enabled_currencies(self, conn: ConnectionRef) -> set[str]:
        creds = self._credentials(conn)
        scope = self._tenant(conn, creds)
        table = self._currencies.get(scope)
        if table is None:
            data = await self._call(conn, "GET", "/Currencies")
            table = {
                str(r["Code"]).upper() for r in _as_list(data.get("Currencies")) if r.get("Code")
            }
            self._currencies[scope] = table
        return table

    async def _require_currency(self, conn: ConnectionRef, code: str, base: str) -> None:
        if code.upper() == base.upper():
            return
        if code.upper() in await self._enabled_currencies(conn):
            return
        # A re-read in case it was added in Xero since.
        self._currencies.pop(self._tenant(conn, self._credentials(conn)), None)
        if code.upper() in await self._enabled_currencies(conn):
            return
        raise AccountingValidationError(
            f"Currency {code} is not enabled in Xero. Foreign-currency documents need "
            "multi-currency, which depends on the Xero plan: turn it on and add "
            f"{code} under Settings, Currencies."
        )

    @staticmethod
    def _line(line: AccountingLine) -> dict[str, Any]:
        out: dict[str, Any] = {
            "Description": line.description or "Item",
            "Quantity": line.quantity,
            "UnitAmount": line.unit_price,
            "AccountCode": line.account_ref,
            "TaxType": line.tax_ref,
        }
        if line.item_ref:
            out["ItemCode"] = line.item_ref
        return out

    @staticmethod
    def _amount_types(tax_inclusive: bool) -> str:
        return "Inclusive" if tax_inclusive else "Exclusive"

    @staticmethod
    def _check_total(kind: str, row: dict[str, Any], total: Decimal) -> None:
        got = row.get("Total")
        if got is None:
            return
        if _cents(Decimal(str(got))) != _cents(total):
            raise AccountingValidationError(
                f"Xero shows {kind} {row.get('InvoiceNumber') or row.get('CreditNoteNumber')}"
                f" with total {got}, not {total}: check it in Xero."
            )

    @staticmethod
    async def _unfinished(
        exc: AccountingError,
        *,
        created: bool,
        what: str,
        cleanup: Callable[[], Awaitable[Any]],
    ) -> NoReturn:
        """A document is in Xero but could not be finished. Never report it as refused (the
        sender would treat it as certainly not in the books): void what we just made and then
        refuse, or, when that fails or the document was not ours to void, say it may be there."""
        if created:
            try:
                await cleanup()
            except AccountingError as cleanup_error:
                raise XeroUnavailableError(
                    f"{what} may be in Xero and could not be voided ({exc}); check it"
                ) from cleanup_error
            raise exc
        raise XeroUnavailableError(f"{what} is in Xero but cannot be finished: {exc}") from exc

    # --------------------------------------------------------------------------------- contacts

    async def upsert_contact(self, conn: ConnectionRef, contact: AccountingContact) -> ExternalRef:
        body: dict[str, Any] = {
            "Name": contact.display_name or contact.name,
            # Our own id in Xero's "contact number": how a retried create finds its contact.
            "ContactNumber": str(contact.local_id),
            "IsCustomer": True,
        }
        if contact.email:
            body["EmailAddress"] = contact.email
        if contact.tax_ids:
            # Xero holds one tax number per contact.
            body["TaxNumber"] = contact.tax_ids[0][1]
        if contact.currency and contact.currency.upper() in await self._enabled_currencies(conn):
            body["DefaultCurrency"] = contact.currency.upper()
        if contact.address is not None:
            addr = contact.address
            street: dict[str, Any] = {"AddressType": "STREET"}
            for i, text in enumerate(addr.lines[:4], start=1):
                street[f"AddressLine{i}"] = text
            street.update(
                {
                    "City": addr.city or "",
                    "Region": addr.region or "",
                    "PostalCode": addr.postal_code or "",
                    "Country": addr.country or contact.country,
                }
            )
            body["Addresses"] = [street]
        if contact.existing is not None:
            eid = contact.existing.external_id
            data = await self._call(
                conn,
                "POST",
                f"/Contacts/{eid}",
                body={"Contacts": [body]},
                idempotency_key=_key(contact.idempotency_key, "CON", contact.local_id),
            )
            got = _first(data, "Contacts")
            return ExternalRef(ExternalKind.CONTACT, str(got.get("ContactID") or eid))
        found = _as_list(
            (
                await self._call(
                    conn,
                    "GET",
                    "/Contacts",
                    params={"where": f'ContactNumber=="{contact.local_id}"'},
                )
            ).get("Contacts")
        )
        if found:
            cid = str(found[0]["ContactID"])
            await self._call(conn, "POST", f"/Contacts/{cid}", body={"Contacts": [body]})
            return ExternalRef(ExternalKind.CONTACT, cid)
        try:
            data = await self._call(
                conn,
                "PUT",
                "/Contacts",
                params={"summarizeErrors": "false"},
                body={"Contacts": [body]},
                idempotency_key=_key(contact.idempotency_key, "CON", contact.local_id),
            )
            created = _first(data, "Contacts")
        except AccountingValidationError as exc:
            # TODO(verify): the wording of Xero's duplicate-name error ("... is already assigned
            # to another contact").
            if "already assigned" not in str(exc).lower():
                raise
            return await self._reuse_by_name(conn, contact, str(body["Name"]), exc)
        return ExternalRef(ExternalKind.CONTACT, str(created["ContactID"]))

    async def _reuse_by_name(
        self, conn: ConnectionRef, contact: AccountingContact, name: str, refusal: AccountingError
    ) -> ExternalRef:
        """Xero refuses a second contact with the same name: take the one that has it, unless it
        already belongs to a different EximFlow customer."""
        rows = _as_list(
            (
                await self._call(
                    conn, "GET", "/Contacts", params={"where": f'Name=="{_where_text(name)}"'}
                )
            ).get("Contacts")
        )
        for row in rows:
            if str(row.get("Name", "")).strip().lower() != name.strip().lower():
                continue
            number = str(row.get("ContactNumber") or "")
            if number and number != str(contact.local_id):
                break
            return ExternalRef(ExternalKind.CONTACT, str(row["ContactID"]))
        raise AccountingValidationError(
            f"A Xero contact named {name} already exists for another customer; link it to the "
            "EximFlow customer instead."
        ) from refusal

    # ---------------------------------------------------------------------------------- invoice

    async def _find_invoice(self, conn: ConnectionRef, number: str) -> dict[str, Any] | None:
        data = await self._call(
            conn, "GET", "/Invoices", params={"InvoiceNumbers": _where_text(number), **UNIT_DP}
        )
        for row in _as_list(data.get("Invoices")):
            if row.get("Type") == "ACCREC" and str(row.get("InvoiceNumber")) == number:
                return row
        return None

    async def create_invoice(self, conn: ConnectionRef, invoice: AccountingInvoice) -> ExternalRef:
        row = await self._find_invoice(conn, invoice.number)
        if row is not None and str(row.get("Status")) in {"VOIDED", "DELETED"}:
            raise AccountingValidationError(
                f"Invoice {invoice.number} is already in Xero but is {str(row['Status']).lower()}."
            )
        created = row is None
        if row is None:
            await self._require_currency(conn, invoice.currency, invoice.base_currency)
            body: dict[str, Any] = {
                "Type": "ACCREC",
                "Contact": {"ContactID": invoice.contact.external_id},
                "InvoiceNumber": invoice.number,
                "Reference": invoice.number,
                "Date": invoice.issue_date.isoformat(),
                "DueDate": invoice.due_date.isoformat(),
                "CurrencyCode": invoice.currency,
                "LineAmountTypes": self._amount_types(invoice.tax_inclusive),
                "Status": "AUTHORISED",
                "LineItems": [self._line(x) for x in invoice.lines],
            }
            if invoice.exchange_rate is not None and invoice.currency != invoice.base_currency:
                body["CurrencyRate"] = xero_rate(invoice.exchange_rate)
            data = await self._call(
                conn,
                "PUT",
                "/Invoices",
                params={"summarizeErrors": "false", **UNIT_DP},
                body={"Invoices": [body]},
                idempotency_key=_key(invoice.idempotency_key, "INV", invoice.local_id),
            )
            row = _first(data, "Invoices")
        invoice_id = str(row["InvoiceID"])
        try:
            self._check_total("invoice", row, invoice.total)
        except AccountingValidationError as exc:
            await self._unfinished(
                exc,
                created=created,
                what=f"invoice {invoice.number}",
                cleanup=lambda: self._set_status(conn, "Invoices", invoice_id, "VOIDED"),
            )
        return ExternalRef(
            ExternalKind.INVOICE, invoice_id, str(row.get("InvoiceNumber") or invoice.number)
        )

    async def _set_status(
        self, conn: ConnectionRef, collection: str, doc_id: str, status: str
    ) -> dict[str, Any]:
        id_key = "InvoiceID" if collection == "Invoices" else "CreditNoteID"
        return await self._call(
            conn,
            "POST",
            f"/{collection}/{doc_id}",
            body={collection: [{id_key: doc_id, "Status": status}]},
        )

    # ------------------------------------------------------------------------------ credit note

    async def create_credit_note(
        self, conn: ConnectionRef, note: AccountingCreditNote
    ) -> ExternalRef:
        data = await self._call(
            conn,
            "GET",
            "/CreditNotes",
            params={"where": f'CreditNoteNumber=="{_where_text(note.number)}"', **UNIT_DP},
        )
        row: dict[str, Any] | None = next(
            (
                r
                for r in _as_list(data.get("CreditNotes"))
                if str(r.get("CreditNoteNumber")) == note.number and r.get("Type") == "ACCRECCREDIT"
            ),
            None,
        )
        if row is not None and str(row.get("Status")) in {"VOIDED", "DELETED"}:
            raise AccountingValidationError(
                f"Credit note {note.number} is already in Xero but is {str(row['Status']).lower()}."
            )
        created = row is None
        if row is None:
            await self._require_currency(conn, note.currency, note.base_currency)
            body: dict[str, Any] = {
                "Type": "ACCRECCREDIT",
                "Contact": {"ContactID": note.contact.external_id},
                "CreditNoteNumber": note.number,
                "Reference": f"{note.applies_to.number or note.number}: {note.reason}"[:255],
                "Date": note.note_date.isoformat(),
                "CurrencyCode": note.currency,
                "LineAmountTypes": self._amount_types(note.tax_inclusive),
                "Status": "AUTHORISED",
                "LineItems": [self._line(x) for x in note.lines],
            }
            if note.exchange_rate is not None and note.currency != note.base_currency:
                body["CurrencyRate"] = xero_rate(note.exchange_rate)
            data = await self._call(
                conn,
                "PUT",
                "/CreditNotes",
                params={"summarizeErrors": "false", **UNIT_DP},
                body={"CreditNotes": [body]},
                idempotency_key=_key(note.idempotency_key, "CN", note.local_id),
            )
            row = _first(data, "CreditNotes")
        note_id = str(row["CreditNoteID"])
        try:
            self._check_total("credit note", row, note.total)
            remaining = Decimal(str(row.get("RemainingCredit", note.total)))
            if remaining > 0:
                await self._call(
                    conn,
                    "PUT",
                    f"/CreditNotes/{note_id}/Allocations",
                    params={"summarizeErrors": "false"},
                    body={
                        "Allocations": [
                            {
                                "Invoice": {"InvoiceID": note.applies_to.external_id},
                                "Amount": min(remaining, note.total),
                                "Date": note.note_date.isoformat(),
                            }
                        ]
                    },
                    idempotency_key=_key("", "ALLOC", note.local_id),
                )
        except (AccountingValidationError, AccountingAuthError) as exc:
            await self._unfinished(
                exc,
                created=created,
                what=f"credit note {note.number}",
                cleanup=lambda: self._set_status(conn, "CreditNotes", note_id, "VOIDED"),
            )
        return ExternalRef(
            ExternalKind.CREDIT_NOTE, note_id, str(row.get("CreditNoteNumber") or note.number)
        )

    # ---------------------------------------------------------------------------------- payment

    async def record_payment(self, conn: ConnectionRef, payment: AccountingPayment) -> ExternalRef:
        if payment.bank_charges > 0 or payment.bank_charges_account_ref:
            # TODO(verify): Xero's payment has no bank-charge field; charges would be a separate
            # spend money entry. Until that is decided, refuse rather than book them wrongly.
            raise AccountingValidationError("Payments with bank charges can't be sent to Xero yet.")
        # Our own unique reference, never the bank's: two payments may share a bank reference.
        reference = f"EXF-{payment.local_id}"
        # TODO(verify): that `where=Reference=="..."` is accepted on GET /Payments.
        found = _as_list(
            (
                await self._call(
                    conn, "GET", "/Payments", params={"where": f'Reference=="{reference}"'}
                )
            ).get("Payments")
        )
        row = next(
            (
                r
                for r in found
                if str(r.get("Reference")) == reference and r.get("Status") != "DELETED"
            ),
            None,
        )
        if row is None:
            await self._require_currency(conn, payment.currency, payment.base_currency)
            body: dict[str, Any] = {
                "Invoice": {"InvoiceID": payment.invoice.external_id},
                "Account": {"Code": payment.deposit_account_ref},
                "Date": payment.paid_on.isoformat(),
                "Amount": payment.amount,
                "Reference": reference,
            }
            if payment.exchange_rate is not None and payment.currency != payment.base_currency:
                body["CurrencyRate"] = xero_rate(payment.exchange_rate)
            data = await self._call(
                conn,
                "PUT",
                "/Payments",
                params={"summarizeErrors": "false"},
                body={"Payments": [body]},
                idempotency_key=_key(payment.idempotency_key, "PAY", payment.local_id),
            )
            row = _first(data, "Payments")
        return ExternalRef(ExternalKind.PAYMENT, str(row["PaymentID"]), reference)

    # ------------------------------------------------------------------------------------- void

    async def void_document(self, conn: ConnectionRef, ref: ExternalRef, reason: str) -> None:
        # Xero's status change takes no reason; it is kept on our side (the sync item's log). A
        # document that is gone, or already void, counts as void.
        if ref.kind in (ExternalKind.INVOICE, ExternalKind.CREDIT_NOTE):
            collection = "Invoices" if ref.kind == ExternalKind.INVOICE else "CreditNotes"
            try:
                current = await self._call(conn, "GET", f"/{collection}/{ref.external_id}")
            except XeroNotFoundError:
                return
            row = _first(current, collection)
            if row.get("Status") == "VOIDED":
                return
            # Xero refuses to void a document that has payments or allocations: take off the ones
            # this adapter made first, and refuse (before touching anything) if others exist.
            if collection == "Invoices":
                await self._release_invoice(conn, ref, row)
            else:
                await self._release_credit_note(conn, ref, row)
            await self._set_status(conn, collection, ref.external_id, "VOIDED")
        elif ref.kind == ExternalKind.PAYMENT:
            try:
                await self._call(
                    conn,
                    "POST",
                    f"/Payments/{ref.external_id}",
                    body={"Payments": [{"PaymentID": ref.external_id, "Status": "DELETED"}]},
                )
            except XeroNotFoundError:
                return  # already deleted: a retried void is done
        else:
            raise AccountingValidationError("A Xero contact cannot be voided.")

    async def _release_invoice(
        self, conn: ConnectionRef, ref: ExternalRef, row: dict[str, Any]
    ) -> None:
        ours: list[str] = []
        for pay in _as_list(row.get("Payments")):
            if pay.get("Status") == "DELETED":
                continue
            if str(pay.get("Reference") or "").startswith("EXF-") and pay.get("PaymentID"):
                ours.append(str(pay["PaymentID"]))
            else:
                raise AccountingValidationError(
                    f"Invoice {ref.number or ref.external_id} has a payment in Xero that EximFlow "
                    "did not record: remove it in Xero, then void the invoice."
                )
        if (
            _as_list(row.get("CreditNotes"))
            or _as_list(row.get("Prepayments"))
            or _as_list(row.get("Overpayments"))
        ):
            raise AccountingValidationError(
                f"Invoice {ref.number or ref.external_id} has credits applied in Xero: void the "
                "credit note (or remove the credit) first, then void the invoice."
            )
        for payment_id in ours:
            await self.void_document(conn, ExternalRef(ExternalKind.PAYMENT, payment_id), "")

    async def _release_credit_note(
        self, conn: ConnectionRef, ref: ExternalRef, row: dict[str, Any]
    ) -> None:
        allocations = [a for a in _as_list(row.get("Allocations")) if not a.get("IsDeleted")]
        # This adapter applies a credit note to exactly one invoice, once.
        if _as_list(row.get("Payments")) or len(allocations) > 1:
            raise AccountingValidationError(
                f"Credit note {ref.number or ref.external_id} is applied or refunded in Xero "
                "beyond what EximFlow did: remove that in Xero, then void the credit note."
            )
        for alloc in allocations:
            await self._call(
                conn,
                "DELETE",
                f"/CreditNotes/{ref.external_id}/Allocations/{alloc['AllocationID']}",
            )

    # ------------------------------------------------------------------------------- mapping lists

    async def list_accounts(self, conn: ConnectionRef) -> list[ExternalAccount]:
        data = await self._call(conn, "GET", "/Accounts", params={"where": 'Status=="ACTIVE"'})
        return [
            ExternalAccount(
                external_id=str(r["Code"]),
                name=str(r.get("Name", "")),
                code=str(r["Code"]),
                type=str(r["Type"]) if r.get("Type") else None,
            )
            for r in _as_list(data.get("Accounts"))
            if r.get("Code") and r.get("Status", "ACTIVE") == "ACTIVE"
        ]

    async def list_tax_rates(self, conn: ConnectionRef) -> list[ExternalTaxRate]:
        data = await self._call(conn, "GET", "/TaxRates")
        return [
            ExternalTaxRate(
                external_id=str(r["TaxType"]),
                name=str(r.get("Name", "")),
                rate=Decimal(str(r["EffectiveRate"]))
                if r.get("EffectiveRate") is not None
                else None,
            )
            for r in _as_list(data.get("TaxRates"))
            if r.get("TaxType") and r.get("Status", "ACTIVE") == "ACTIVE"
        ]

    async def list_items(self, conn: ConnectionRef) -> list[ExternalItem]:
        data = await self._call(conn, "GET", "/Items")
        return [
            ExternalItem(
                external_id=str(r["Code"]), name=str(r.get("Name", "")), code=str(r["Code"])
            )
            for r in _as_list(data.get("Items"))
            if r.get("Code")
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


def _messages(body: dict[str, Any]) -> list[str]:
    """Xero's validation messages: per element when present, else the top-level message."""
    out: list[str] = []
    for element in [body, *_as_list(body.get("Elements"))]:
        for err in _as_list(element.get("ValidationErrors")):
            text = str(err.get("Message") or "").strip()
            if text and text not in out:
                out.append(text)
    if not out and body.get("Message"):
        out.append(str(body["Message"]).strip())
    return out


def _readable(messages: list[str]) -> str:
    text = " ".join(messages)
    # TODO(verify): the wording Xero uses for an organisation without multi-currency.
    if "subscribed to currency" in text.lower():
        return (
            "This Xero organisation does not have that currency enabled. Foreign-currency "
            "documents need multi-currency, which depends on the Xero plan."
        )
    return text


def _first(data: dict[str, Any], key: str) -> dict[str, Any]:
    """The one element of a write answer, or the validation error it carries."""
    rows = _as_list(data.get(key))
    if not rows:
        raise AccountingValidationError(f"Xero returned no {key[:-1].lower()}.")
    row = rows[0]
    problems = _messages(row)
    if problems or str(row.get("StatusAttributeString", "")).upper() == "ERROR":
        raise AccountingValidationError(_readable(problems) or "Xero refused the document.")
    return row


def _check(resp: httpx.Response) -> dict[str, Any]:
    """Map a Xero API answer to its JSON or to one of the port's three errors."""
    status = resp.status_code
    body = _json(resp)
    if status == 429:
        problem = resp.headers.get("x-rate-limit-problem")
        raise XeroUnavailableError(
            f"Xero rate limit reached{' (' + problem + ')' if problem else ''}", _retry_after(resp)
        )
    if status >= 500:
        raise XeroUnavailableError(f"Xero answered {status}", _retry_after(resp))
    if status == 401:
        raise AccountingAuthError("Xero refused our sign-in; reconnect it.")
    if status == 403:
        raise AccountingAuthError("Xero denied access; reconnect it.")
    if status == 404:
        raise XeroNotFoundError(str(body.get("Message") or "Xero has no such record."))
    if status >= 400:
        raise AccountingValidationError(
            _readable(_messages(body)) or f"Xero refused the request ({status})."
        )
    return body
