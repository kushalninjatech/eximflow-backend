"""Onboarding imports (ADR 0724): batches, their files and the records proposed from them.

The session is tenant-scoped (`tenant_session`); RLS filters every statement. Bank proposals'
`values`, `edits` and `evidence` are ciphertext in the database: never filter on them.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, String, func, literal, select, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from app.core.onboarding_constants import FileStatus, ProposalKind, ProposalStatus
from app.core.pagination import CursorValue
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.company import CompanyBankAccount, CompanyRegistration
from app.models.numbering import NumberingSeries
from app.models.onboarding_import import (
    OnboardingImport,
    OnboardingImportFile,
    OnboardingProposal,
)
from app.models.party import Party
from app.models.product import Product
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.base import BaseRepository


class OnboardingImportRepository(BaseRepository[OnboardingImport]):
    model = OnboardingImport

    async def get_locked(self, id: uuid.UUID) -> OnboardingImport | None:
        return await self.get_for_update(id)

    async def page(
        self,
        stmt: Select[OnboardingImport] | None = None,
        *,
        sort: Sequence[InstrumentedAttribute[CursorValue]] = (),
        cursor: str | None = None,
        limit: int | None = None,
        descending: bool = False,
    ) -> tuple[builtins.list[OnboardingImport], str | None]:
        """`page(cursor=…, limit=…)`: the workspace's batches, newest first. With a statement it
        is the generic keyset page of `BaseRepository`."""
        if stmt is None:
            return await super().page(
                select(OnboardingImport),
                sort=[OnboardingImport.created_at, OnboardingImport.id],
                cursor=cursor,
                limit=limit,
                descending=True,
            )
        return await super().page(
            stmt, sort=sort, cursor=cursor, limit=limit, descending=descending
        )

    async def add_cost(self, id: uuid.UUID, amount: Decimal) -> Decimal | None:
        """Adds `amount` in one statement (concurrent readers can't lose an addition); returns
        the new total, or None when the batch doesn't exist. Loaded objects are not refreshed."""
        stmt = (
            update(OnboardingImport)
            .where(OnboardingImport.id == id)
            .values(cost_usd=OnboardingImport.cost_usd + amount)
            .returning(OnboardingImport.cost_usd)
            .execution_options(synchronize_session=False)
        )
        total: Decimal | None = (await self.db.execute(stmt)).scalar_one_or_none()
        return total


class OnboardingFileRepository(BaseRepository[OnboardingImportFile]):
    model = OnboardingImportFile

    async def for_batch(
        self,
        onboarding_import_id: uuid.UUID,
        *,
        statuses: Collection[FileStatus] | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[builtins.list[OnboardingImportFile], str | None]:
        """The batch's files in upload order; only `statuses` when given."""
        stmt = select(OnboardingImportFile).where(
            OnboardingImportFile.onboarding_import_id == onboarding_import_id
        )
        if statuses:
            stmt = stmt.where(OnboardingImportFile.status.in_([s.value for s in statuses]))
        return await self.page(
            stmt,
            sort=[OnboardingImportFile.created_at, OnboardingImportFile.id],
            cursor=cursor,
            limit=limit,
        )

    async def by_sha(
        self, onboarding_import_id: uuid.UUID, file_sha256: str
    ) -> OnboardingImportFile | None:
        stmt = select(OnboardingImportFile).where(
            OnboardingImportFile.onboarding_import_id == onboarding_import_id,
            OnboardingImportFile.file_sha256 == file_sha256,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def counts(self, onboarding_import_id: uuid.UUID) -> dict[FileStatus, int]:
        """Files per status (every status present, zero when none)."""
        stmt = (
            select(OnboardingImportFile.status, func.count())
            .where(OnboardingImportFile.onboarding_import_id == onboarding_import_id)
            .group_by(OnboardingImportFile.status)
        )
        found = {FileStatus(s): int(n) for s, n in (await self.db.execute(stmt)).all()}
        return {s: found.get(s, 0) for s in FileStatus}

    async def claim(self, file_id: uuid.UUID) -> OnboardingImportFile | None:
        """Moves a `queued` file to `reading` and counts the attempt, in one statement; None when
        the file isn't queued (another worker has it, or it was read already)."""
        stmt = (
            update(OnboardingImportFile)
            .where(
                OnboardingImportFile.id == file_id,
                OnboardingImportFile.status == FileStatus.QUEUED.value,
            )
            .values(
                status=FileStatus.READING.value,
                attempts=OnboardingImportFile.attempts + 1,
            )
            .returning(OnboardingImportFile)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


class OnboardingProposalRepository(BaseRepository[OnboardingProposal]):
    model = OnboardingProposal

    async def get_locked(self, id: uuid.UUID) -> OnboardingProposal | None:
        return await self.get_for_update(id)

    async def add_many(self, rows: Sequence[OnboardingProposal]) -> None:
        self.db.add_all(rows)
        await self.db.flush()

    async def for_batch(
        self,
        onboarding_import_id: uuid.UUID,
        *,
        kinds: Collection[ProposalKind] | None = None,
        statuses: Collection[ProposalStatus] | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> tuple[builtins.list[OnboardingProposal], str | None]:
        """The batch's proposals in creation order; only `kinds` / `statuses` when given."""
        stmt = select(OnboardingProposal).where(
            OnboardingProposal.onboarding_import_id == onboarding_import_id
        )
        if kinds:
            stmt = stmt.where(OnboardingProposal.kind.in_([k.value for k in kinds]))
        if statuses:
            stmt = stmt.where(OnboardingProposal.status.in_([s.value for s in statuses]))
        return await self.page(
            stmt,
            sort=[OnboardingProposal.created_at, OnboardingProposal.id],
            cursor=cursor,
            limit=limit,
        )

    async def raw_for_batch(
        self, onboarding_import_id: uuid.UUID
    ) -> builtins.list[OnboardingProposal]:
        """Every `raw` proposal of the batch (what consolidation folds), oldest first."""
        stmt = (
            select(OnboardingProposal)
            .where(
                OnboardingProposal.onboarding_import_id == onboarding_import_id,
                OnboardingProposal.status == ProposalStatus.RAW.value,
            )
            .order_by(OnboardingProposal.created_at, OnboardingProposal.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def counts(
        self, onboarding_import_id: uuid.UUID
    ) -> dict[tuple[ProposalKind, ProposalStatus], int]:
        """Proposals per (kind, status); pairs with none are left out."""
        stmt = (
            select(OnboardingProposal.kind, OnboardingProposal.status, func.count())
            .where(OnboardingProposal.onboarding_import_id == onboarding_import_id)
            .group_by(OnboardingProposal.kind, OnboardingProposal.status)
        )
        return {
            (ProposalKind(k), ProposalStatus(s)): int(n)
            for k, s, n in (await self.db.execute(stmt)).all()
        }

    async def record_labels(
        self, refs: Collection[tuple[str, uuid.UUID]]
    ) -> dict[tuple[str, uuid.UUID], str]:
        """The display name of each (record type, id) a proposal links to or created, in one
        statement (#1044). RLS hides other workspaces' records; a record not found, or of a type
        not known here, is left out."""
        wanted: dict[str, set[uuid.UUID]] = {}
        for record_type, record_id in refs:
            wanted.setdefault(record_type, set()).add(record_id)
        parts: list[Select[Any]] = []
        for record_type, ids in sorted(wanted.items()):
            source = _LABEL_SOURCES.get(record_type)
            if source is None:
                continue
            id_col, label = source
            parts.append(
                select(
                    literal(record_type, String).label("record_type"),
                    id_col.label("record_id"),
                    label.label("label"),
                ).where(id_col.in_(sorted(ids)))
            )
        if not parts:
            return {}
        stmt = parts[0] if len(parts) == 1 else union_all(*parts)
        rows = (await self.db.execute(stmt)).all()
        return {(str(t), rid): str(lbl) for t, rid, lbl in rows if lbl}


# The column that names each record type a proposal links to (the same labels accepting returns).
_LABEL_SOURCES: dict[str, tuple[Any, Any]] = {
    ProposalKind.PARTY.value: (Party.id, Party.legal_name),
    ProposalKind.PRODUCT.value: (Product.id, Product.name),
    ProposalKind.COMPANY_REGISTRATION.value: (
        CompanyRegistration.id,
        CompanyRegistration.type_code + literal(" ") + CompanyRegistration.number,
    ),
    ProposalKind.COMPANY_BANK_ACCOUNT.value: (CompanyBankAccount.id, CompanyBankAccount.label),
    ProposalKind.NUMBERING_SERIES.value: (NumberingSeries.id, NumberingSeries.key),
}


@dataclass(frozen=True)
class OnboardingRepositories:
    imports: OnboardingImportRepository
    files: OnboardingFileRepository
    proposals: OnboardingProposalRepository
    audit: AuditRepository
    events: EventRepository

    @classmethod
    def on(cls, session: AsyncSession) -> OnboardingRepositories:
        return cls(
            imports=OnboardingImportRepository(session),
            files=OnboardingFileRepository(session),
            proposals=OnboardingProposalRepository(session),
            audit=AuditRepository(session),
            events=EventRepository(session),
        )


@asynccontextmanager
async def onboarding_repositories(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[OnboardingRepositories]:
    """The onboarding repositories on one tenant transaction (commits on success)."""
    async with tenant_session(ctx, factory) as session:
        yield OnboardingRepositories.on(session)
