"""Xero adapter (#336): hermetic, `httpx.MockTransport` with handwritten synthetic fixtures."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.clients.accounting.base import (
    AccountingAddress,
    AccountingAuthError,
    AccountingContact,
    AccountingCreditNote,
    AccountingInvoice,
    AccountingLine,
    AccountingPayment,
    AccountingUnavailableError,
    AccountingValidationError,
    ConnectionRef,
    ExternalKind,
    ExternalRef,
)
from app.clients.accounting.xero import (
    XeroCredentials,
    XeroProvider,
    XeroUnavailableError,
    xero_rate,
)
from app.core.accounting_constants import AccountingProviderKey

FIX = Path(__file__).parent / "fixtures" / "xero"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
TENANT = "e4000000-0000-4000-8000-000000000042"
API = "https://api.xero.com/api.xro/2.0"
INV_ID = "a1000000-0000-4000-8000-000000000001"
CN_ID = "b2000000-0000-4000-8000-000000000001"
PAY_ID = "d3000000-0000-4000-8000-000000000001"
Responder = Callable[[httpx.Request], httpx.Response]


def fx(name: str, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, content=(FIX / f"{name}.json").read_bytes(), headers=headers)


class Xero:
    """A scripted Xero: `routes[(METHOD, path)]` is a response or a list (one per call)."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], list[httpx.Response] | Responder] = {}
        self.requests: list[httpx.Request] = []

    def on(self, method: str, path: str, *responses: httpx.Response) -> None:
        self.routes[(method, path)] = list(responses)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = (
            "/connect/token"
            if "identity.xero.com" in str(request.url)
            else request.url.path.removeprefix("/api.xro/2.0")
        )
        key = (request.method, path)
        route = self.routes.get(key)
        if route is None:
            raise AssertionError(f"unscripted call {key}")
        if callable(route):
            return route(request)
        return route.pop(0) if len(route) > 1 else route[0]

    def calls(self, method: str, path: str) -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.method == method and r.url.path.removeprefix("/api.xro/2.0") == path
        ]


def creds(*, expires_in: int = 1800, token: str = "tok-old") -> XeroCredentials:  # noqa: S107
    return XeroCredentials(
        access_token=token,
        refresh_token="refresh-secret",
        expires_at=NOW + timedelta(seconds=expires_in),
        xero_tenant_id=TENANT,
    )


def conn(c: XeroCredentials | None = None) -> ConnectionRef:
    return ConnectionRef(
        connection_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        provider=AccountingProviderKey.XERO,
        external_org_id=None,
        credentials=(c or creds()).to_blob(),
    )


def provider(x: Xero, **kw: Any) -> XeroProvider:
    return XeroProvider(
        httpx.AsyncClient(transport=httpx.MockTransport(x.handler)),
        client_id="cid",
        client_secret="csecret",
        clock=lambda: NOW,
        **kw,
    )


def line(**kw: Any) -> AccountingLine:
    base: dict[str, Any] = {
        "description": "Freight services",
        "quantity": Decimal(1),
        "unit": "EA",
        "unit_price": Decimal("1180.00"),
        "account_ref": "200",
        "tax_ref": "OUTPUT2",
        "item_ref": "FRT-01",
    }
    return AccountingLine(**{**base, **kw})


CUSTOMER = ExternalRef(ExternalKind.CONTACT, "c0000000-0000-4000-8000-000000000001")
INVOICE_REF = ExternalRef(ExternalKind.INVOICE, INV_ID, "EXP-INV-0098")


def invoice(**kw: Any) -> AccountingInvoice:
    base: dict[str, Any] = {
        "local_id": uuid.uuid4(),
        "number": "EXP-INV-0098",
        "contact": CUSTOMER,
        "issue_date": date(2026, 12, 1),
        "due_date": date(2026, 12, 31),
        "currency": "USD",
        "base_currency": "GBP",
        "exchange_rate": Decimal("0.79"),
        "lines": (line(),),
        "total": Decimal("1180.00"),
    }
    return AccountingInvoice(**{**base, **kw})


def invoice_routes(x: Xero, *, existing: bool, currencies: str = "currencies_multi") -> None:
    x.on("GET", "/Currencies", fx(currencies))
    x.on("GET", "/Invoices", fx("invoice_found" if existing else "invoices_empty"))
    x.on("PUT", "/Invoices", fx("invoice_created"))


