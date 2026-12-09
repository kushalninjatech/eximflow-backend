"""Zoho Books adapter (#335): hermetic, `httpx.MockTransport` with handwritten synthetic fixtures."""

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
from app.clients.accounting.zoho_books import (
    ZohoBooksProvider,
    ZohoCredentials,
    ZohoUnavailableError,
)
from app.core.accounting_constants import AccountingProviderKey

FIX = Path(__file__).parent / "fixtures" / "zoho_books"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
ORG = "6000001"
Responder = Callable[[httpx.Request], httpx.Response]


def fx(name: str, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(status, content=(FIX / f"{name}.json").read_bytes(), headers=headers)


class Zoho:
    """A scripted Zoho: `routes[(METHOD, path)]` is a response or a list of them (one per call)."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], list[httpx.Response] | Responder] = {}
        self.requests: list[httpx.Request] = []

    def on(self, method: str, path: str, *responses: httpx.Response) -> None:
        self.routes[(method, path)] = list(responses)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/books/v3")
        key = (request.method, "/oauth/v2/token" if "oauth" in request.url.path else path)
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
            if r.method == method and r.url.path.removeprefix("/books/v3") == path
        ]


def creds(dc: str = "in", *, expires_in: int = 3600, token: str = "tok-old") -> ZohoCredentials:  # noqa: S107
    return ZohoCredentials(
        data_centre=dc,
        access_token=token,
        refresh_token="refresh-secret",
        expires_at=NOW + timedelta(seconds=expires_in),
        organization_id=ORG,
    )


def conn(c: ZohoCredentials | None = None) -> ConnectionRef:
    return ConnectionRef(
        connection_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        provider=AccountingProviderKey.ZOHO_BOOKS,
        external_org_id=ORG,
        credentials=(c or creds()).to_blob(),
    )


def provider(z: Zoho, **kw: Any) -> ZohoBooksProvider:
    return ZohoBooksProvider(
        httpx.AsyncClient(transport=httpx.MockTransport(z.handler)),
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
        "account_ref": "982000000000101",
        "tax_ref": "982000000000201",
        "item_ref": "982000000000301",
    }
    return AccountingLine(**{**base, **kw})


CUSTOMER = ExternalRef(ExternalKind.CONTACT, "982000000000777")


def invoice(**kw: Any) -> AccountingInvoice:
    base: dict[str, Any] = {
        "local_id": uuid.uuid4(),
        "number": "EXP-INV-0098",
        "contact": CUSTOMER,
        "issue_date": date(2026, 12, 1),
        "due_date": date(2026, 12, 31),
        "currency": "USD",
        "base_currency": "INR",
        "exchange_rate": Decimal("83.12"),
        "lines": (line(),),
        "total": Decimal("1180.00"),
    }
    return AccountingInvoice(**{**base, **kw})


def invoice_routes(z: Zoho, *, existing: bool) -> None:
    z.on("GET", "/settings/currencies", fx("currencies"))
    z.on("GET", "/invoices", fx("invoice_list_found" if existing else "invoice_list_empty"))
    z.on("POST", "/invoices", fx("invoice_created", 201))
    z.on("POST", "/invoices/982000000123456/status/sent", httpx.Response(200, json={"code": 0}))


async def test_ac1_requests_match_docs() -> None:
    z = Zoho()
    invoice_routes(z, existing=False)
    ref = await provider(z).create_invoice(conn(), invoice())
    assert ref == ExternalRef(ExternalKind.INVOICE, "982000000123456", "EXP-INV-0098")
    post = z.calls("POST", "/invoices")[0]
    assert str(post.url).startswith("https://www.zohoapis.in/books/v3/invoices?")
    assert post.url.params["organization_id"] == ORG
    assert post.url.params["ignore_auto_number_generation"] == "true"
    assert post.headers["authorization"] == "Zoho-oauthtoken tok-old"
    assert post.headers["content-type"] == "application/json"
    # draft -> sent, so it reaches the ledger
    assert len(z.calls("POST", "/invoices/982000000123456/status/sent")) == 1


async def test_ac2_invoice_and_retry_lookup() -> None:
    z = Zoho()
    invoice_routes(z, existing=False)
    await provider(z).create_invoice(conn(), invoice())
    body = json.loads(z.calls("POST", "/invoices")[0].content)
    assert body["customer_id"] == "982000000000777"
    assert body["currency_id"] == "900000000000002"
    assert body["exchange_rate"] == 83.12
    assert body["invoice_number"] == body["reference_number"] == "EXP-INV-0098"
    assert body["is_inclusive_tax"] is True
    assert body["line_items"][0] | {} == {
        "name": "Freight services",
        "description": "Freight services",
        "rate": 1180.0,
        "quantity": 1.0,
        "unit": "EA",
        "tax_id": "982000000000201",
        "item_id": "982000000000301",
        "account_id": "982000000000101",
    }
    # retry: the invoice is found by reference and no second create happens
    z2 = Zoho()
    invoice_routes(z2, existing=True)
    ref = await provider(z2).create_invoice(conn(), invoice())
    assert ref.external_id == "982000000123456"
    assert z2.calls("POST", "/invoices") == []
    assert z2.calls("GET", "/invoices")[0].url.params["reference_number"] == "EXP-INV-0098"


@pytest.mark.parametrize(
    ("dc", "api", "accounts"),
    [
        ("in", "www.zohoapis.in", "accounts.zoho.in"),
        ("eu", "www.zohoapis.eu", "accounts.zoho.eu"),
        (".com.au", "www.zohoapis.com.au", "accounts.zoho.com.au"),
        ("jp", "www.zohoapis.jp", "accounts.zoho.jp"),
        ("ca", "www.zohoapis.ca", "accounts.zohocloud.ca"),
        ("sa", "www.zohoapis.sa", "accounts.zoho.sa"),
        ("ae", "www.zohoapis.ae", "accounts.zoho.ae"),
        ("com.cn", "www.zohoapis.com.cn", "accounts.zoho.com.cn"),
        ("com", "www.zohoapis.com", "accounts.zoho.com"),
    ],
)
async def test_ac3_data_centres(dc: str, api: str, accounts: str) -> None:
    z = Zoho()
    z.on("GET", "/settings/taxes", fx("taxes"))
    z.on("POST", "/oauth/v2/token", fx("token"))
    c = creds(dc, expires_in=-10)  # expired: forces the accounts domain too
    await provider(z).list_tax_rates(conn(c))
    token_req, api_req = z.requests
    assert token_req.url.host == accounts
    assert api_req.url.host == api


async def test_ac4_error_mapping() -> None:
    z = Zoho()
    z.on("GET", "/settings/taxes", fx("error_validation", 400))
    with pytest.raises(AccountingValidationError, match="Invoice number already exists"):
        await provider(z).list_tax_rates(conn())
    # HTTP 200 with a non-zero code is a refusal too
    z.on("GET", "/settings/taxes", httpx.Response(200, json={"code": 4, "message": "Bad tax"}))
    with pytest.raises(AccountingValidationError, match="Bad tax"):
        await provider(z).list_tax_rates(conn())
    # 429 with Retry-After, and without it
    z.on("GET", "/settings/taxes", fx("error_rate_limit", 429, {"Retry-After": "42"}))
    with pytest.raises(AccountingUnavailableError) as exc:
        await provider(z).list_tax_rates(conn())
    assert isinstance(exc.value, ZohoUnavailableError)
    assert exc.value.retry_after_s == 42
    z.on("GET", "/settings/taxes", fx("error_rate_limit", 429))
    with pytest.raises(ZohoUnavailableError) as exc2:
        await provider(z).list_tax_rates(conn())
    assert exc2.value.retry_after_s == 60
    # 5xx and network failure
    z.on("GET", "/settings/taxes", httpx.Response(503, text="down"))
    with pytest.raises(AccountingUnavailableError):
        await provider(z).list_tax_rates(conn())

    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("t")

    z.routes[("GET", "/settings/taxes")] = boom
    with pytest.raises(AccountingUnavailableError):
        await provider(z).list_tax_rates(conn())
    # 401: refresh once and retry; a second 401 is an auth error
    z.on("GET", "/settings/taxes", httpx.Response(401, json={"code": 57}), fx("taxes"))
    z.on("POST", "/oauth/v2/token", fx("token"))
    taxes = await provider(z).list_tax_rates(conn())
    assert len(taxes) == 2
    assert (
        z.calls("GET", "/settings/taxes")[-1]
        .headers["authorization"]
        .endswith("synthetic-new-access")
    )
    z.on("GET", "/settings/taxes", httpx.Response(401, json={"code": 57}))
    with pytest.raises(AccountingAuthError):
        await provider(z).list_tax_rates(conn())
    # revoked refresh token (Zoho answers 200 with an error)
    z.on("POST", "/oauth/v2/token", httpx.Response(200, json={"error": "invalid_code"}))
    with pytest.raises(AccountingAuthError, match="reconnect"):
        await provider(z).list_tax_rates(conn(creds(expires_in=-1)))


async def test_ac5_token_refresh() -> None:
    z = Zoho()
    z.on("POST", "/oauth/v2/token", fx("token"))
    z.on("GET", "/settings/taxes", fx("taxes"))
    saved: list[tuple[ConnectionRef, str]] = []

    async def persist(c: ConnectionRef, blob: str) -> None:
        saved.append((c, blob))

    p = provider(z, on_credentials_refreshed=persist)
    c = conn(creds(expires_in=60))  # inside the 120 s skew: refreshed before it expires
    await p.list_tax_rates(c)
    await p.list_tax_rates(c)  # the refreshed token is reused, not refreshed again
    assert len(z.calls("POST", "/oauth/v2/token")) == 1
    refresh = z.requests[0]
    assert refresh.url.host == "accounts.zoho.in"
    form = refresh.content.decode()
    assert "grant_type=refresh_token" in form
    assert "refresh_token=refresh-secret" in form
    assert "refresh-secret" not in str(refresh.url)  # never in the URL
    assert z.requests[1].headers["authorization"] == "Zoho-oauthtoken synthetic-new-access"
    assert len(saved) == 1
    assert saved[0][0] is c
    blob = ZohoCredentials.from_blob(saved[0][1])
    assert blob.access_token == "synthetic-new-access"
    assert blob.refresh_token == "refresh-secret"
    assert blob.expires_at == NOW + timedelta(seconds=3600)
    assert "synthetic-new-access" not in repr(blob)
    # a fresh token is not refreshed
    z2 = Zoho()
    z2.on("GET", "/settings/taxes", fx("taxes"))
    await provider(z2).list_tax_rates(conn())
    assert [r.url.path for r in z2.requests] == ["/books/v3/settings/taxes"]


async def test_upsert_contact_create_reuse_and_update() -> None:
    contact = AccountingContact(
        local_id=uuid.uuid4(),
        name="Synthetic Imports LLC",
        display_name=None,
        country="AE",
        currency="USD",
        email="ap@synthetic.example",
        address=AccountingAddress(lines=("1 Test Road", "Unit 2"), city="Dubai", country="AE"),
        tax_ids=(("TRN", "100000000000003"), ("EORI", "XX123")),
    )
    z = Zoho()
    z.on("GET", "/settings/currencies", fx("currencies"))
    z.on("GET", "/contacts", fx("contacts_empty"))
    z.on("POST", "/contacts", fx("contact_created", 201))
    ref = await provider(z).upsert_contact(conn(), contact)
    assert ref == ExternalRef(ExternalKind.CONTACT, "982000000000777")
    body = json.loads(z.calls("POST", "/contacts")[0].content)
    assert body["contact_name"] == "Synthetic Imports LLC"
    assert body["contact_type"] == "customer"
    assert body["currency_id"] == "900000000000002"
    assert body["tax_reg_no"] == "100000000000003"
    assert body["billing_address"]["address"] == "1 Test Road"
    assert "EORI: XX123" in body["notes"]
    # retry: found by name, updated, not created again
    z2 = Zoho()
    z2.on("GET", "/settings/currencies", fx("currencies"))
    assert f"EximFlow ref: {contact.local_id}" in body["notes"]
    listed = httpx.Response(
        200,
        json={
            "code": 0,
            "contacts": [{"contact_id": "55", "contact_name": "synthetic imports llc"}],
        },
    )
    z2.on("GET", "/contacts", listed)
    z2.on(
        "GET",
        "/contacts/55",
        httpx.Response(
            200, json={"code": 0, "contact": {"notes": f"EximFlow ref: {contact.local_id}"}}
        ),
    )
    z2.on("PUT", "/contacts/55", fx("contact_created"))
    assert (await provider(z2).upsert_contact(conn(), contact)).external_id == "55"
    assert z2.calls("POST", "/contacts") == []
    # a same-name contact without our marker is never taken over
    z4 = Zoho()
    z4.on("GET", "/settings/currencies", fx("currencies"))
    z4.on("GET", "/contacts", listed)
    z4.on(
        "GET", "/contacts/55", httpx.Response(200, json={"code": 0, "contact": {"notes": "mine"}})
    )
    with pytest.raises(AccountingValidationError, match="already exists"):
        await provider(z4).upsert_contact(conn(), contact)
    assert z4.calls("PUT", "/contacts/55") == []
    assert z4.calls("POST", "/contacts") == []
    # explicit update
    z3 = Zoho()
    z3.on("GET", "/settings/currencies", fx("currencies"))
    z3.on("PUT", "/contacts/982000000000777", fx("contact_created"))
    existing = AccountingContact(**{**contact.__dict__, "existing": CUSTOMER})
    assert (await provider(z3).upsert_contact(conn(), existing)).external_id == "982000000000777"


async def test_create_credit_note_and_apply() -> None:
    z = Zoho()
    z.on("GET", "/settings/currencies", fx("currencies"))
    z.on("GET", "/creditnotes", fx("creditnotes_empty"))
    z.on("POST", "/creditnotes", fx("creditnote_created", 201))
    z.on("POST", "/creditnotes/982000000222222/invoices", httpx.Response(200, json={"code": 0}))
    note = AccountingCreditNote(
        local_id=uuid.uuid4(),
        number="EXP-CN-0007",
        contact=CUSTOMER,
        note_date=date(2026, 12, 5),
        currency="USD",
        base_currency="INR",
        exchange_rate=Decimal("83.10"),
        lines=(line(unit_price=Decimal("100")),),
        total=Decimal("100.00"),
        applies_to=ExternalRef(ExternalKind.INVOICE, "982000000123456", "EXP-INV-0098"),
        reason="Damaged goods",
    )
    ref = await provider(z).create_credit_note(conn(), note)
    assert ref == ExternalRef(ExternalKind.CREDIT_NOTE, "982000000222222", "EXP-CN-0007")
    body = json.loads(z.calls("POST", "/creditnotes")[0].content)
    assert body["creditnote_number"] == "EXP-CN-0007"
    assert body["exchange_rate"] == 83.1
    assert body["reference_number"] == "EXP-INV-0098"
    assert body["notes"] == "Damaged goods"
    assert body["line_items"][0]["account_id"] == "982000000000101"
    applied = json.loads(z.calls("POST", "/creditnotes/982000000222222/invoices")[0].content)
    assert applied == {"invoices": [{"invoice_id": "982000000123456", "amount_applied": 100.0}]}
    # retry on a note already fully applied: found, no create, no second apply
    z2 = Zoho()
    z2.on("GET", "/settings/currencies", fx("currencies"))
    z2.on(
        "GET",
        "/creditnotes",
        httpx.Response(
            200,
            json={
                "code": 0,
                "creditnotes": [
                    {
                        "creditnote_id": "9",
                        "creditnote_number": "EXP-CN-0007",
                        "total": 100,
                        "balance": 0,
                    }
                ],
            },
        ),
    )
    assert (await provider(z2).create_credit_note(conn(), note)).external_id == "9"
    assert [r.method for r in z2.requests if r.url.path.endswith("/creditnotes")] == ["GET"]
    assert z2.calls("POST", "/creditnotes/9/invoices") == []


async def test_record_payment() -> None:
    local = uuid.uuid4()
    pay = AccountingPayment(
        local_id=local,
        invoice=ExternalRef(ExternalKind.INVOICE, "982000000123456", "EXP-INV-0098"),
        paid_on=date(2026, 12, 8),
        currency="USD",
        base_currency="INR",
        exchange_rate=Decimal("83.40"),
        amount=Decimal("1180.00"),
        deposit_account_ref="982000000000401",
        reference="UTR-123",
    )
    z = Zoho()
    z.on("GET", "/invoices/982000000123456", fx("invoice_get"))
    z.on("GET", "/customerpayments", fx("payments_empty"))
    z.on("POST", "/customerpayments", fx("payment_created", 201))
    ref = await provider(z).record_payment(conn(), pay)
    assert ref.kind == ExternalKind.PAYMENT
    assert ref.external_id == "982000000333333"
    body = json.loads(z.calls("POST", "/customerpayments")[0].content)
    assert body["customer_id"] == "982000000000777"
    assert body["amount"] == 1180.0
    assert body["reference_number"] == f"EXF-{local}"
    assert body["invoices"] == [{"invoice_id": "982000000123456", "amount_applied": 1180.0}]
    assert body["account_id"] == "982000000000401"
    assert "bank_charges" not in body
    assert body["exchange_rate"] == 83.4
    assert "UTR-123" in body["description"]
    # retry: found by our reference, not created again
    z2 = Zoho()
    z2.on("GET", "/invoices/982000000123456", fx("invoice_get"))
    z2.on(
        "GET",
        "/customerpayments",
        httpx.Response(
            200,
            json={
                "code": 0,
                "customerpayments": [{"payment_id": "77", "reference_number": f"EXF-{local}"}],
            },
        ),
    )
    assert (await provider(z2).record_payment(conn(), pay)).external_id == "77"
    assert z2.calls("POST", "/customerpayments") == []


async def test_void_document() -> None:
    z = Zoho()
    z.on("GET", "/invoices/1", httpx.Response(200, json={"code": 0, "invoice": {"status": "sent"}}))
    z.on("POST", "/invoices/1/status/void", httpx.Response(200, json={"code": 0}))
    z.on(
        "GET",
        "/creditnotes/2",
        httpx.Response(200, json={"code": 0, "creditnote": {"status": "open"}}),
    )
    z.on("POST", "/creditnotes/2/status/void", httpx.Response(200, json={"code": 0}))
    z.on("DELETE", "/customerpayments/3", httpx.Response(200, json={"code": 0}))
    p = provider(z)
    c = conn()
    await p.void_document(c, ExternalRef(ExternalKind.INVOICE, "1"), "cancelled")
    await p.void_document(c, ExternalRef(ExternalKind.CREDIT_NOTE, "2"), "cancelled")
    await p.void_document(c, ExternalRef(ExternalKind.PAYMENT, "3"), "cancelled")
    assert len(z.calls("POST", "/invoices/1/status/void")) == 1
    assert len(z.calls("POST", "/creditnotes/2/status/void")) == 1
    assert len(z.calls("DELETE", "/customerpayments/3")) == 1
    # already void / already deleted: done, nothing sent again
    z.on("GET", "/invoices/1", httpx.Response(200, json={"code": 0, "invoice": {"status": "void"}}))
    z.on(
        "DELETE", "/customerpayments/3", httpx.Response(404, json={"code": 1002, "message": "gone"})
    )
    await p.void_document(c, ExternalRef(ExternalKind.INVOICE, "1"), "again")
    await p.void_document(c, ExternalRef(ExternalKind.PAYMENT, "3"), "again")
    assert len(z.calls("POST", "/invoices/1/status/void")) == 1
    with pytest.raises(AccountingValidationError):
        await p.void_document(c, ExternalRef(ExternalKind.CONTACT, "9"), "x")


async def test_lists_accounts_taxes_items() -> None:
    z = Zoho()
    z.on("GET", "/chartofaccounts", fx("accounts"))
    z.on("GET", "/settings/taxes", fx("taxes"))
    z.on("GET", "/items", fx("items_p1"), fx("items_p2"))
    p = provider(z)
    c = conn()
    accounts = await p.list_accounts(c)
    assert [(a.external_id, a.name, a.code, a.type) for a in accounts] == [
        ("982000000000101", "Export Sales", "4010", "income")
    ]
    taxes = await p.list_tax_rates(c)
    assert [(t.external_id, t.rate) for t in taxes] == [
        ("982000000000201", Decimal(18)),
        ("982000000000202", Decimal(0)),
    ]
    items = await p.list_items(c)
    assert [(i.external_id, i.code) for i in items] == [
        ("982000000000301", "SRV"),
        ("982000000000302", None),
    ]
    pages = [r.url.params["page"] for r in z.calls("GET", "/items")]
    assert pages == ["1", "2"]
    assert all(r.url.params["organization_id"] == ORG for r in z.requests)


async def test_unknown_currency_and_bad_blob() -> None:
    z = Zoho()
    z.on("GET", "/settings/currencies", fx("currencies"))
    z.on("GET", "/invoices", fx("invoice_list_empty"))
    with pytest.raises(AccountingValidationError, match="EUR is not enabled"):
        await provider(z).create_invoice(conn(), invoice(currency="EUR"))
    bad = ConnectionRef(
        uuid.uuid4(), uuid.uuid4(), AccountingProviderKey.ZOHO_BOOKS, ORG, "not json"
    )
    with pytest.raises(AccountingAuthError):
        await provider(z).list_items(bad)
    assert "refresh-secret" not in repr(conn())


def test_factory_builds_zoho_and_needs_client_settings() -> None:
    from pydantic import SecretStr

    from app.clients.accounting.factory import build_accounting_provider
    from app.core.config import Settings
    from app.core.exceptions import ConfigError

    live = Settings(accounting_provider_mode="live", zoho_client_id=None)
    with pytest.raises(ConfigError, match="Zoho"):
        build_accounting_provider(live, AccountingProviderKey.ZOHO_BOOKS)
    ready = Settings(
        accounting_provider_mode="live", zoho_client_id="cid", zoho_client_secret=SecretStr("s")
    )
    got = build_accounting_provider(ready, AccountingProviderKey.ZOHO_BOOKS)
    assert isinstance(got, ZohoBooksProvider)
    assert got.name is AccountingProviderKey.ZOHO_BOOKS


def _payment(**kw: Any) -> AccountingPayment:
    base: dict[str, Any] = {
        "local_id": uuid.uuid4(),
        "invoice": ExternalRef(ExternalKind.INVOICE, "982000000123456", "EXP-INV-0098"),
        "paid_on": date(2026, 12, 8),
        "currency": "USD",
        "base_currency": "INR",
        "exchange_rate": None,
        "amount": Decimal("1180.00"),
        "deposit_account_ref": "982000000000401",
    }
    return AccountingPayment(**{**base, **kw})


async def test_payment_with_bank_charges_is_refused_before_any_call() -> None:
    z = Zoho()
    for kw in (
        {"bank_charges": Decimal("20")},
        {"bank_charges_account_ref": "982000000000402"},
    ):
        with pytest.raises(AccountingValidationError, match="bank charges can't be sent"):
            await provider(z).record_payment(conn(), _payment(**kw))
    assert z.requests == []


async def test_invoice_total_mismatch_removes_what_it_created() -> None:
    z = Zoho()
    invoice_routes(z, existing=False)
    z.on("DELETE", "/invoices/982000000123456", httpx.Response(200, json={"code": 0}))
    with pytest.raises(AccountingValidationError, match="not 999"):
        await provider(z).create_invoice(conn(), invoice(total=Decimal("999")))
    assert len(z.calls("DELETE", "/invoices/982000000123456")) == 1
    assert z.calls("POST", "/invoices/982000000123456/status/sent") == []


async def test_invoice_refused_on_send_is_removed_or_flagged_as_maybe_there() -> None:
    z = Zoho()
    invoice_routes(z, existing=False)
    z.on(
        "POST",
        "/invoices/982000000123456/status/sent",
        httpx.Response(400, json={"code": 5, "message": "Cannot send"}),
    )
    z.on("DELETE", "/invoices/982000000123456", httpx.Response(200, json={"code": 0}))
    with pytest.raises(AccountingValidationError, match="Cannot send"):
        await provider(z).create_invoice(conn(), invoice())
    assert len(z.calls("DELETE", "/invoices/982000000123456")) == 1
    # clean-up fails: not "refused" but "may be in the books"
    z.on(
        "DELETE",
        "/invoices/982000000123456",
        httpx.Response(400, json={"code": 9, "message": "no"}),
    )
    with pytest.raises(AccountingUnavailableError, match="may be in Zoho Books"):
        await provider(z).create_invoice(conn(), invoice())


async def test_found_invoice_that_cannot_be_finished_is_not_reported_as_refused() -> None:
    z = Zoho()
    invoice_routes(z, existing=True)
    with pytest.raises(AccountingUnavailableError, match="is in Zoho Books"):
        await provider(z).create_invoice(conn(), invoice(total=Decimal("999")))
    assert z.calls("DELETE", "/invoices/982000000123456") == []


async def test_credit_note_refused_on_apply_is_voided() -> None:
    z = Zoho()
    z.on("GET", "/settings/currencies", fx("currencies"))
    z.on("GET", "/creditnotes", fx("creditnotes_empty"))
    z.on("POST", "/creditnotes", fx("creditnote_created", 201))
    z.on(
        "POST",
        "/creditnotes/982000000222222/invoices",
        httpx.Response(400, json={"code": 7, "message": "Invoice is void"}),
    )
    z.on("POST", "/creditnotes/982000000222222/status/void", httpx.Response(200, json={"code": 0}))
    note = AccountingCreditNote(
        local_id=uuid.uuid4(),
        number="EXP-CN-0007",
        contact=CUSTOMER,
        note_date=date(2026, 12, 5),
        currency="USD",
        base_currency="INR",
        exchange_rate=None,
        lines=(line(unit_price=Decimal("100")),),
        total=Decimal("100.00"),
        applies_to=ExternalRef(ExternalKind.INVOICE, "982000000123456", "EXP-INV-0098"),
        reason="Damaged",
    )
    with pytest.raises(AccountingValidationError, match="Invoice is void"):
        await provider(z).create_credit_note(conn(), note)
    assert len(z.calls("POST", "/creditnotes/982000000222222/status/void")) == 1
    z.on("POST", "/creditnotes/982000000222222/status/void", httpx.Response(500, text="x"))
    with pytest.raises(AccountingUnavailableError, match="may be in Zoho Books"):
        await provider(z).create_credit_note(conn(), note)


async def test_money_goes_as_exact_decimals() -> None:
    z = Zoho()
    z.on("GET", "/settings/currencies", fx("currencies"))
    z.on("GET", "/invoices", fx("invoice_list_empty"))
    z.on("POST", "/invoices", fx("invoice_created", 201))
    z.on("POST", "/invoices/982000000123456/status/sent", httpx.Response(200, json={"code": 0}))
    inv = invoice(
        exchange_rate=Decimal("83.120000"),
        lines=(line(unit_price=Decimal("1180.00"), quantity=Decimal("0.30000000000000004")),),
    )
    await provider(z).create_invoice(conn(), inv)
    raw = z.calls("POST", "/invoices")[0].content.decode()
    assert '"quantity":0.30000000000000004' in raw
    assert '"rate":1180.00' in raw
    assert '"exchange_rate":83.120000' in raw


async def test_currency_added_later_is_found_by_refetching() -> None:
    z = Zoho()
    only_inr = httpx.Response(
        200,
        json={
            "code": 0,
            "currencies": [{"currency_id": "900000000000001", "currency_code": "INR"}],
        },
    )
    z.on("GET", "/settings/currencies", only_inr, fx("currencies"))
    z.on("GET", "/invoices", fx("invoice_list_empty"))
    z.on("POST", "/invoices", fx("invoice_created", 201))
    z.on("POST", "/invoices/982000000123456/status/sent", httpx.Response(200, json={"code": 0}))
    p = provider(z)
    c = conn()
    await p.create_invoice(c, invoice(currency="INR", exchange_rate=None))  # caches INR only
    await p.create_invoice(c, invoice())  # USD missing from the cache: list read again
    assert len(z.calls("GET", "/settings/currencies")) == 2
    assert len(z.calls("POST", "/invoices")) == 2


async def test_void_of_a_missing_document_counts_as_void() -> None:
    z = Zoho()
    gone = httpx.Response(404, json={"code": 1002, "message": "does not exist"})
    z.on("GET", "/invoices/1", gone)
    z.on("GET", "/creditnotes/2", httpx.Response(400, json={"code": 1002, "message": "gone"}))
    p = provider(z)
    await p.void_document(conn(), ExternalRef(ExternalKind.INVOICE, "1"), "x")
    await p.void_document(conn(), ExternalRef(ExternalKind.CREDIT_NOTE, "2"), "x")
    assert z.calls("POST", "/invoices/1/status/void") == []


async def test_5xx_retry_after_and_tokens_never_in_messages() -> None:
    z = Zoho()
    z.on("GET", "/settings/taxes", httpx.Response(503, text="down", headers={"Retry-After": "17"}))
    with pytest.raises(ZohoUnavailableError) as exc:
        await provider(z).list_tax_rates(conn())
    assert exc.value.retry_after_s == 17
    messages = [str(exc.value)]
    z.on("GET", "/settings/taxes", httpx.Response(401, json={"code": 57}))
    z.on("POST", "/oauth/v2/token", httpx.Response(200, json={"error": "invalid_code"}))
    with pytest.raises(AccountingAuthError) as auth:
        await provider(z).list_tax_rates(conn())
    messages.append(str(auth.value))

    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("tok-old refresh-secret csecret")

    z.routes[("GET", "/settings/taxes")] = boom
    with pytest.raises(AccountingUnavailableError) as net:
        await provider(z).list_tax_rates(conn())
    messages.append(str(net.value))
    for message in messages:
        for secret in ("tok-old", "refresh-secret", "csecret", "synthetic-new-access"):
            assert secret not in message


def test_factory_builds_a_provider_per_call_with_the_callback() -> None:
    from pydantic import SecretStr

    from app.clients.accounting.factory import build_accounting_provider
    from app.core.config import Settings

    async def persist(_: ConnectionRef, __: str) -> None:
        return None

    s = Settings(
        accounting_provider_mode="live", zoho_client_id="cid", zoho_client_secret=SecretStr("s")
    )
    a = build_accounting_provider(
        s, AccountingProviderKey.ZOHO_BOOKS, on_credentials_refreshed=persist
    )
    b = build_accounting_provider(s, AccountingProviderKey.ZOHO_BOOKS)
    assert isinstance(a, ZohoBooksProvider)
    assert isinstance(b, ZohoBooksProvider)
    assert a is not b
    assert a.on_credentials_refreshed is persist
    assert b.on_credentials_refreshed is None
