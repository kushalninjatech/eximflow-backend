"""Product certificates and SDS (ADR 0134). Pure.

- `certificate_status`: active, expiring (within 30 days), expired or not yet valid, from the
  validity dates (never stored).
- `reminder_due`: when the expiry reminder `offset` days before expiry fires (09:00 in the
  workspace's time zone).
- `coverage`: which certificate documents a shipment's checklist can count as present: every
  product on the shipment holds a certificate of that type valid on the day and accepted in the
  destination market. One product without one (or a goods line without a product) leaves the
  requirement to a document on the shipment.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.quality_constants import (
    CERTIFICATE_EXPIRING_WITHIN_DAYS,
    CERTIFICATE_EXPIRY_TIMER,
    REQUIREMENT_CODES,
    CertificateStatus,
    CertificateType,
)
from app.rules.regions import in_jurisdiction

REMINDER_HOUR = 9


def certificate_status(
    valid_from: date | None, valid_to: date | None, today: date
) -> tuple[CertificateStatus, int | None]:
    """The status on `today` and the days left until expiry (negative once expired)."""
    days = (valid_to - today).days if valid_to is not None else None
    if valid_from is not None and valid_from > today:
        return CertificateStatus.NOT_YET_VALID, days
    if days is not None and days < 0:
        return CertificateStatus.EXPIRED, days
    if days is not None and days <= CERTIFICATE_EXPIRING_WITHIN_DAYS:
        return CertificateStatus.EXPIRING, days
    return CertificateStatus.ACTIVE, days


def valid_on(valid_from: date | None, valid_to: date | None, day: date) -> bool:
    return (valid_from is None or valid_from <= day) and (valid_to is None or day <= valid_to)


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def reminder_due(valid_to: date, offset: int, tz: ZoneInfo) -> datetime:
    local = datetime.combine(valid_to - timedelta(days=offset), time(REMINDER_HOUR), tzinfo=tz)
    return local.astimezone(UTC)


def reminder_key(certificate_id: uuid.UUID, valid_to: date, offset: int) -> str:
    return f"{CERTIFICATE_EXPIRY_TIMER}:{certificate_id}:{valid_to.isoformat()}:{offset}"


def accepted_in(markets: Sequence[str], country: str | None) -> bool:
    """A certificate with no markets is accepted anywhere; else the destination must be one of
    them (a country, or a region such as EU or GCC that contains it)."""
    if not markets:
        return True
    if country is None:
        return False
    return any(in_jurisdiction(country, m) for m in markets)


@dataclass(frozen=True, slots=True)
class CertificateFact:
    """A live certificate of a product, as the checklist coverage reads it."""

    id: uuid.UUID
    product_id: uuid.UUID
    certificate_type: str
    valid_from: date | None
    valid_to: date | None
    markets: tuple[str, ...]
    document_id: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Covered:
    """A requirement code every product on the shipment holds a valid certificate for."""

    document_type_code: str
    # The file of the certificate that expires first (what a person would check), if any.
    document_id: uuid.UUID | None
    certificate_ids: tuple[uuid.UUID, ...]
    # The earliest expiry among them (None = none of them expires).
    valid_to: date | None
    created_at: datetime


def coverage(
    line_products: Sequence[uuid.UUID | None],
    certificates: Sequence[CertificateFact],
    *,
    on: date,
    destination: str | None,
) -> list[Covered]:
    """Requirement codes covered by product certificates for a shipment's goods lines."""
    if not line_products or any(p is None for p in line_products):
        return []
    products = {p for p in line_products if p is not None}
    usable = [
        c
        for c in certificates
        if c.product_id in products
        and valid_on(c.valid_from, c.valid_to, on)
        and accepted_in(c.markets, destination)
    ]
    out: list[Covered] = []
    for cert_type in CertificateType:
        codes = REQUIREMENT_CODES[cert_type]
        if not codes:
            continue
        best: dict[uuid.UUID, CertificateFact] = {}
        for c in usable:
            if c.certificate_type != cert_type.value:
                continue
            held = best.get(c.product_id)
            # Per product, the one that lasts longest (no expiry lasts longest).
            if held is None or _lasts(c) > _lasts(held):
                best[c.product_id] = c
        if set(best) != products:
            continue
        chosen = sorted(best.values(), key=lambda c: (_lasts(c), str(c.id)))
        first = chosen[0]
        for code in codes:
            out.append(
                Covered(
                    document_type_code=code,
                    document_id=first.document_id,
                    certificate_ids=tuple(c.id for c in chosen),
                    valid_to=first.valid_to,
                    created_at=max(c.created_at for c in chosen),
                )
            )
    return out


def _lasts(c: CertificateFact) -> date:
    return c.valid_to or date.max