async def test_ac1_requests_match_docs() -> None:
    x = Xero()
    invoice_routes(x, existing=False)
    inv = invoice()
    ref = await provider(x).create_invoice(conn(), inv)
    assert ref == ExternalRef(ExternalKind.INVOICE, INV_ID, "EXP-INV-0098")
    put = x.calls("PUT", "/Invoices")[0]
    assert str(put.url).startswith(f"{API}/Invoices?")
    assert put.headers["authorization"] == "Bearer tok-old"
    assert put.headers["xero-tenant-id"] == TENANT
    assert put.headers["content-type"] == "application/json"
    assert put.headers["idempotency-key"] == f"EXF-INV-{inv.local_id}"
    assert put.url.params["summarizeErrors"] == "false"
    lookup = x.calls("GET", "/Invoices")[0]
    assert lookup.url.params["InvoiceNumbers"] == "EXP-INV-0098"
    assert lookup.headers["xero-tenant-id"] == TENANT


async def test_ac2_invoice_and_retry() -> None:
    x = Xero()
    invoice_routes(x, existing=False)
    await provider(x).create_invoice(conn(), invoice())
    sent = json.loads(x.calls("PUT", "/Invoices")[0].content)["Invoices"][0]
    assert sent["Type"] == "ACCREC"
    assert sent["Contact"] == {"ContactID": CUSTOMER.external_id}
    assert sent["InvoiceNumber"] == sent["Reference"] == "EXP-INV-0098"
    assert sent["CurrencyCode"] == "USD"
    # Xero's rate is foreign per 1 base: 1 / 0.79
    assert sent["CurrencyRate"] == pytest.approx(1.265823)
    assert sent["LineAmountTypes"] == "Inclusive"
    assert sent["Status"] == "AUTHORISED"
    assert sent["Date"] == "2026-12-01"
    assert sent["DueDate"] == "2026-12-31"
    assert sent["LineItems"] == [
        {
            "Description": "Freight services",
            "Quantity": 1.0,
            "UnitAmount": 1180.0,
            "AccountCode": "200",
            "TaxType": "OUTPUT2",
            "ItemCode": "FRT-01",
        }
    ]
    # retry: found by number, no second create
    x2 = Xero()
    invoice_routes(x2, existing=True)
    ref = await provider(x2).create_invoice(conn(), invoice())
    assert ref.external_id == INV_ID
    assert x2.calls("PUT", "/Invoices") == []
    # a caller's own key is used, capped at 128 characters
    x3 = Xero()
    invoice_routes(x3, existing=False)
    await provider(x3).create_invoice(conn(), invoice(idempotency_key="k" * 200))
    assert x3.calls("PUT", "/Invoices")[0].headers["idempotency-key"] == "k" * 128


async def test_invoice_in_base_currency_sends_no_rate() -> None:
    x = Xero()
    invoice_routes(x, existing=False)
    await provider(x).create_invoice(
        conn(), invoice(currency="GBP", exchange_rate=None, base_currency="GBP")
    )
    sent = json.loads(x.calls("PUT", "/Invoices")[0].content)["Invoices"][0]
    assert "CurrencyRate" not in sent
    assert x.calls("GET", "/Currencies") == []


async def test_invoice_total_mismatch_voids_what_we_made() -> None:
    x = Xero()
    x.on("GET", "/Currencies", fx("currencies_multi"))
    x.on("GET", "/Invoices", fx("invoices_empty"))
    x.on("PUT", "/Invoices", fx("invoice_wrong_total"))
    x.on("POST", f"/Invoices/{INV_ID}", fx("invoice_voided"))
    with pytest.raises(AccountingValidationError, match="not 1180"):
        await provider(x).create_invoice(conn(), invoice())
    void = json.loads(x.calls("POST", f"/Invoices/{INV_ID}")[0].content)
    assert void["Invoices"][0]["Status"] == "VOIDED"


async def test_ac3_single_currency_org() -> None:
    x = Xero()
    invoice_routes(x, existing=False, currencies="currencies_base_only")
    with pytest.raises(AccountingValidationError) as err:
        await provider(x).create_invoice(conn(), invoice())
    assert "USD is not enabled in Xero" in str(err.value)
    assert "multi-currency" in str(err.value)
    assert x.calls("PUT", "/Invoices") == []
    # and when Xero itself refuses, its message is made readable
    x2 = Xero()
    invoice_routes(x2, existing=False)
    x2.on("PUT", "/Invoices", fx("error_validation", 400))
    with pytest.raises(AccountingValidationError, match="does not have that currency enabled"):
        await provider(x2).create_invoice(conn(), invoice())


