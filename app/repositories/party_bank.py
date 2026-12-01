"""Party bank account data access (tenant-scoped by RLS). Rows are loaded as entities so the ORM
events decrypt them (ADR 0067)."""

from __future__ import annotations

import builtins
import uuid

from sqlalchemy import select, update

from app.models.party_bank import PartyBankAccount
from app.repositories.base import BaseRepository


class PartyBankAccountRepository(BaseRepository[PartyBankAccount]):
    model = PartyBankAccount

    async def for_party(
        self, party_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[PartyBankAccount]:
        stmt = select(PartyBankAccount).where(PartyBankAccount.party_id == party_id)
        if not include_archived:
            stmt = stmt.where(PartyBankAccount.archived_at.is_(None))
        stmt = stmt.order_by(
            PartyBankAccount.is_default.desc(), PartyBankAccount.currency, PartyBankAccount.id
        )
        return list((await self.db.execute(stmt)).scalars())

    async def get_for_party(
        self, party_id: uuid.UUID, account_id: uuid.UUID, *, lock: bool = False
    ) -> PartyBankAccount | None:
        stmt = select(PartyBankAccount).where(
            PartyBankAccount.id == account_id,
            PartyBankAccount.party_id == party_id,
            PartyBankAccount.archived_at.is_(None),
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_any(self, account_id: uuid.UUID) -> PartyBankAccount | None:
        """Archived or not (approval guards report an archived payee precisely)."""
        stmt = select(PartyBankAccount).where(PartyBankAccount.id == account_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def clear_default(
        self, party_id: uuid.UUID, currency: str, *, keep: uuid.UUID | None = None
    ) -> None:
        stmt = (
            update(PartyBankAccount)
            .where(
                PartyBankAccount.party_id == party_id,
                PartyBankAccount.currency == currency,
                PartyBankAccount.is_default.is_(True),
            )
            .values(is_default=False)
        )
        if keep is not None:
            stmt = stmt.where(PartyBankAccount.id != keep)
        await self.db.execute(stmt.execution_options(synchronize_session="fetch"))
