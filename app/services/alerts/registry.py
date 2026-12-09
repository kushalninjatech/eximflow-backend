"""The alert source registry (ADR 0700): a source reads existing records and returns the alerts
they raise, for the kinds it declares. A later ticket adds a kind by writing a source module under
`sources/` and appending one import line to `sources/__init__.py`; no other file changes."""

from __future__ import annotations

import importlib
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

from app.core.access_policy import AccessPolicy
from app.core.alert_constants import AlertKind
from app.core.money_constants import AlertSeverity
from app.core.permissions import Permission
from app.db.session import DbSession
from app.models.tenant import Tenant


@dataclass(frozen=True)
class AlertContext:
    today: date  # the tenant's
    now: datetime
    base_currency: str
    amounts_visible: bool
    tenant: Tenant | None
    # The member's access: a source showing cost or margin checks `field_visible(...)`.
    policy: AccessPolicy
    # The member reading (for "mine" rules in later sources).
    user_id: uuid.UUID | None


@dataclass(frozen=True)
class RawAlert:
    kind: AlertKind
    severity: AlertSeverity
    subject_type: str  # "invoice", "realisation", "lot", "company_registration", ...
    subject_id: uuid.UUID
    subject_ref: str | None
    href: str  # frontend path
    due_on: date | None
    # Fills `copy.ALERT_FEED[kind]["title"|"message"]`.
    params: dict[str, str]
    # (currency, amount) for money kinds; the feed hides the amount from members who can't see it.
    amount: tuple[str, Decimal] | None = None


class AlertSource(Protocol):
    kinds: tuple[AlertKind, ...]
    read_permission: Permission
    write_permission: Permission

    async def collect(self, db: DbSession, actx: AlertContext) -> list[RawAlert]: ...


_SOURCES: list[AlertSource] = []
_BY_KIND: dict[AlertKind, AlertSource] = {}


def register(source: AlertSource) -> AlertSource:
    """Add a source; `ValueError` when one of its kinds already has a source."""
    taken = [k for k in source.kinds if k in _BY_KIND]
    if taken:
        raise ValueError(
            f"alert kind(s) already have a source: {', '.join(k.value for k in taken)}"
        )
    _SOURCES.append(source)
    for kind in source.kinds:
        _BY_KIND[kind] = source
    return source


def _load() -> None:
    """Import the source modules (each registers itself on import)."""
    importlib.import_module("app.services.alerts.sources")


def sources() -> tuple[AlertSource, ...]:
    _load()
    return tuple(_SOURCES)


def source_for(kind: AlertKind) -> AlertSource | None:
    _load()
    return _BY_KIND.get(kind)