async def test_ac4_error_mapping() -> None:
    x = Xero()
    invoice_routes(x, existing=False)
    x.on("PUT", "/Invoices", fx("error_validation_plain", 400))
    with pytest.raises(AccountingValidationError, match="Due date must be on or after"):
        await provider(x).create_invoice(conn(), invoice())
    # per-element error inside a 200 (summarizeErrors=false)
    x.on("PUT", "/Invoices", fx("invoice_validation_element"))
    with pytest.raises(AccountingValidationError, match="Account code '999'"):
        await provider(x).create_invoice(conn(), invoice())
    # 429 with Retry-After
    x.on(
        "PUT",
        "/Invoices",
        fx("error_rate_limit", 429, {"Retry-After": "37", "X-Rate-Limit-Problem": "minute"}),
    )
    with pytest.raises(XeroUnavailableError) as limited:
        await provider(x).create_invoice(conn(), invoice())
    assert limited.value.retry_after_s == 37
    assert "minute" in str(limited.value)
    assert isinstance(limited.value, AccountingUnavailableError)
    # 5xx, with no header, gets the default wait
    x.on("PUT", "/Invoices", httpx.Response(503, json={}))
    with pytest.raises(XeroUnavailableError) as down:
        await provider(x).create_invoice(conn(), invoice())
    assert down.value.retry_after_s == 60
    # 403 is an auth problem
    x.on("PUT", "/Invoices", httpx.Response(403, json={}))
    with pytest.raises(AccountingAuthError):
        await provider(x).create_invoice(conn(), invoice())

    # network failure
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    x.on("PUT", "/Invoices")
    x.routes[("PUT", "/Invoices")] = boom
    with pytest.raises(AccountingUnavailableError):
        await provider(x).create_invoice(conn(), invoice())


async def test_ac4_401_refreshes_once_then_auth_error() -> None:
    x = Xero()
    x.on("GET", "/Accounts", httpx.Response(401, json={}))
    x.on("POST", "/connect/token", fx("token"))
    with pytest.raises(AccountingAuthError, match="reconnect"):
        await provider(x).list_accounts(conn())
    assert len(x.calls("GET", "/Accounts")) == 2
    assert len(x.requests) == 3  # call, refresh, retry; no third try
    # 401 then success after the refresh
    x2 = Xero()
    x2.on("GET", "/Accounts", httpx.Response(401, json={}), fx("accounts"))
    x2.on("POST", "/connect/token", fx("token"))
    assert len(await provider(x2).list_accounts(conn())) == 2
    assert x2.calls("GET", "/Accounts")[1].headers["authorization"] == "Bearer synthetic-access-new"
    # a refused refresh token is an auth error
    x3 = Xero()
    x3.on("GET", "/Accounts", httpx.Response(401, json={}))
    x3.on("POST", "/connect/token", fx("token_invalid", 400))
    with pytest.raises(AccountingAuthError, match="invalid_grant"):
        await provider(x3).list_accounts(conn())
    # the sign-in server being down is retryable
    x4 = Xero()
    x4.on("POST", "/connect/token", httpx.Response(503, json={}, headers={"Retry-After": "5"}))
    with pytest.raises(XeroUnavailableError) as down:
        await provider(x4).list_accounts(conn(creds(expires_in=-10)))
    assert down.value.retry_after_s == 5


