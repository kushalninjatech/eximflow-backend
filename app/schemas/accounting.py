"""The accounting page (SET-13, modelled on TLY-01): connection status, the provider's names to map
to, the mapping, and the sync log (ADR 0395). Tokens and OAuth state never appear here."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.accounting_constants import (
    AccountingProviderKey,
    AccountingSyncStatus,
    AccountKey,
    ItemKey,
    SyncAction,
    SyncRecordType,
)


class AccountingConnectionState(StrEnum):
    """`not_connected` (never connected), then the stored connection status."""

    NOT_CONNECTED = "not_connected"
    CONNECTED = "connected"
    NEEDS_RECONNECT = "needs_reconnect"
    DISCONNECTED = "disconnected"


class AccountingCounts(BaseModel):
    pending: int
    waiting: int
    failed: int
    done_today: int


class AccountingStatusRead(BaseModel):
    provider: AccountingProviderKey
    status: AccountingConnectionState
    external_org_name: str | None
    connected_at: datetime | None
    counts: AccountingCounts
    last_success_at: datetime | None


class AccountingConnectRead(BaseModel):
    # The provider's consent page; the browser comes back to the callback.
    redirect_url: str


class ExternalAccountRead(BaseModel):
    external_id: str
    name: str
    code: str | None = None
    type: str | None = None


class ExternalTaxRateRead(BaseModel):
    external_id: str
    name: str
    rate: Decimal | None = None


class ExternalItemRead(BaseModel):
    external_id: str
    name: str
    code: str | None = None


class AccountingOptionsRead(BaseModel):
    accounts: list[ExternalAccountRead]
    tax_rates: list[ExternalTaxRateRead]
    items: list[ExternalItemRead]


ExternalId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# A tax treatment code or `default`; a company bank account id or `default`.
LocalKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[\w.:-]+$"),
]


class MappedRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: ExternalId
    external_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None
    ) = None


class AccountingMappingsUpdate(BaseModel):
    """The whole mapping for the provider (replaces what was there)."""

    model_config = ConfigDict(extra="forbid")

    accounts: dict[AccountKey, MappedRef] = Field(default_factory=dict)
    taxes: dict[LocalKey, MappedRef] = Field(default_factory=dict)
    items: dict[ItemKey, MappedRef] = Field(default_factory=dict)
    bank_accounts: dict[LocalKey, MappedRef] = Field(default_factory=dict)


class AccountingMappingsRead(BaseModel):
    provider: AccountingProviderKey
    version: int
    accounts: dict[str, MappedRef]
    taxes: dict[str, MappedRef]
    items: dict[str, MappedRef]
    bank_accounts: dict[str, MappedRef]
    # What sending still needs, e.g. "account:export_sales", "tax:default".
    missing: list[str]
    updated_at: datetime | None


class AccountingSyncItemRead(BaseModel):
    id: uuid.UUID
    provider: AccountingProviderKey
    record_type: SyncRecordType
    record_id: uuid.UUID
    # The invoice or note number, the customer's name: how a person finds the record.
    record_ref: str | None
    action: SyncAction
    status: AccountingSyncStatus
    attempts: int
    external_id: str | None
    error_code: str | None
    # Readable: what is missing, or the provider's own words.
    error_message: str | None
    next_attempt_at: datetime | None
    done_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AccountingSyncLogPage(BaseModel):
    items: list[AccountingSyncItemRead]
    next_cursor: str | None = None
