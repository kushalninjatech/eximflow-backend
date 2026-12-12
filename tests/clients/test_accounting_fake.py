"""The accounting port's fake and factory (ADR 0395, AC6). Hermetic; all data synthetic."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.clients.accounting.base import (
    AccountingContact,
    AccountingInvoice,
    AccountingLine,
    AccountingPayment,
    AccountingUnavailableError,
    AccountingValidationError,
    ConnectionRef,
    ExternalKind,
    ExternalRef,
)
from app.clients.accounting.factory import build_accounting_provider
from app.clients.accounting.fake import FakeAccountingProvider
from app.core.accounting_constants import AccountingProviderKey
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError

CONN = ConnectionRef(
    connection_id=uuid.UUID("01900000-0000-7000-8000-000000000001"),
    tenant_id=uuid.UUID("01900000-0000-7000-8000-000000000002"),
    provider=AccountingProviderKey.XERO,
    external_org_id="org-synthetic",
    credentials='{"access_token": "synthetic-secret-token"}',
)
INVOICE_ID = uuid.UUID("01900000-0000-7000-8000-0000000000a1")


def _contact() -> AccountingContact:
    return AccountingContact(
        local_id=uuid.UUID("01900000-0000-7000-8000-0000000000c1"),
        name="Rhein Chemie Synthetic GmbH",
        display_name=None,
        country="DE",
        currency="USD",
        email="anna@example.test",
        address=None,
    )


def _invoice(key: str, contact: ExternalRef) -> AccountingInvoice:
    line = AccountingLine(
        description="Invoice EXP-INV-0098",
        quantity=Decimal(1),
        unit="EA",
        unit_price=Decimal("12400.00"),
        account_ref="acc-200",
        tax_ref="tax-zero",
    )
    return AccountingInvoice(
        local_id=INVOICE_ID,
        number="EXP-INV-0098",
        contact=contact,
        issue_date=date(2026, 11, 20),
        due_date=date(2026, 12, 20),
        currency="USD",
        base_currency="INR",
        exchange_rate=Decimal("83.12"),
        lines=(line,),
        total=Decimal("12400.00"),
        idempotency_key=key,
    )


def _settings(env: AppEnv, mode: str) -> Settings:
    return Settings().model_copy(update={"app_env": env, "accounting_provider_mode": mode})


async def test_ac6_fake_and_factory() -> None:
    fake = FakeAccountingProvider()
    contact = await fake.upsert_contact(CONN, _contact())
    key = f"xero:invoice:{INVOICE_ID}:create:3"
    first = await fake.create_invoice(CONN, _invoice(key, contact))
    again = await fake.create_invoice(CONN, _invoice(key, contact))
    # Stable: the same document gets the same id, and is booked once.
    assert first == again
    assert first.kind == ExternalKind.INVOICE
    assert first.number == "EXP-INV-0098"
    invoices = [d for d in fake.documents.values() if isinstance(d, AccountingInvoice)]
    assert len(invoices) == 1
    # Every call is recorded, in order.
    assert [c.method for c in fake.calls] == ["upsert_contact", "create_invoice", "create_invoice"]
    assert fake.calls[1].document == _invoice(key, contact)
    # Another fake (another process) gives the same id; another key another id.
    assert (await FakeAccountingProvider().create_invoice(CONN, _invoice(key, contact))) == first
    other = await fake.create_invoice(CONN, _invoice(key.replace(":3", ":4"), contact))
    assert other.external_id != first.external_id

    # The factory: the fake in development and test, refused anywhere else.
    provider = build_accounting_provider(
        _settings(AppEnv.TEST, "fake"), AccountingProviderKey.QUICKBOOKS
    )
    assert isinstance(provider, FakeAccountingProvider)
    assert provider.name is AccountingProviderKey.QUICKBOOKS
    assert build_accounting_provider(
        _settings(AppEnv.DEVELOPMENT, "fake"), AccountingProviderKey.XERO
    ) is build_accounting_provider(_settings(AppEnv.TEST, "fake"), AccountingProviderKey.XERO)
    for env in (AppEnv.STAGING, AppEnv.PRODUCTION):
        with pytest.raises(ConfigError, match="development and test only"):
            build_accounting_provider(_settings(env, "fake"), AccountingProviderKey.XERO)


async def test_fake_scripts_failures_and_checks_references() -> None:
    fake = FakeAccountingProvider(name=AccountingProviderKey.ZOHO_BOOKS)
    fake.fail_next(AccountingUnavailableError("timed out"))
    with pytest.raises(AccountingUnavailableError):
        await fake.list_accounts(CONN)
    assert next(a.name for a in await fake.list_accounts(CONN)) == "Sales"
    assert (await fake.list_tax_rates(CONN))[0].rate == Decimal(0)
    assert (await fake.list_items(CONN))[0].external_id == "item-sales"

    missing = ExternalRef(ExternalKind.INVOICE, "zoho_books-invoice-nope")
    payment = AccountingPayment(
        local_id=uuid.uuid4(),
        invoice=missing,
        paid_on=date(2026, 12, 1),
        currency="USD",
        base_currency="INR",
        exchange_rate=Decimal("83.50"),
        amount=Decimal("100.00"),
        deposit_account_ref="acc-090",
    )
    with pytest.raises(AccountingValidationError):
        await fake.record_payment(CONN, payment)
    with pytest.raises(AccountingValidationError):
        await fake.void_document(CONN, missing, "Cancelled in EximFlow")

    contact = await fake.upsert_contact(CONN, _contact())
    invoice = await fake.create_invoice(CONN, _invoice("k1", contact))
    await fake.void_document(CONN, invoice, "Cancelled in EximFlow: wrong buyer")
    assert fake.voided == {invoice.external_id: "Cancelled in EximFlow: wrong buyer"}
    # An update keeps the contact's id.
    updated = await fake.upsert_contact(
        CONN,
        AccountingContact(**{**_contact().__dict__, "name": "Renamed GmbH", "existing": contact}),
    )
    assert updated == contact


def test_live_mode_without_credentials_is_unavailable() -> None:
    settings = _settings(AppEnv.TEST, "live").model_copy(
        update={"xero_client_id": None, "xero_client_secret": None}
    )
    with pytest.raises(ConfigError, match="Xero is unavailable"):
        build_accounting_provider(settings, AccountingProviderKey.XERO)


def test_connection_ref_never_shows_credentials() -> None:
    assert "synthetic-secret-token" not in repr(CONN)
    assert "synthetic-secret-token" not in str(CONN)