async def test_ac5_rotating_refresh() -> None:
    x = Xero()
    x.on("POST", "/connect/token", fx("token"))
    x.on("GET", "/Accounts", fx("accounts"))
    saved: list[tuple[ConnectionRef, str]] = []

    async def persist(c: ConnectionRef, blob: str) -> None:
        saved.append((c, blob))

    p = provider(x, on_credentials_refreshed=persist)
    c = conn(creds(expires_in=30))  # inside the refresh skew: refresh before the call
    await p.list_accounts(c)
    await p.list_accounts(c)
    assert len(x.calls("POST", "/connect/token")) == 1  # the new token is reused
    assert len(saved) == 1
    new = XeroCredentials.from_blob(saved[0][1])
    assert new.refresh_token == "synthetic-refresh-new"  # the rotated one, not the old
    assert new.access_token == "synthetic-access-new"
    assert new.xero_tenant_id == TENANT
    assert new.expires_at == NOW + timedelta(seconds=1800)
    token_call = x.calls("POST", "/connect/token")[0]
    assert token_call.headers["authorization"].startswith("Basic ")
    form = token_call.content.decode()
    assert "grant_type=refresh_token" in form
    assert "refresh_token=refresh-secret" in form
    assert x.calls("GET", "/Accounts")[0].headers["authorization"] == (
        "Bearer synthetic-access-new"
    )
    # a second refresh uses the rotated refresh token
    x.on("POST", "/connect/token", fx("token"))
    later = XeroProvider(
        httpx.AsyncClient(transport=httpx.MockTransport(x.handler)),
        client_id="cid",
        client_secret="csecret",
        clock=lambda: NOW + timedelta(hours=1),
        on_credentials_refreshed=persist,
    )
    await later.list_accounts(
        ConnectionRef(c.connection_id, c.tenant_id, c.provider, None, credentials=saved[0][1])
    )
    assert (
        "refresh_token=synthetic-refresh-new"
        in x.calls("POST", "/connect/token")[1].content.decode()
    )
    assert len(saved) == 2


def test_credentials_hide_secrets() -> None:
    text = repr(creds())
    assert "tok-old" not in text
    assert "refresh-secret" not in text
    with pytest.raises(AccountingAuthError):
        XeroCredentials.from_blob("not json")
    with pytest.raises(AccountingAuthError):
        XeroCredentials.from_blob(None)


async def test_missing_tenant_is_an_auth_error() -> None:
    no_tenant = XeroCredentials("a", "r", NOW + timedelta(hours=1), None)
    with pytest.raises(AccountingAuthError, match="organisation"):
        await provider(Xero()).list_accounts(conn(no_tenant))


async def test_tenant_falls_back_to_connection_org_id() -> None:
    x = Xero()
    x.on("GET", "/Accounts", fx("accounts"))
    no_tenant = XeroCredentials("a", "r", NOW + timedelta(hours=1), None)
    c = ConnectionRef(
        uuid.uuid4(), uuid.uuid4(), AccountingProviderKey.XERO, "conn-org", no_tenant.to_blob()
    )
    await provider(x).list_accounts(c)
    assert x.calls("GET", "/Accounts")[0].headers["xero-tenant-id"] == "conn-org"


def test_rate_refused_when_xero_cannot_hold_it() -> None:
    # 24,567 VND per unit: 1/24567 = 0.0000407 -> 0.000041 at 6 decimals, a 0.7% drift
    with pytest.raises(AccountingValidationError, match=r"0\.01%"):
        xero_rate(Decimal("24567"))
    assert xero_rate(Decimal("0.5")) == Decimal("2.000000")


async def test_invoice_with_unrepresentable_rate_is_refused_before_any_write() -> None:
    x = Xero()
    invoice_routes(x, existing=False)
    with pytest.raises(AccountingValidationError, match="Enter this document in Xero by hand"):
        await provider(x).create_invoice(conn(), invoice(exchange_rate=Decimal("24567")))
    assert x.calls("PUT", "/Invoices") == []


async def test_four_decimal_unit_price_keeps_precision_and_total() -> None:
    x = Xero()
    x.on("GET", "/Currencies", fx("currencies_multi"))
    x.on("GET", "/Invoices", fx("invoices_empty"))
    x.on(
        "PUT",
        "/Invoices",
        httpx.Response(
            200,
            content=(
                b'{"Invoices":[{"InvoiceID":"a1000000-0000-4000-8000-000000000001",'
                b'"InvoiceNumber":"EXP-INV-0098","Type":"ACCREC","Status":"AUTHORISED",'
                b'"Total":37.0368,"StatusAttributeString":"OK"}]}'
            ),
        ),
    )
    inv = invoice(
        lines=(line(quantity=Decimal(3), unit_price=Decimal("12.3456")),),
        total=Decimal("37.04"),
    )
    ref = await provider(x).create_invoice(conn(), inv)
    assert ref.external_id == INV_ID  # not voided as a total mismatch
    put = x.calls("PUT", "/Invoices")[0]
    assert put.url.params["unitdp"] == "4"
    assert b'"UnitAmount":12.3456' in put.content
    assert x.calls("POST", f"/Invoices/{INV_ID}") == []
    assert x.calls("GET", "/Invoices")[0].url.params["unitdp"] == "4"


