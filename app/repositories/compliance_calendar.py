"""Read-only data access for the compliance calendar (CMP-01): one bounded query per source.

Each query returns the live rows whose date falls in the window, soonest first, at most
`SOURCE_LIMIT` of them. Tenant isolation is RLS; members limited to some entities get the
entity filter on the entity-scoped sources like everywhere else.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.payment_constants import IncentiveStatus, RealisationStatus
from app.models.company import CompanyRegistration
from app.models.party import Party
from app.models.party_kyc import PartyKycDocument
from app.models.payments import IncentiveClaim, Invoice, RealisationRecord
from app.models.product import Product
from app.models.quality import ProductCertificate

SOURCE_LIMIT = 500

# A claim in any of these states has nothing left to file or collect.
CLOSED_CLAIM_STATUSES = (
    IncentiveStatus.RECEIVED.value,
    IncentiveStatus.REJECTED.value,
    IncentiveStatus.EXPIRED.value,
)


@dataclass(frozen=True, slots=True)
class RegistrationDue:
    id: uuid.UUID
    country: str
    type_code: str
    number: str
    due_on: date


@dataclass(frozen=True, slots=True)
class CertificateDue:
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    certificate_type: str
    due_on: date


@dataclass(frozen=True, slots=True)
class KycDue:
    id: uuid.UUID
    party_id: uuid.UUID
    party_name: str
    kind: str
    due_on: date


@dataclass(frozen=True, slots=True)
class ClaimDue:
    id: uuid.UUID
    pack_code: str
    programme_code: str
    declaration_ref: str | None
    due_on: date


@dataclass(frozen=True, slots=True)
class RealisationDue:
    id: uuid.UUID
    invoice_ref: str | None
    due_on: date


class ComplianceCalendarRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def registrations(self, start: date, end: date) -> list[RegistrationDue]:
        r = CompanyRegistration
        stmt = (
            select(r.id, r.country, r.type_code, r.number, r.valid_to)
            .where(r.archived_at.is_(None), r.valid_to.is_not(None), r.valid_to.between(start, end))
            .order_by(r.valid_to, r.id)
            .limit(SOURCE_LIMIT)
        )
        rows = (await self.db.execute(stmt)).all()
        return [RegistrationDue(i, c, t, n, d) for i, c, t, n, d in rows if d is not None]

    async def certificates(self, start: date, end: date) -> list[CertificateDue]:
        c = ProductCertificate
        stmt = (
            select(c.id, c.product_id, Product.name, c.certificate_type, c.valid_to)
            .join(Product, Product.id == c.product_id)
            .where(
                c.archived_at.is_(None),
                Product.archived_at.is_(None),
                c.valid_to.is_not(None),
                c.valid_to.between(start, end),
            )
            .order_by(c.valid_to, c.id)
            .limit(SOURCE_LIMIT)
        )
        rows = (await self.db.execute(stmt)).all()
        return [CertificateDue(i, p, n, t, d) for i, p, n, t, d in rows if d is not None]

    async def kyc_documents(self, start: date, end: date) -> list[KycDue]:
        k = PartyKycDocument
        stmt = (
            select(k.id, k.party_id, Party.legal_name, Party.display_name, k.kind, k.expires_on)
            .join(Party, Party.id == k.party_id)
            .where(
                k.archived_at.is_(None),
                Party.archived_at.is_(None),
                k.expires_on.is_not(None),
                k.expires_on.between(start, end),
            )
            .order_by(k.expires_on, k.id)
            .limit(SOURCE_LIMIT)
        )
        rows = (await self.db.execute(stmt)).all()
        return [KycDue(i, p, d or legal, kind, due) for i, p, legal, d, kind, due in rows if due]

    async def claims(self, start: date, end: date) -> list[ClaimDue]:
        c = IncentiveClaim
        stmt = (
            select(c.id, c.pack_code, c.programme_code, c.declaration_ref, c.claim_deadline)
            .where(
                c.claim_deadline.is_not(None),
                c.claim_deadline.between(start, end),
                c.status.not_in(CLOSED_CLAIM_STATUSES),
            )
            .order_by(c.claim_deadline, c.id)
            .limit(SOURCE_LIMIT)
        )
        rows = (await self.db.execute(stmt)).all()
        return [ClaimDue(i, p, g, ref, d) for i, p, g, ref, d in rows if d is not None]

    async def realisations(self, start: date, end: date) -> list[RealisationDue]:
        r = RealisationRecord
        stmt = (
            select(r.id, Invoice.ref, r.deadline)
            .join(Invoice, Invoice.id == r.invoice_id)
            .where(
                r.status == RealisationStatus.OPEN.value,
                r.deadline.is_not(None),
                r.deadline.between(start, end),
            )
            .order_by(r.deadline, r.id)
            .limit(SOURCE_LIMIT)
        )
        rows = (await self.db.execute(stmt)).all()
        return [RealisationDue(i, ref, d) for i, ref, d in rows if d is not None]
