"""QuickBooks Online adapter (#337): hermetic, `httpx.MockTransport` with synthetic fixtures."""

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
from app.clients.accounting.quickbooks import (
    QuickBooksCredentials,
    QuickBooksProvider,
    QuickBooksUnavailableError,
)
from app.core.accounting_constants import AccountingProviderKey

FIX = Path(__file__).parent / "fixtures" / "quickbooks"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
REALM = "9130000000001"
SANDBOX = "https://sandbox-quickbooks.api.intuit.com"
PROD = "https://quickbooks.api.intuit.com"
Responder = Callable[[httpx.Request], httpx.Response]


def fx(name: str, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, content=(FIX / f"{name}.json").read_bytes(), headers=headers)


class Intuit:
    """A scripted Intuit: `routes[(METHOD, key)]`, key = path after the realm, or `token`;
    `GET /query` is keyed `query:<Entity>`."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], list[httpx.Response] | Responder] = {}
        self.requests: list[httpx.Request] = []

    def on(self, method: str, key: str, *responses: httpx.Response) -> None:
        self.routes[(method, key)] = list(responses)

    @staticmethod
    def key(request: httpx.Request) -> str:
        if "oauth.platform" in request.url.host:
            return "token"
        path = request.url.path.removeprefix(f"/v3/company/{REALM}")
        if path == "/query":
            sql = request.url.params["query"]
            return "query:" + sql.split("from ")[1].split(" ")[0]
        return path

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, self.key(request))
        route = self.routes.get(key)
        if route is None:
            raise AssertionError(f"unscripted call {key}")
        if callable(route):
            return route(request)
        return route.pop(0) if len(route) > 1 else route[0]

    def calls(self, method: str, key: str) -> list[httpx.Request]:
        return [r for r in self.requests if (r.method, self.key(r)) == (method, key)]


def creds(
    env: str = "sandbox",
    *,
    expires_in: int = 3600,
    token: str = "tok-old",  # noqa: S107
) -> QuickBooksCredentials:
    return QuickBooksCredentials(
        realm_id=REALM,
        environment=env,
        access_token=token,
        refresh_token="refresh-secret",
        expires_at=NOW + timedelta(seconds=expires_in),
    )


def conn(c: QuickBooksCredentials | None = None) -> ConnectionRef:
    return ConnectionRef(
        connection_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        provider=AccountingProviderKey.QUICKBOOKS,
        external_org_id=REALM,
        credentials=(c or creds()).to_blob(),
    )


def provider(q: Intuit, **kw: Any) -> QuickBooksProvider:
    return QuickBooksProvider(
        httpx.AsyncClient(transport=httpx.MockTransport(q.handler)),
        client_id="cid",
        client_secret="csecret",
        clock=lambda: NOW,
        **kw,
    )


def company(q: Intuit, country: str = "gb", prefs: str = "prefs_multi") -> None:
    q.on("GET", f"/companyinfo/{REALM}", fx(f"companyinfo_{country}"))
    q.on("GET", "/preferences", fx(prefs))


def line(**kw: Any) -> AccountingLine:
    base: dict[str, Any] = {
        "description": "Freight services",
        "quantity": Decimal(1),
        "unit": "EA",
        "unit_price": Decimal("1180.00"),
        "account_ref": "35",
        "tax_ref": "5",
        "item_ref": "11",
    }
    return AccountingLine(**{**base, **kw})


CUSTOMER = ExternalRef(ExternalKind.CONTACT, "58")


def invoice(**kw: Any) -> AccountingInvoice:
    base: dict[str, Any] = {
        "local_id": uuid.UUID(int=7),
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


def body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content)  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------------------- AC1, AC2


async def test_ac1_requests_match_docs() -> None:
    q = Intuit()
    company(q)
    q.on("GET", "/query", fx("query_empty"))
    q.routes[("GET", "query:Invoice")] = [fx("query_empty")]
    q.on("POST", "/invoice", fx("invoice_created"))
    ref = await provider(q).create_invoice(conn(), invoice())
    assert ref == ExternalRef(ExternalKind.INVOICE, "146", "EXP-INV-0098")
    post = q.calls("POST", "/invoice")[0]
    assert post.url.host == "sandbox-quickbooks.api.intuit.com"
    assert post.url.path == f"/v3/company/{REALM}/invoice"
    assert post.url.params["minorversion"] == "75"
    assert post.headers["authorization"] == "Bearer tok-old"
    assert post.headers["content-type"] == "application/json"
    sql = q.calls("GET", "query:Invoice")[0].url.params["query"]
    assert "DocNumber = 'EXP-INV-0098'" in sql


async def test_ac2_invoice_and_retry() -> None:
    q = Intuit()
    company(q)
    q.on("GET", "query:Invoice", fx("query_empty"))
    q.on("POST", "/invoice", fx("invoice_created"))
    inv = invoice(idempotency_key="outbox-1")
    await provider(q).create_invoice(conn(), inv)
    sent = body(q.calls("POST", "/invoice")[0])
    assert sent["DocNumber"] == "EXP-INV-0098"
    assert sent["CurrencyRef"] == {"value": "USD"}
    assert sent["ExchangeRate"] == 0.79
    assert sent["CustomerRef"] == {"value": "58"}
    assert sent["GlobalTaxCalculation"] == "TaxInclusive"
    detail = sent["Line"][0]["SalesItemLineDetail"]
    assert detail["ItemRef"] == {"value": "11"}
    assert detail["TaxCodeRef"] == {"value": "5"}
    assert sent["Line"][0]["Amount"] == 1180.0
    rid = q.calls("POST", "/invoice")[0].url.params["requestid"]
    assert len(rid) <= 50
    # the retry (the invoice is now there) is found by number: nothing is posted again
    q.routes[("GET", "query:Invoice")] = [fx("invoice_found")]
    again = await provider(q).create_invoice(conn(), inv)
    assert again.external_id == "146"
    assert len(q.calls("POST", "/invoice")) == 1
    # and a retry that does not find it repeats the same request id
    q2 = Intuit()
    company(q2)
    q2.on("GET", "query:Invoice", fx("query_empty"))
    q2.on("POST", "/invoice", fx("invoice_created"))
    await provider(q2).create_invoice(conn(), inv)
    assert q2.calls("POST", "/invoice")[0].url.params["requestid"] == rid


async def test_create_invoice_wrong_total_is_removed() -> None:
    q = Intuit()
    company(q)
    q.on("GET", "query:Invoice", fx("query_empty"))
    q.on("POST", "/invoice", fx("invoice_wrong_total"))
    with pytest.raises(AccountingValidationError, match="total 1200"):
        await provider(q).create_invoice(conn(), invoice())
    deleted = q.calls("POST", "/invoice")[1]
    assert deleted.url.params["operation"] == "delete"
    assert body(deleted) == {"Id": "147", "SyncToken": "0"}


# ------------------------------------------------------------------------------------------- AC3


async def test_ac3_validation_cases() -> None:
    q = Intuit()
    company(q, prefs="prefs_single")
    q.on("GET", "query:Invoice", fx("query_empty"))
    with pytest.raises(AccountingValidationError, match="Multicurrency"):
        await provider(q).create_invoice(conn(), invoice())
    assert not q.calls("POST", "/invoice")
    # home currency needs no multi-currency
    q.on("POST", "/invoice", fx("invoice_created"))
    await provider(q).create_invoice(
        conn(), invoice(currency="GBP", exchange_rate=None, number="EXP-INV-0098")
    )
    assert "CurrencyRef" not in body(q.calls("POST", "/invoice")[0])
    # a US company calculates its own tax: our tax mapping can't be sent
    us = Intuit()
    company(us, "us", "prefs_us")
    us.on("GET", "query:Invoice", fx("query_empty"))
    with pytest.raises(AccountingValidationError, match="US sales tax"):
        await provider(us).create_invoice(
            conn(), invoice(currency="USD", base_currency="USD", exchange_rate=None)
        )
    # a non-taxable US line goes, without GlobalTaxCalculation
    us.on("POST", "/invoice", fx("invoice_created"))
    await provider(us).create_invoice(
        conn(),
        invoice(
            currency="USD", base_currency="USD", exchange_rate=None, lines=(line(tax_ref="NON"),)
        ),
    )
    assert "GlobalTaxCalculation" not in body(us.calls("POST", "/invoice")[0])
    # a line without an item
    with pytest.raises(AccountingValidationError, match="item"):
        await provider(q).create_invoice(conn(), invoice(lines=(line(item_ref=None),)))


# ------------------------------------------------------------------------------------------- AC4


async def test_ac4_error_mapping() -> None:
    q = Intuit()
    q.on("GET", "/preferences", fx("error_validation", 400))
    with pytest.raises(AccountingValidationError, match="Customer 999 does not exist"):
        await provider(q)._call(conn(), "GET", "/preferences")
    q.on("GET", "query:Account", fx("error_throttle", 429, {"retry-after": "42"}))
    with pytest.raises(QuickBooksUnavailableError) as rate:
        await provider(q).list_accounts(conn())
    assert rate.value.retry_after_s == 42
    q.on("GET", "query:Account", httpx.Response(503))
    with pytest.raises(AccountingUnavailableError, match="503"):
        await provider(q).list_accounts(conn())
    # 401: refresh once and retry; a second 401 is an auth error
    q.on("GET", "query:Account", fx("error_auth", 401), fx("accounts"))
    q.on("POST", "token", fx("token"))
    got = await provider(q).list_accounts(conn())
    assert [a.external_id for a in got] == ["35", "36"]
    assert len(q.calls("POST", "token")) == 1
    q.on("GET", "query:Account", fx("error_auth", 401))
    with pytest.raises(AccountingAuthError):
        await provider(q).list_accounts(conn())
    # a refresh token Intuit refuses
    q.on("POST", "token", fx("token_invalid_grant", 400))
    with pytest.raises(AccountingAuthError, match="reconnect"):
        await provider(q).list_accounts(conn(creds(expires_in=-10)))

    # network failure
    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    q.routes[("GET", "query:Account")] = boom
    with pytest.raises(AccountingUnavailableError):
        await provider(q).list_accounts(conn())


# ------------------------------------------------------------------------------------------- AC5


async def test_ac5_refresh_and_environments() -> None:
    saved: list[str] = []

    async def keep(_: ConnectionRef, blob: str) -> None:
        saved.append(blob)

    q = Intuit()
    q.on("POST", "token", fx("token"))
    q.on("GET", "query:Account", fx("accounts"))
    p = provider(q, on_credentials_refreshed=keep)
    c = conn(creds("production", expires_in=30))  # inside the refresh skew
    await p.list_accounts(c)
    refresh = q.calls("POST", "token")[0]
    assert refresh.headers["authorization"].startswith("Basic ")
    assert b"grant_type=refresh_token" in refresh.content
    assert b"refresh-secret" in refresh.content
    api = q.calls("GET", "query:Account")[0]
    assert api.url.host == "quickbooks.api.intuit.com"
    assert api.headers["authorization"] == "Bearer tok-new"
    assert len(saved) == 1
    new = json.loads(saved[0])
    assert new["refresh_token"] == "refresh-rotated"  # the rotated token is what is stored
    assert new["realm_id"] == REALM
    assert new["environment"] == "production"
    # second call reuses the new token: no second refresh
    await p.list_accounts(c)
    assert len(q.calls("POST", "token")) == 1
    # sandbox comes from the connection
    q2 = Intuit()
    q2.on("GET", "query:Account", fx("accounts"))
    await provider(q2).list_accounts(conn(creds("sandbox")))
    assert q2.calls("GET", "query:Account")[0].url.host == "sandbox-quickbooks.api.intuit.com"
    assert PROD != SANDBOX
    with pytest.raises(AccountingAuthError):
        await provider(q2).list_accounts(
            ConnectionRef(uuid.uuid4(), uuid.uuid4(), AccountingProviderKey.QUICKBOOKS, REALM, "x")
        )


# ------------------------------------------------------------------------- one test per method


async def test_upsert_contact_creates_updates_and_guards() -> None:
    contact = AccountingContact(
        local_id=uuid.UUID(int=1),
        name="Acme Imports Ltd",
        display_name="Acme Imports",
        country="GB",
        currency=None,
        email="ap@acme.example",
        address=None,
        tax_ids=(("vat", "GB123"),),
    )
    q = Intuit()
    company(q)
    q.on("GET", "query:Customer", fx("query_empty"))
    q.on("POST", "/customer", fx("customer_created"))
    ref = await provider(q).upsert_contact(conn(), contact)
    assert ref == ExternalRef(ExternalKind.CONTACT, "58")
    sent = body(q.calls("POST", "/customer")[0])
    assert sent["DisplayName"] == "Acme Imports"
    assert sent["PrimaryEmailAddr"] == {"Address": "ap@acme.example"}
    assert "vat: GB123" in sent["Notes"]
    # found with our marker: sparse update with the current SyncToken
    q.on("GET", "query:Customer", fx("customer_found"))
    q.on("GET", "/customer/58", fx("customer_created"))
    q.on("POST", "/customer", fx("customer_created"))
    await provider(q).upsert_contact(conn(), contact)
    update = body(q.calls("POST", "/customer")[1])
    assert update["Id"] == "58"
    assert update["sparse"] is True
    assert update["SyncToken"] == "0"
    # a hand-made customer of the same name is never taken over
    q.on("GET", "query:Customer", fx("customer_found_manual"))
    with pytest.raises(AccountingValidationError, match="already exists"):
        await provider(q).upsert_contact(conn(), contact)


async def test_create_credit_note_and_apply() -> None:
    q = Intuit()
    company(q)
    q.on("GET", "query:CreditMemo", fx("query_empty"))
    q.on("POST", "/creditmemo", fx("creditmemo_created"))
    q.on("POST", "/payment", fx("payment_created"))
    note = AccountingCreditNote(
        local_id=uuid.UUID(int=3),
        number="EXP-CN-0004",
        contact=CUSTOMER,
        note_date=date(2026, 12, 5),
        currency="USD",
        base_currency="GBP",
        exchange_rate=Decimal("0.79"),
        lines=(line(unit_price=Decimal("100.00")),),
        total=Decimal("100.00"),
        applies_to=ExternalRef(ExternalKind.INVOICE, "146", "EXP-INV-0098"),
        reason="Short shipment",
    )
    ref = await provider(q).create_credit_note(conn(), note)
    assert ref == ExternalRef(ExternalKind.CREDIT_NOTE, "201", "EXP-CN-0004")
    sent = body(q.calls("POST", "/creditmemo")[0])
    assert sent["PrivateNote"] == "Short shipment"
    link = body(q.calls("POST", "/payment")[0])
    assert link["TotalAmt"] == 0
    assert [x["LinkedTxn"] for x in link["Line"]] == [
        [{"TxnId": "146", "TxnType": "Invoice"}],
        [{"TxnId": "201", "TxnType": "CreditMemo"}],
    ]


async def test_record_payment() -> None:
    q = Intuit()
    company(q)
    q.on("GET", "/invoice/146", fx("invoice_get"))
    q.on("POST", "/payment", fx("payment_created"))
    pay = AccountingPayment(
        local_id=uuid.UUID(int=9),
        invoice=ExternalRef(ExternalKind.INVOICE, "146", "EXP-INV-0098"),
        paid_on=date(2026, 12, 9),
        currency="USD",
        base_currency="GBP",
        exchange_rate=Decimal("0.80"),
        amount=Decimal("1180.00"),
        deposit_account_ref="36",
        reference="BANKREF-1234567890123456789",
        idempotency_key="pay-1",
    )
    ref = await provider(q).record_payment(conn(), pay)
    assert ref == ExternalRef(ExternalKind.PAYMENT, "301")
    sent = body(q.calls("POST", "/payment")[0])
    assert sent["CustomerRef"] == {"value": "58"}
    assert sent["DepositToAccountRef"] == {"value": "36"}
    assert sent["Line"][0]["LinkedTxn"] == [{"TxnId": "146", "TxnType": "Invoice"}]
    assert sent["ExchangeRate"] == 0.8
    assert len(sent["PaymentRefNum"]) == 21
    assert "requestid" in q.calls("POST", "/payment")[0].url.params
    with pytest.raises(AccountingValidationError, match="bank charges"):
        await provider(q).record_payment(
            conn(), pay.__class__(**{**pay.__dict__, "bank_charges": Decimal(5)})
        )


async def test_void_document() -> None:
    q = Intuit()
    q.on("GET", "/invoice/146", fx("invoice_get"))
    q.on("POST", "/invoice", fx("invoice_get"))
    await provider(q).void_document(conn(), ExternalRef(ExternalKind.INVOICE, "146"), "cancelled")
    post = q.calls("POST", "/invoice")[0]
    assert post.url.params["operation"] == "void"
    assert body(post) == {"Id": "146", "SyncToken": "3"}
    # already gone counts as done
    q.on("GET", "/payment/301", fx("error_not_found", 400))
    await provider(q).void_document(conn(), ExternalRef(ExternalKind.PAYMENT, "301"), "x")
    assert not q.calls("POST", "/payment")
    q.on("GET", "/creditmemo/201", fx("invoice_get"))
    q.on("POST", "/creditmemo", fx("invoice_get"))
    await provider(q).void_document(conn(), ExternalRef(ExternalKind.CREDIT_NOTE, "201"), "x")
    assert q.calls("POST", "/creditmemo")[0].url.params["operation"] == "delete"
    with pytest.raises(AccountingValidationError):
        await provider(q).void_document(conn(), CUSTOMER, "x")


async def test_lists() -> None:
    q = Intuit()
    q.on("GET", "query:Account", fx("accounts"))
    q.on("GET", "query:TaxRate", fx("taxrates"))
    q.on("GET", "query:TaxCode", fx("taxcodes"))
    q.on("GET", "query:Item", fx("items"))
    p = provider(q)
    accounts = await p.list_accounts(conn())
    assert accounts[0].code == "4000"
    assert accounts[0].type == "Income"
    rates = await p.list_tax_rates(conn())
    assert rates[0].rate == Decimal(25)
    assert rates[1].rate is None
    items = await p.list_items(conn())
    assert (items[0].external_id, items[0].code) == ("11", "FRT")
    assert "Active = true" in q.calls("GET", "query:Item")[0].url.params["query"]


async def test_query_paginates() -> None:
    q = Intuit()
    page = {"QueryResponse": {"Item": [{"Id": str(i), "Name": f"i{i}"} for i in range(1000)]}}
    q.on(
        "GET",
        "query:Item",
        httpx.Response(200, json=page),
        fx("items"),
    )
    got = await provider(q).list_items(conn())
    assert len(got) == 1001
    assert "startposition 1001" in q.calls("GET", "query:Item")[1].url.params["query"]


async def test_void_skips_voided_and_unlinks_ours() -> None:
    q = Intuit()
    q.on("GET", "/invoice/146", fx("invoice_voided"))
    await provider(q).void_document(conn(), ExternalRef(ExternalKind.INVOICE, "146"), "x")
    assert not q.calls("POST", "/invoice")
    # our own payment is deleted first, then the invoice is voided with the fresh SyncToken
    q = Intuit()
    q.on("GET", "/invoice/146", fx("invoice_paid_ours"), fx("invoice_get"))
    q.on("GET", "/payment/301", fx("payment_ours"))
    q.on("POST", "/payment", fx("payment_ours"))
    q.on("POST", "/invoice", fx("invoice_get"))
    await provider(q).void_document(conn(), ExternalRef(ExternalKind.INVOICE, "146"), "x")
    gone = q.calls("POST", "/payment")[0]
    assert gone.url.params["operation"] == "delete"
    assert body(gone) == {"Id": "301", "SyncToken": "1"}
    assert body(q.calls("POST", "/invoice")[0]) == {"Id": "146", "SyncToken": "3"}
    # a payment we did not make blocks it, nothing is changed
    q = Intuit()
    q.on("GET", "/invoice/146", fx("invoice_paid_theirs"))
    q.on("GET", "/payment/302", fx("payment_theirs"))
    with pytest.raises(AccountingValidationError, match="didn't record"):
        await provider(q).void_document(conn(), ExternalRef(ExternalKind.INVOICE, "146"), "x")
    assert not q.calls("POST", "/payment")
    assert not q.calls("POST", "/invoice")
    # a credit memo applied by our payment: the payment goes first
    q = Intuit()
    q.on("GET", "/creditmemo/201", fx("creditmemo_applied"))
    q.on("GET", "/payment/301", fx("payment_ours"))
    q.on("POST", "/payment", fx("payment_ours"))
    q.on("POST", "/creditmemo", fx("creditmemo_applied"))
    await provider(q).void_document(conn(), ExternalRef(ExternalKind.CREDIT_NOTE, "201"), "x")
    assert len(q.calls("POST", "/payment")) == 1
    assert q.calls("POST", "/creditmemo")[0].url.params["operation"] == "delete"


async def test_retry_after_self_delete_gets_a_new_request_id() -> None:
    q = Intuit()
    company(q)
    q.on("GET", "query:Invoice", fx("query_empty"))
    q.on("POST", "/invoice", fx("invoice_wrong_total"), fx("invoice_created"))
    p = provider(q)
    inv = invoice(idempotency_key="outbox-9")
    with pytest.raises(AccountingValidationError):
        await p.create_invoice(conn(), inv)
    ref = await p.create_invoice(conn(), inv)
    assert ref.external_id == "146"
    posts = [r for r in q.calls("POST", "/invoice") if "requestid" in r.url.params]
    assert len(posts) == 2
    assert posts[0].url.params["requestid"] != posts[1].url.params["requestid"]


async def test_rounding_is_half_up() -> None:
    q = Intuit()
    company(q)
    q.on("GET", "query:Invoice", fx("query_empty"))
    q.on("POST", "/invoice", fx("invoice_created"))
    odd = line(unit_price=Decimal("10.0050"))
    await provider(q).create_invoice(conn(), invoice(lines=(odd,)))
    sent = body(q.calls("POST", "/invoice")[0])
    assert sent["Line"][0]["Amount"] == 10.01
    assert sent["Line"][0]["SalesItemLineDetail"]["UnitPrice"] == 10.005


async def test_customer_lookup_includes_inactive_and_duplicate_name() -> None:
    contact = AccountingContact(
        local_id=uuid.UUID(int=1),
        name="Acme Imports Ltd",
        display_name="Acme Imports",
        country="GB",
        currency=None,
        email=None,
        address=None,
    )
    q = Intuit()
    company(q)
    q.on("GET", "query:Customer", fx("query_empty"))
    q.on("POST", "/customer", fx("error_duplicate_name", 400))
    with pytest.raises(AccountingValidationError, match="already used"):
        await provider(q).upsert_contact(conn(), contact)
    sql = q.calls("GET", "query:Customer")[0].url.params["query"]
    assert "Active in (true, false)" in sql