async def test_credit_note_calls_ask_for_four_decimals() -> None:
    x = Xero()
    x.on("GET", "/CreditNotes", fx("creditnotes_empty"))
    x.on("PUT", "/CreditNotes", fx("creditnote_created"))
    x.on("PUT", f"/CreditNotes/{CN_ID}/Allocations", fx("allocation_created"))
    await provider(x).create_credit_note(conn(), credit_note())
    assert x.calls("PUT", "/CreditNotes")[0].url.params["unitdp"] == "4"
    assert x.calls("GET", "/CreditNotes")[0].url.params["unitdp"] == "4"


def test_rate_direction() -> None:
    assert xero_rate(Decimal("0.79")) == Decimal("1.265823")
    assert xero_rate(Decimal("83.12")) == Decimal("0.012031")
    with pytest.raises(AccountingValidationError):
        xero_rate(Decimal(0))


# ---------------------------------------------------------------------------- one test per method


async def test_upsert_contact_creates() -> None:
    x = Xero()
    x.on("GET", "/Currencies", fx("currencies_multi"))
    x.on("GET", "/Contacts", fx("contacts_empty"))
    x.on("PUT", "/Contacts", fx("contact_created"))
    local = uuid.uuid4()
    ref = await provider(x).upsert_contact(
        conn(),
        AccountingContact(
            local_id=local,
            name="Synthetic Buyer Inc",
            display_name=None,
            country="US",
            currency="USD",
            email="ap@buyer.example",
            address=AccountingAddress(("1 Main St", "Suite 2"), "Austin", "TX", "73301", "US"),
            tax_ids=(("EIN", "00-0000000"),),
        ),
    )
    assert ref == ExternalRef(ExternalKind.CONTACT, CUSTOMER.external_id)
    assert x.calls("GET", "/Contacts")[0].url.params["where"] == f'ContactNumber=="{local}"'
    sent = json.loads(x.calls("PUT", "/Contacts")[0].content)["Contacts"][0]
    assert sent["Name"] == "Synthetic Buyer Inc"
    assert sent["ContactNumber"] == str(local)
    assert sent["IsCustomer"] is True
    assert sent["TaxNumber"] == "00-0000000"
    assert sent["DefaultCurrency"] == "USD"
    assert sent["EmailAddress"] == "ap@buyer.example"
    assert sent["Addresses"][0]["AddressLine2"] == "Suite 2"
    assert sent["Addresses"][0]["Country"] == "US"


async def test_upsert_contact_retry_and_update() -> None:
    contact = AccountingContact(
        local_id=uuid.uuid4(),
        name="Synthetic Buyer Inc",
        display_name="Buyer",
        country="US",
        currency=None,
        email=None,
        address=None,
    )
    x = Xero()
    x.on("GET", "/Contacts", fx("contacts_found"))
    x.on("POST", f"/Contacts/{CUSTOMER.external_id}", fx("contact_created"))
    ref = await provider(x).upsert_contact(conn(), contact)
    assert ref.external_id == CUSTOMER.external_id
    assert x.calls("PUT", "/Contacts") == []
    # an update goes straight to the existing id
    x2 = Xero()
    x2.on("POST", f"/Contacts/{CUSTOMER.external_id}", fx("contact_created"))
    updated = AccountingContact(**{**contact.__dict__, "existing": CUSTOMER})
    ref2 = await provider(x2).upsert_contact(conn(), updated)
    assert ref2.external_id == CUSTOMER.external_id
    assert (
        json.loads(x2.calls("POST", f"/Contacts/{CUSTOMER.external_id}")[0].content)["Contacts"][0][
            "Name"
        ]
        == "Buyer"
    )


def credit_note(**kw: Any) -> AccountingCreditNote:
    base: dict[str, Any] = {
        "local_id": uuid.uuid4(),
        "number": "EXP-CN-0007",
        "contact": CUSTOMER,
        "note_date": date(2026, 12, 5),
        "currency": "GBP",
        "base_currency": "GBP",
        "exchange_rate": None,
        "lines": (line(unit_price=Decimal("118.00")),),
        "total": Decimal("118.00"),
        "applies_to": INVOICE_REF,
        "reason": "Short shipment",
    }
    return AccountingCreditNote(**{**base, **kw})


