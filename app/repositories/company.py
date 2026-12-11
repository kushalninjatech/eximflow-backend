"""Company setup data access: registrations, company bank accounts, payment terms and the
approval-limit settings (tenant-scoped by RLS).

Bank accounts are loaded as entities so the ORM events decrypt them (ADR 0067); never select their
encrypted columns on their own.
"""

from __future__ import annotations

import builtins
import uuid
from datetime import date

from sqlalchemy import ColumnElement, func, or_, select, update

from app.core.refund_account_constants import RefundAccountStatus
from app.models.company import (
    ApprovalLimitSettings,
    CompanyBankAccount,
    CompanyRegistration,
    PaymentTerm,
)
from app.models.document import Document
from app.models.party import Party
from app.repositories.base import BaseRepository
from app.repositories.entity import current_entity_id


class CompanyRegistrationRepository(BaseRepository[CompanyRegistration]):
    model = CompanyRegistration

    async def clear_primary(
        self,
        *,
        entity_id: uuid.UUID | ColumnElement[uuid.UUID],
        country: str,
        type_code: str,
        except_id: uuid.UUID | None = None,
        updated_by: uuid.UUID | None = None,
    ) -> builtins.list[CompanyRegistration]:
        """Unmark the entity's other live primary registrations of this type; returns them
        (each version bumped) so the caller can audit the change."""
        stmt = (
            select(CompanyRegistration)
            .where(
                CompanyRegistration.entity_id == entity_id,
                CompanyRegistration.country == country,
                CompanyRegistration.type_code == type_code,
                CompanyRegistration.is_primary.is_(True),
                CompanyRegistration.archived_at.is_(None),
            )
            .order_by(CompanyRegistration.id)
            .with_for_update()
        )
        if except_id is not None:
            stmt = stmt.where(CompanyRegistration.id != except_id)
        rows = builtins.list((await self.db.execute(stmt)).scalars().all())
        for row in rows:
            row.is_primary = False
            row.version += 1
            row.updated_by = updated_by
        if rows:
            await self.db.flush()
            for row in rows:
                await self.db.refresh(row)
        return rows

    async def get_live(
        self, registration_id: uuid.UUID, *, lock: bool = False
    ) -> CompanyRegistration | None:
        stmt = select(CompanyRegistration).where(
            CompanyRegistration.id == registration_id, CompanyRegistration.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        type_code: str | None,
        country: str | None,
        expiring_before: date | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
        entity_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> tuple[builtins.list[CompanyRegistration], str | None]:
        stmt = select(CompanyRegistration)
        if not include_archived:
            stmt = stmt.where(CompanyRegistration.archived_at.is_(None))
        if entity_id is not None:
            stmt = stmt.where(CompanyRegistration.entity_id == entity_id)
        if location_id is not None:
            stmt = stmt.where(CompanyRegistration.location_id == location_id)
        if type_code:
            stmt = stmt.where(CompanyRegistration.type_code == type_code)
        if country:
            stmt = stmt.where(CompanyRegistration.country == country)
        if expiring_before is not None:
            stmt = stmt.where(CompanyRegistration.valid_to <= expiring_before)
        return await self.page(
            stmt,
            sort=[CompanyRegistration.type_code, CompanyRegistration.id],
            cursor=cursor,
            limit=limit,
        )

    async def live_of_type(
        self,
        country: str,
        type_code: str,
        *,
        exclude: uuid.UUID | None = None,
        entity_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> builtins.list[CompanyRegistration]:
        """Live registrations of a type; with `entity_id`, of that entity and the same location
        (single-instance types are single per entity and location, ADR 0130 §1)."""
        stmt = select(CompanyRegistration).where(
            CompanyRegistration.archived_at.is_(None),
            CompanyRegistration.country == country,
            CompanyRegistration.type_code == type_code,
        )
        if entity_id is not None:
            stmt = stmt.where(
                CompanyRegistration.entity_id == entity_id,
                CompanyRegistration.location_id.is_(None)
                if location_id is None
                else CompanyRegistration.location_id == location_id,
            )
        if exclude is not None:
            stmt = stmt.where(CompanyRegistration.id != exclude)
        return list((await self.db.execute(stmt)).scalars())

    async def document_exists(self, document_id: uuid.UUID) -> bool:
        stmt = select(Document.id).where(Document.id == document_id)
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def live_on(
        self, country: str, on: date, *, entity_id: uuid.UUID | None = None
    ) -> builtins.list[CompanyRegistration]:
        """Registrations of `country` in force on `on` (no dates = always), oldest first: of
        `entity_id`, else of the caller's entity (ADR 0130)."""
        stmt = (
            select(CompanyRegistration)
            .where(
                CompanyRegistration.archived_at.is_(None),
                CompanyRegistration.country == country,
                or_(CompanyRegistration.valid_from.is_(None), CompanyRegistration.valid_from <= on),
                or_(CompanyRegistration.valid_to.is_(None), CompanyRegistration.valid_to >= on),
                CompanyRegistration.entity_id
                == (entity_id if entity_id is not None else current_entity_id()),
            )
            .order_by(CompanyRegistration.type_code, CompanyRegistration.created_at)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def printable(
        self, *, entity_id: uuid.UUID | None = None
    ) -> builtins.list[CompanyRegistration]:
        """Live registrations marked to print as the seller's ids, in a stable order: of
        `entity_id`, else of the caller's entity (ADR 0130)."""
        stmt = (
            select(CompanyRegistration)
            .where(
                CompanyRegistration.archived_at.is_(None),
                CompanyRegistration.print_on_documents.is_(True),
                CompanyRegistration.location_id.is_(None),
                CompanyRegistration.entity_id
                == (entity_id if entity_id is not None else current_entity_id()),
            )
            .order_by(CompanyRegistration.type_code, CompanyRegistration.created_at)
        )
        return list((await self.db.execute(stmt)).scalars())


class CompanyBankAccountRepository(BaseRepository[CompanyBankAccount]):
    model = CompanyBankAccount

    async def get_live(
        self, account_id: uuid.UUID, *, lock: bool = False
    ) -> CompanyBankAccount | None:
        stmt = select(CompanyBankAccount).where(
            CompanyBankAccount.id == account_id, CompanyBankAccount.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        currency: str | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
        entity_id: uuid.UUID | None = None,
    ) -> tuple[builtins.list[CompanyBankAccount], str | None]:
        stmt = select(CompanyBankAccount)
        if not include_archived:
            stmt = stmt.where(CompanyBankAccount.archived_at.is_(None))
        if entity_id is not None:
            stmt = stmt.where(CompanyBankAccount.entity_id == entity_id)
        if currency:
            stmt = stmt.where(CompanyBankAccount.currency == currency)
        return await self.page(
            stmt,
            sort=[CompanyBankAccount.currency, CompanyBankAccount.label, CompanyBankAccount.id],
            cursor=cursor,
            limit=limit,
        )

    async def default_for(
        self, currency: str, *, entity_id: uuid.UUID | None = None
    ) -> CompanyBankAccount | None:
        """The default account of a currency of `entity_id`, else of the caller's entity (one
        default per entity and currency, ADR 0130 §1)."""
        stmt = select(CompanyBankAccount).where(
            CompanyBankAccount.archived_at.is_(None),
            CompanyBankAccount.is_default.is_(True),
            CompanyBankAccount.currency == currency,
            CompanyBankAccount.entity_id
            == (entity_id if entity_id is not None else current_entity_id()),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def clear_default(
        self,
        currency: str,
        *,
        keep: uuid.UUID | None = None,
        entity_id: uuid.UUID | None = None,
    ) -> None:
        stmt = (
            update(CompanyBankAccount)
            .where(
                CompanyBankAccount.currency == currency,
                CompanyBankAccount.is_default.is_(True),
                CompanyBankAccount.entity_id
                == (entity_id if entity_id is not None else current_entity_id()),
            )
            .values(is_default=False)
        )
        if keep is not None:
            stmt = stmt.where(CompanyBankAccount.id != keep)
        await self.db.execute(stmt.execution_options(synchronize_session="fetch"))

    # --- #880 refund account
    async def refund_accounts(
        self, entity_id: uuid.UUID, *, currency: str | None = None
    ) -> builtins.list[CompanyBankAccount]:
        """The entity's live accounts registered for refunds (status other than `none`), of
        `currency` when given."""
        stmt = select(CompanyBankAccount).where(
            CompanyBankAccount.entity_id == entity_id,
            CompanyBankAccount.archived_at.is_(None),
            CompanyBankAccount.refund_account_status != RefundAccountStatus.NONE.value,
        )
        if currency is not None:
            stmt = stmt.where(CompanyBankAccount.currency == currency)
        return list((await self.db.execute(stmt.order_by(CompanyBankAccount.id))).scalars())

    # --- end #880


class PaymentTermRepository(BaseRepository[PaymentTerm]):
    model = PaymentTerm

    async def get_live(self, term_id: uuid.UUID, *, lock: bool = False) -> PaymentTerm | None:
        stmt = select(PaymentTerm).where(
            PaymentTerm.id == term_id, PaymentTerm.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_name(self, name: str, *, exclude: uuid.UUID | None = None) -> PaymentTerm | None:
        stmt = select(PaymentTerm).where(
            PaymentTerm.archived_at.is_(None), func.lower(PaymentTerm.name) == name.strip().lower()
        )
        if exclude is not None:
            stmt = stmt.where(PaymentTerm.id != exclude)
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()

    async def search(
        self,
        *,
        q: str | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[PaymentTerm], str | None]:
        stmt = select(PaymentTerm)
        if not include_archived:
            stmt = stmt.where(PaymentTerm.archived_at.is_(None))
        if q:
            stmt = stmt.where(PaymentTerm.name.ilike(f"%{q.strip()}%"))
        return await self.page(
            stmt, sort=[PaymentTerm.name, PaymentTerm.id], cursor=cursor, limit=limit
        )

    async def default_for_party(self, party_id: uuid.UUID) -> uuid.UUID | None:
        stmt = (
            select(Party.payment_term_id)
            .join(PaymentTerm, PaymentTerm.id == Party.payment_term_id)
            .where(Party.id == party_id, PaymentTerm.archived_at.is_(None))
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def parties_using(
        self, term_id: uuid.UUID, *, sample: int = 5
    ) -> tuple[int, builtins.list[str]]:
        """How many live parties default to the term, and the first few names (A-Z)."""
        where = (Party.payment_term_id == term_id, Party.archived_at.is_(None))
        count = int(
            (await self.db.execute(select(func.count(Party.id)).where(*where))).scalar_one()
        )
        if count == 0:
            return 0, []
        names = select(Party.legal_name).where(*where).order_by(Party.legal_name).limit(sample)
        return count, [str(n) for n in (await self.db.execute(names)).scalars()]


class ApprovalLimitSettingsRepository(BaseRepository[ApprovalLimitSettings]):
    model = ApprovalLimitSettings

    async def current(self, *, lock: bool = False) -> ApprovalLimitSettings | None:
        stmt = select(ApprovalLimitSettings)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()
