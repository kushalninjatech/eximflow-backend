"""Merging a duplicate party into the survivor (ADR 0131): every reference re-pointed in the
caller's transaction.

References are discovered from the schema (SQLAlchemy metadata): every foreign key to
`parties.id`, so a table another module adds later is merged without a change here. Polymorphic
references (`subject_type`/`subject_id` and `record_type`/`record_id` pairs naming a party),
memory items scoped to the party and intake's commitments follow. History (`audit_log`,
`domain_events`) and in-flight side effects (`outbox`, `timers`) keep the old id.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Column, Table, exists, func, select, update
from sqlalchemy.orm import aliased

from app.db.base import Base
from app.db.entities import ENTITY_SCOPE_OPTION
from app.models.company import PaymentTerm
from app.models.credit import PartyCreditLimit
from app.models.entity import LegalEntity
from app.models.file_link import FileLink
from app.models.memory import MemoryItem
from app.models.party import Contact, Party, PartyAddress
from app.models.party_bank import PartyBankAccount
from app.models.party_document_requirement import PartyDocumentRequirement
from app.models.party_merge import PartyMerge
from app.models.price_list import PriceList, PriceListBuyer
from app.repositories.base import BaseRepository

# Handled on their own: the redirect itself and the merge records.
_SKIP_FK = frozenset(
    {
        ("parties", "merged_into_id"),
        ("party_merges", "source_party_id"),
        ("party_merges", "target_party_id"),
    }
)
# History and in-flight side effects keep the id they were written with.
_SKIP_POLYMORPHIC = frozenset({"audit_log", "domain_events", "outbox", "timers"})
_PAIRS = (("subject_type", "subject_id"), ("record_type", "record_id"))
# Party references without a foreign key (intake's commitments, ADR 0050).
_LOOSE = (("commitments", "party_id"),)


@dataclass(frozen=True)
class Reference:
    table: str
    column: str
    # For a polymorphic pair: the type column whose value must be "party".
    type_column: str | None = None

    @property
    def key(self) -> str:
        return f"{self.table}.{self.column}"


def party_references() -> builtins.list[Reference]:
    """Every column that can name a party, from the schema."""
    out: builtins.list[Reference] = []
    for table in sorted(Base.metadata.tables.values(), key=lambda t: t.name):
        for column in table.c:
            for fk in column.foreign_keys:
                if fk.column.table.name == "parties" and (table.name, column.name) not in _SKIP_FK:
                    out.append(Reference(table.name, column.name))
        if table.name in _SKIP_POLYMORPHIC:
            continue
        for type_col, id_col in _PAIRS:
            if type_col in table.c and id_col in table.c:
                out.append(Reference(table.name, id_col, type_col))
    out += [Reference(t, c) for t, c in _LOOSE if t in Base.metadata.tables]
    return out


def _table(name: str) -> Table:
    return Base.metadata.tables[name]


def _where(ref: Reference, party_id: uuid.UUID) -> builtins.list[object]:
    table = _table(ref.table)
    column: Column[uuid.UUID] = table.c[ref.column]
    conditions: builtins.list[object] = [column == party_id]
    if ref.type_column is not None:
        conditions.append(table.c[ref.type_column] == "party")
    return conditions


@dataclass(frozen=True)
class Conflict:
    code: str
    params: dict[str, str]


class PartyMergeRepository(BaseRepository[PartyMerge]):
    model = PartyMerge

    async def lock_pair(self, a: uuid.UUID, b: uuid.UUID) -> dict[uuid.UUID, Party]:
        """Both parties under a row lock, in id order (two merges never deadlock)."""
        out: dict[uuid.UUID, Party] = {}
        for party_id in sorted({a, b}):
            party = await self.db.get(Party, party_id, with_for_update=True)
            if party is not None:
                out[party.id] = party
        return out

    async def refresh_party(self, party: Party) -> None:
        await self.db.refresh(party)

    async def parties(self, a: uuid.UUID, b: uuid.UUID) -> dict[uuid.UUID, Party]:
        stmt = select(Party).where(Party.id.in_([a, b]))
        return {p.id: p for p in (await self.db.execute(stmt)).scalars()}

    async def count_references(self, party_id: uuid.UUID) -> dict[str, int]:
        counts: dict[str, int] = {}
        for ref in party_references():
            stmt = (
                select(func.count())
                .select_from(_table(ref.table))
                .where(*_where(ref, party_id))  # type: ignore[arg-type]
                .execution_options(**{ENTITY_SCOPE_OPTION: False})
            )
            n = int((await self.db.execute(stmt)).scalar_one())
            if n:
                counts[ref.key] = counts.get(ref.key, 0) + n
        memory = await self.db.execute(
            select(func.count(MemoryItem.id)).where(
                MemoryItem.scope == "party", MemoryItem.scope_id == party_id
            )
        )
        if n := int(memory.scalar_one()):
            counts["memory_items.scope_id"] = n
        return counts

    async def repoint(self, source: uuid.UUID, target: uuid.UUID) -> dict[str, int]:
        """Move every reference of `source` to `target`; returns the rows moved per column."""
        moved: dict[str, int] = {}
        for ref in party_references():
            table = _table(ref.table)
            stmt = (
                update(table)
                .where(*_where(ref, source))  # type: ignore[arg-type]
                .values({ref.column: target})
                .execution_options(synchronize_session=False)
            )
            result = await self.db.execute(stmt)
            if result.rowcount:  # type: ignore[attr-defined]
                moved[ref.key] = moved.get(ref.key, 0) + int(result.rowcount)  # type: ignore[attr-defined]
        memory = await self.db.execute(
            update(MemoryItem)
            .where(MemoryItem.scope == "party", MemoryItem.scope_id == source)
            # Re-embedded with the survivor's id by the nightly consolidation (ADR 0060).
            .values(scope_id=target, indexed_at=None)
            .execution_options(synchronize_session=False)
        )
        if memory.rowcount:  # type: ignore[attr-defined]
            moved["memory_items.scope_id"] = int(memory.rowcount)  # type: ignore[attr-defined]
        # Redirects stay flat: parties merged into the duplicate now point at the survivor.
        await self.db.execute(
            update(Party)
            .where(Party.merged_into_id == source)
            .values(merged_into_id=target)
            .execution_options(synchronize_session=False)
        )
        await self.db.execute(
            update(PartyMerge)
            .where(PartyMerge.target_party_id == source)
            .values(target_party_id=target)
            .execution_options(synchronize_session=False)
        )
        return moved

    # ---------------------------------------------------------------- children with conflicts

    async def contacts(self, party_id: uuid.UUID) -> builtins.list[Contact]:
        stmt = select(Contact).where(Contact.party_id == party_id, Contact.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())

    async def addresses(self, party_id: uuid.UUID) -> builtins.list[PartyAddress]:
        stmt = select(PartyAddress).where(
            PartyAddress.party_id == party_id, PartyAddress.archived_at.is_(None)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def bank_accounts(self, party_id: uuid.UUID) -> builtins.list[PartyBankAccount]:
        """Live accounts, decrypted by the ORM events (ADR 0067)."""
        stmt = select(PartyBankAccount).where(
            PartyBankAccount.party_id == party_id, PartyBankAccount.archived_at.is_(None)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def document_rules(self, party_id: uuid.UUID) -> builtins.list[PartyDocumentRequirement]:
        stmt = select(PartyDocumentRequirement).where(
            PartyDocumentRequirement.party_id == party_id,
            PartyDocumentRequirement.archived_at.is_(None),
        )
        return list((await self.db.execute(stmt)).scalars())

    async def credit_limits(self, party_id: uuid.UUID) -> builtins.list[PartyCreditLimit]:
        stmt = select(PartyCreditLimit).where(
            PartyCreditLimit.party_id == party_id, PartyCreditLimit.archived_at.is_(None)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def price_list_links(
        self, party_id: uuid.UUID
    ) -> builtins.list[tuple[PriceListBuyer, str]]:
        stmt = (
            select(PriceListBuyer, PriceList.ref)
            .join(PriceList, PriceList.id == PriceListBuyer.price_list_id)
            .where(PriceListBuyer.party_id == party_id)
        )
        return [(row[0], str(row[1])) for row in (await self.db.execute(stmt)).all()]

    async def delete_price_list_links(self, ids: Sequence[uuid.UUID]) -> None:
        for link_id in ids:
            link = await self.db.get(PriceListBuyer, link_id)
            if link is not None:
                await self.db.delete(link)
        await self.db.flush()

    def _duplicate_links(self, source: uuid.UUID, target: uuid.UUID) -> Any:
        theirs = aliased(FileLink)
        return (
            FileLink.subject_type == "party",
            FileLink.subject_id == source,
            FileLink.archived_at.is_(None),
            exists().where(
                theirs.subject_type == "party",
                theirs.subject_id == target,
                theirs.archived_at.is_(None),
                theirs.document_id == FileLink.document_id,
            ),
        )

    async def duplicate_file_links(self, source: uuid.UUID, target: uuid.UUID) -> int:
        """Files linked to both parties (the same document): one link survives."""
        stmt = select(func.count(FileLink.id)).where(*self._duplicate_links(source, target))
        return int((await self.db.execute(stmt)).scalar_one())

    async def archive_duplicate_file_links(
        self, source: uuid.UUID, target: uuid.UUID, at: datetime
    ) -> int:
        stmt = (
            update(FileLink)
            .where(*self._duplicate_links(source, target))
            .values(archived_at=at)
            .execution_options(synchronize_session=False)
        )
        result = await self.db.execute(stmt)
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def entity_of_party(self, party_id: uuid.UUID) -> LegalEntity | None:
        stmt = select(LegalEntity).where(
            LegalEntity.party_id == party_id, LegalEntity.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def payment_term_live(self, term_id: uuid.UUID) -> bool:
        stmt = select(PaymentTerm.id).where(
            PaymentTerm.id == term_id, PaymentTerm.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def record(
        self,
        *,
        tenant_id: uuid.UUID,
        source: uuid.UUID,
        target: uuid.UUID,
        actor: uuid.UUID | None,
        at: datetime,
        field_choices: dict[str, str],
        moved: dict[str, int],
        conflicts: builtins.list[dict[str, object]],
    ) -> PartyMerge:
        return await self.add(
            PartyMerge(
                tenant_id=tenant_id,
                source_party_id=source,
                target_party_id=target,
                merged_by=actor,
                merged_at=at,
                field_choices=field_choices,
                moved=moved,
                conflicts=conflicts,
            )
        )