async def test_create_credit_note_and_allocate() -> None:
    x = Xero()
    x.on("GET", "/CreditNotes", fx("creditnotes_empty"))
    x.on("PUT", "/CreditNotes", fx("creditnote_created"))
    x.on("PUT", f"/CreditNotes/{CN_ID}/Allocations", fx("allocation_created"))
    ref = await provider(x).create_credit_note(conn(), credit_note())
    assert ref == ExternalRef(ExternalKind.CREDIT_NOTE, CN_ID, "EXP-CN-0007")
    sent = json.loads(x.calls("PUT", "/CreditNotes")[0].content)["CreditNotes"][0]
    assert sent["Type"] == "ACCRECCREDIT"
    assert sent["CreditNoteNumber"] == "EXP-CN-0007"
    assert sent["Reference"] == "EXP-INV-0098: Short shipment"
    assert sent["Status"] == "AUTHORISED"
    alloc = json.loads(x.calls("PUT", f"/CreditNotes/{CN_ID}/Allocations")[0].content)
    assert alloc["Allocations"] == [
        {"Invoice": {"InvoiceID": INV_ID}, "Amount": 118.0, "Date": "2026-12-05"}
    ]
    assert x.calls("PUT", "/CreditNotes")[0].headers["idempotency-key"].startswith("EXF-CN-")


async def test_credit_note_retry_does_not_duplicate_or_reallocate() -> None:
    x = Xero()
    x.on("GET", "/CreditNotes", fx("creditnote_applied"))
    ref = await provider(x).create_credit_note(conn(), credit_note())
    assert ref.external_id == CN_ID
    assert x.calls("PUT", "/CreditNotes") == []
    assert x.calls("PUT", f"/CreditNotes/{CN_ID}/Allocations") == []


async def test_credit_note_allocation_failure_voids_new_note() -> None:
    x = Xero()
    x.on("GET", "/CreditNotes", fx("creditnotes_empty"))
    x.on("PUT", "/CreditNotes", fx("creditnote_created"))
    x.on("PUT", f"/CreditNotes/{CN_ID}/Allocations", fx("error_validation_plain", 400))
    x.on("POST", f"/CreditNotes/{CN_ID}", fx("creditnote_get"))
    with pytest.raises(AccountingValidationError, match="Due date"):
        await provider(x).create_credit_note(conn(), credit_note())
    assert (
        json.loads(x.calls("POST", f"/CreditNotes/{CN_ID}")[0].content)["CreditNotes"][0]["Status"]
        == "VOIDED"
    )


async def test_record_payment() -> None:
    x = Xero()
    x.on("GET", "/Payments", fx("payments_empty"))
    x.on("GET", "/Currencies", fx("currencies_multi"))
    x.on("PUT", "/Payments", fx("payment_created"))
    pay = AccountingPayment(
        local_id=uuid.uuid4(),
        invoice=INVOICE_REF,
        paid_on=date(2026, 12, 9),
        currency="USD",
        base_currency="GBP",
        exchange_rate=Decimal("0.79"),
        amount=Decimal("1180.00"),
        deposit_account_ref="090",
    )
    ref = await provider(x).record_payment(conn(), pay)
    assert ref == ExternalRef(ExternalKind.PAYMENT, PAY_ID, f"EXF-{pay.local_id}")
    sent = json.loads(x.calls("PUT", "/Payments")[0].content)["Payments"][0]
    assert sent == {
        "Invoice": {"InvoiceID": INV_ID},
        "Account": {"Code": "090"},
        "Date": "2026-12-09",
        "Amount": 1180.0,
        "Reference": f"EXF-{pay.local_id}",
        "CurrencyRate": pytest.approx(1.265823),
    }
    assert x.calls("PUT", "/Payments")[0].headers["idempotency-key"] == f"EXF-PAY-{pay.local_id}"
    # retry: found by our reference
    x2 = Xero()
    x2.on(
        "GET",
        "/Payments",
        httpx.Response(
            200,
            json={
                "Payments": [
                    {
                        "PaymentID": PAY_ID,
                        "Reference": f"EXF-{pay.local_id}",
                        "Status": "AUTHORISED",
                    }
                ]
            },
        ),
    )
    ref2 = await provider(x2).record_payment(conn(), pay)
    assert ref2.external_id == PAY_ID
    assert x2.calls("PUT", "/Payments") == []


async def test_payment_with_bank_charges_is_refused() -> None:
    pay = AccountingPayment(
        local_id=uuid.uuid4(),
        invoice=INVOICE_REF,
        paid_on=date(2026, 12, 9),
        currency="GBP",
        base_currency="GBP",
        exchange_rate=None,
        amount=Decimal("100"),
        deposit_account_ref="090",
        bank_charges=Decimal("5"),
        bank_charges_account_ref="404",
    )
    with pytest.raises(AccountingValidationError, match="bank charges"):
        await provider(Xero()).record_payment(conn(), pay)


async def test_void_invoice_credit_note_and_payment() -> None:
    x = Xero()
    x.on("GET", f"/Invoices/{INV_ID}", fx("invoice_authorised"))
    x.on("POST", f"/Invoices/{INV_ID}", fx("invoice_voided"))
    await provider(x).void_document(conn(), INVOICE_REF, "cancelled")
    body = json.loads(x.calls("POST", f"/Invoices/{INV_ID}")[0].content)
    assert body == {"Invoices": [{"InvoiceID": INV_ID, "Status": "VOIDED"}]}

    x.on("GET", f"/CreditNotes/{CN_ID}", fx("creditnote_get"))
    x.on("POST", f"/CreditNotes/{CN_ID}", fx("creditnote_get"))
    await provider(x).void_document(conn(), ExternalRef(ExternalKind.CREDIT_NOTE, CN_ID), "x")
    assert (
        json.loads(x.calls("POST", f"/CreditNotes/{CN_ID}")[0].content)["CreditNotes"][0]["Status"]
        == "VOIDED"
    )

    x.on("POST", f"/Payments/{PAY_ID}", fx("payment_deleted"))
    await provider(x).void_document(conn(), ExternalRef(ExternalKind.PAYMENT, PAY_ID), "x")
    assert json.loads(x.calls("POST", f"/Payments/{PAY_ID}")[0].content)["Payments"][0] == {
        "PaymentID": PAY_ID,
        "Status": "DELETED",
    }

    with pytest.raises(AccountingValidationError):
        await provider(x).void_document(conn(), CUSTOMER, "x")


async def test_void_is_idempotent() -> None:
    x = Xero()
    x.on("GET", f"/Invoices/{INV_ID}", fx("invoice_voided"))
    await provider(x).void_document(conn(), INVOICE_REF, "again")
    assert x.calls("POST", f"/Invoices/{INV_ID}") == []
    x.on("GET", f"/CreditNotes/{CN_ID}", httpx.Response(404, json={"Message": "gone"}))
    await provider(x).void_document(conn(), ExternalRef(ExternalKind.CREDIT_NOTE, CN_ID), "x")
    x.on("POST", f"/Payments/{PAY_ID}", httpx.Response(404, json={}))
    await provider(x).void_document(conn(), ExternalRef(ExternalKind.PAYMENT, PAY_ID), "x")


async def test_list_accounts_uses_codes() -> None:
    x = Xero()
    x.on("GET", "/Accounts", fx("accounts"))
    rows = await provider(x).list_accounts(conn())
    assert [(r.external_id, r.code, r.name, r.type) for r in rows] == [
        ("200", "200", "Sales", "REVENUE"),
        ("090", "090", "Business Bank Account", "BANK"),
    ]
    assert x.calls("GET", "/Accounts")[0].url.params["where"] == 'Status=="ACTIVE"'


async def test_list_tax_rates_uses_tax_types() -> None:
    x = Xero()
    x.on("GET", "/TaxRates", fx("taxrates"))
    rows = await provider(x).list_tax_rates(conn())
    assert [(r.external_id, r.rate) for r in rows] == [
        ("OUTPUT2", Decimal("20.0")),
        ("ZERORATEDOUTPUT", Decimal(0)),
    ]


async def test_list_items_uses_codes() -> None:
    x = Xero()
    x.on("GET", "/Items", fx("items"))
    rows = await provider(x).list_items(conn())
    assert [(r.external_id, r.name) for r in rows] == [("FRT-01", "Freight services")]


def test_factory_builds_xero_and_needs_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import SecretStr

    from app.clients.accounting.factory import build_accounting_provider
    from app.core.config import Settings
    from app.core.exceptions import ConfigError

    live = Settings(accounting_provider_mode="live")
    with pytest.raises(ConfigError, match="XERO_CLIENT_ID"):
        build_accounting_provider(live, AccountingProviderKey.XERO)
    configured = Settings(
        accounting_provider_mode="live",
        xero_client_id="cid",
        xero_client_secret=SecretStr("sec"),
    )
    built = build_accounting_provider(configured, AccountingProviderKey.XERO)
    assert isinstance(built, XeroProvider)
    assert built.name is AccountingProviderKey.XERO


async def test_void_invoice_removes_our_payments_first() -> None:
    x = Xero()
    x.on("GET", f"/Invoices/{INV_ID}", fx("invoice_with_our_payment"))
    x.on("POST", f"/Payments/{PAY_ID}", fx("payment_deleted"))
    x.on("POST", f"/Invoices/{INV_ID}", fx("invoice_voided"))
    await provider(x).void_document(conn(), INVOICE_REF, "cancelled")
    order = [(r.method, r.url.path.removeprefix("/api.xro/2.0")) for r in x.requests]
    assert order == [
        ("GET", f"/Invoices/{INV_ID}"),
        ("POST", f"/Payments/{PAY_ID}"),
        ("POST", f"/Invoices/{INV_ID}"),
    ]


async def test_void_invoice_refuses_foreign_payments_and_credits_without_touching_xero() -> None:
    x = Xero()
    x.on("GET", f"/Invoices/{INV_ID}", fx("invoice_with_foreign_payment"))
    with pytest.raises(AccountingValidationError, match="did not record"):
        await provider(x).void_document(conn(), INVOICE_REF, "x")
    x.on("GET", f"/Invoices/{INV_ID}", fx("invoice_with_credit"))
    with pytest.raises(AccountingValidationError, match="credits applied"):
        await provider(x).void_document(conn(), INVOICE_REF, "x")
    assert [r.method for r in x.requests] == ["GET", "GET"]  # nothing deleted, nothing voided


async def test_void_credit_note_removes_its_allocation_first() -> None:
    ref = ExternalRef(ExternalKind.CREDIT_NOTE, CN_ID)
    alloc = f"/CreditNotes/{CN_ID}/Allocations/f5000000-0000-4000-8000-000000000001"
    x = Xero()
    x.on("GET", f"/CreditNotes/{CN_ID}", fx("creditnote_allocated"))
    x.on("DELETE", alloc, fx("allocation_deleted"))
    x.on("POST", f"/CreditNotes/{CN_ID}", fx("creditnote_get"))
    await provider(x).void_document(conn(), ref, "x")
    order = [(r.method, r.url.path.removeprefix("/api.xro/2.0")) for r in x.requests]
    assert order == [
        ("GET", f"/CreditNotes/{CN_ID}"),
        ("DELETE", alloc),
        ("POST", f"/CreditNotes/{CN_ID}"),
    ]
    # more allocations than we ever make: refuse, change nothing
    x2 = Xero()
    x2.on("GET", f"/CreditNotes/{CN_ID}", fx("creditnote_two_allocations"))
    with pytest.raises(AccountingValidationError, match="beyond what EximFlow did"):
        await provider(x2).void_document(conn(), ref, "x")
    assert [r.method for r in x2.requests] == ["GET"]


def buyer() -> AccountingContact:
    return AccountingContact(
        local_id=uuid.uuid4(),
        name="Synthetic Buyer Inc",
        display_name=None,
        country="US",
        currency=None,
        email=None,
        address=None,
    )


async def test_duplicate_contact_name_reuses_an_unlinked_contact() -> None:
    x = Xero()
    x.on("GET", "/Contacts", fx("contacts_empty"), fx("contacts_same_name_unlinked"))
    x.on("PUT", "/Contacts", fx("error_duplicate_contact", 400))
    ref = await provider(x).upsert_contact(conn(), buyer())
    assert ref.external_id == "c0000000-0000-4000-8000-000000000002"
    assert x.calls("GET", "/Contacts")[1].url.params["where"] == 'Name=="Synthetic Buyer Inc"'


async def test_duplicate_contact_name_of_another_customer_is_refused() -> None:
    x = Xero()
    x.on("GET", "/Contacts", fx("contacts_empty"), fx("contacts_same_name_other_customer"))
    x.on("PUT", "/Contacts", fx("error_duplicate_contact", 400))
    with pytest.raises(AccountingValidationError, match="another customer"):
        await provider(x).upsert_contact(conn(), buyer())


async def test_other_contact_errors_are_not_swallowed() -> None:
    x = Xero()
    x.on("GET", "/Contacts", fx("contacts_empty"))
    x.on("PUT", "/Contacts", fx("error_validation_plain", 400))
    with pytest.raises(AccountingValidationError, match="Due date"):
        await provider(x).upsert_contact(conn(), buyer())
