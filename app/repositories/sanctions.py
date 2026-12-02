"""Sanctions and denied-party screening data access (ADRs 0234, 0235).

`ScreeningListRepository` reads and maintains the global list tables (no tenant: they hold only
the publishers' lists). The others are tenant-scoped under RLS.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import delete, func, insert, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.constants import TenantStatus
from app.core.screening_constants import (
    DECIDED_STATUSES,
    HOLDING_STATUSES,
    ListVersionStatus,
    MatchStatus,
)
from app.db.rls import SCREENING_LISTS_ROLE
from app.models.document import Document
from app.models.orders import PurchaseOrder, SalesOrder, SalesOrderLine
from app.models.party import Party
from app.models.sanctions import (
    Screening,
    ScreeningListEntry,
    ScreeningListName,
    ScreeningListVersion,
    ScreeningMatch,
)
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository

INSERT_CHUNK: Final = 2000
# Trigram similarity a listed name needs to be considered at all (the matcher decides).
TRIGRAM_THRESHOLD: Final = "0.5"


@dataclass(frozen=True)
class CandidateName:
    """A listed name the index preselected, with its entry and version."""

    name: str
    kind: str
    strength: str
    entry_id: uuid.UUID
    source_ref: str
    entity_type: str
    primary_name: str
    sub_list: str | None
    programmes: list[str]
    countries: list[str]
    listed_on: date | None
    fingerprint: str
    list_code: str
    version_id: uuid.UUID
    version_label: str


class ScreeningListRepository(BaseRepository[ScreeningListVersion]):
    model = ScreeningListVersion

    async def current_versions(self) -> builtins.list[ScreeningListVersion]:
        stmt = (
            select(ScreeningListVersion)
            .where(ScreeningListVersion.status == ListVersionStatus.CURRENT.value)
            .order_by(ScreeningListVersion.list_code)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def current(self, list_code: str) -> ScreeningListVersion | None:
        stmt = select(ScreeningListVersion).where(
            ScreeningListVersion.list_code == list_code,
            ScreeningListVersion.status == ListVersionStatus.CURRENT.value,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def assume_writer(self) -> None:
        """For this transaction only, act as the role that may write the list tables (ADR 0234
        §2). The app role itself only reads them."""
        await self.db.execute(text(f"SET LOCAL ROLE {SCREENING_LISTS_ROLE}"))

    async def lock_list(self, list_code: str) -> None:
        """One ingestion per list at a time (transaction-scoped advisory lock)."""
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"screening:{list_code}"}
        )

    async def supersede(self, version: ScreeningListVersion, *, at: datetime) -> None:
        version.status = ListVersionStatus.SUPERSEDED.value
        version.superseded_at = at
        await self.db.flush()

    async def insert_entries(self, rows: Sequence[dict[str, Any]]) -> None:
        for i in range(0, len(rows), INSERT_CHUNK):
            await self.db.execute(insert(ScreeningListEntry), list(rows[i : i + INSERT_CHUNK]))

    async def insert_names(self, rows: Sequence[dict[str, Any]]) -> None:
        for i in range(0, len(rows), INSERT_CHUNK):
            await self.db.execute(insert(ScreeningListName), list(rows[i : i + INSERT_CHUNK]))

    async def purge_superseded(self, list_code: str) -> int:
        """Entries of versions that are no longer current (their names go with them). Results
        keep their own copy of what matched; the version rows stay."""
        stmt = delete(ScreeningListEntry).where(
            ScreeningListEntry.version_id.in_(
                select(ScreeningListVersion.id).where(
                    ScreeningListVersion.list_code == list_code,
                    ScreeningListVersion.status == ListVersionStatus.SUPERSEDED.value,
                )
            )
        )
        result = await self.db.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)

    async def history(self, list_code: str, *, limit: int) -> builtins.list[ScreeningListVersion]:
        stmt = (
            select(ScreeningListVersion)
            .where(ScreeningListVersion.list_code == list_code)
            .order_by(ScreeningListVersion.fetched_at.desc(), ScreeningListVersion.id.desc())
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def candidates(
        self, *, keys: Sequence[str], normalized: str, joined: str, limit: int
    ) -> builtins.list[CandidateName]:
        """Names of current versions sharing an index key, equal without spaces, or close in
        trigrams. Only a preselection: the matcher scores every candidate."""
        await self.db.execute(
            text("SELECT set_config('pg_trgm.similarity_threshold', :t, true)"),
            {"t": TRIGRAM_THRESHOLD},
        )
        n, e, v = ScreeningListName, ScreeningListEntry, ScreeningListVersion
        conditions = [n.joined == joined, n.normalized.op("%")(normalized)]
        if keys:
            conditions.append(n.keys.overlap(list(keys)))
        stmt = (
            select(
                n.name,
                n.kind,
                n.strength,
                e.id,
                e.source_ref,
                e.entity_type,
                e.primary_name,
                e.sub_list,
                e.programmes,
                e.countries,
                e.listed_on,
                e.fingerprint,
                v.list_code,
                v.id,
                v.version_label,
            )
            .join(e, e.id == n.entry_id)
            .join(v, v.id == n.version_id)
            .where(v.status == ListVersionStatus.CURRENT.value, or_(*conditions))
            .order_by(func.similarity(n.normalized, normalized).desc(), n.id)
            .limit(limit)
        )
        rows = (await self.db.execute(stmt)).all()
        return [
            CandidateName(
                name=r[0],
                kind=r[1],
                strength=r[2],
                entry_id=r[3],
                source_ref=r[4],
                entity_type=r[5],
                primary_name=r[6],
                sub_list=r[7],
                programmes=list(r[8] or []),
                countries=list(r[9] or []),
                listed_on=r[10],
                fingerprint=r[11],
                list_code=r[12],
                version_id=r[13],
                version_label=r[14],
            )
            for r in rows
        ]


class ScreeningRepository(BaseRepository[Screening]):
    model = Screening

    async def latest(self, party_id: uuid.UUID) -> Screening | None:
        stmt = select(Screening).where(Screening.party_id == party_id, Screening.is_latest)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def latest_for(
        self, party_ids: Iterable[uuid.UUID]
    ) -> builtins.dict[uuid.UUID, Screening]:
        ids = list(party_ids)
        if not ids:
            return {}
        stmt = select(Screening).where(Screening.party_id.in_(ids), Screening.is_latest)
        return {s.party_id: s for s in (await self.db.execute(stmt)).scalars()}

    async def retire_latest(self, party_id: uuid.UUID) -> Screening | None:
        """The party's latest screening stops being latest; its undecided matches are
        superseded by the screening about to be recorded."""
        previous = await self.latest(party_id)
        if previous is None:
            return None
        previous.is_latest = False
        await self.db.execute(
            update(ScreeningMatch)
            .where(
                ScreeningMatch.screening_id == previous.id,
                ScreeningMatch.status == MatchStatus.PENDING.value,
            )
            .values(status=MatchStatus.SUPERSEDED.value, version=ScreeningMatch.version + 1)
        )
        await self.db.flush()
        return previous

    async def search(
        self,
        *,
        party_id: uuid.UUID | None,
        statuses: Sequence[str] | None,
        unresolved: bool,
        latest_only: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[Screening], str | None]:
        stmt = select(Screening)
        if party_id is not None:
            stmt = stmt.where(Screening.party_id == party_id)
        if statuses:
            stmt = stmt.where(Screening.status.in_(list(statuses)))
        if unresolved:
            stmt = stmt.where(
                Screening.is_latest,
                or_(Screening.pending_count > 0, Screening.confirmed_count > 0),
            )
        elif latest_only:
            stmt = stmt.where(Screening.is_latest)
        return await self.page(
            stmt,
            sort=[Screening.screened_at, Screening.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def stale_parties(self, versions_key: str, *, limit: int) -> builtins.list[Party]:
        """Live parties whose latest screening wasn't against these list versions."""
        screened = select(Screening.id).where(
            Screening.party_id == Party.id,
            Screening.is_latest,
            Screening.versions_key == versions_key,
        )
        stmt = (
            select(Party)
            .where(Party.archived_at.is_(None), ~screened.exists())
            .order_by(Party.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())


class ScreeningMatchRepository(BaseRepository[ScreeningMatch]):
    model = ScreeningMatch

    async def add_all(self, matches: Sequence[ScreeningMatch]) -> None:
        self.db.add_all(list(matches))
        await self.db.flush()

    async def for_screenings(
        self, screening_ids: Sequence[uuid.UUID]
    ) -> builtins.list[ScreeningMatch]:
        if not screening_ids:
            return []
        stmt = (
            select(ScreeningMatch)
            .where(ScreeningMatch.screening_id.in_(list(screening_ids)))
            .order_by(ScreeningMatch.score.desc(), ScreeningMatch.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def decided_for(
        self, party_id: uuid.UUID, *, name_key: str
    ) -> builtins.list[tuple[ScreeningMatch, str]]:
        """Decided matches of the party with the name key of their screening, newest first."""
        stmt = (
            select(ScreeningMatch, Screening.name_key)
            .join(Screening, Screening.id == ScreeningMatch.screening_id)
            .where(
                ScreeningMatch.party_id == party_id,
                ScreeningMatch.status.in_([m.value for m in DECIDED_STATUSES]),
                Screening.name_key == name_key,
            )
            .order_by(ScreeningMatch.decided_at.desc(), ScreeningMatch.id.desc())
        )
        return [(m, k) for m, k in (await self.db.execute(stmt)).all()]

    async def holding_by_party(
        self, party_ids: Iterable[uuid.UUID]
    ) -> builtins.dict[uuid.UUID, builtins.list[ScreeningMatch]]:
        """Matches of each party's latest screening that hold its records: undecided, or
        confirmed without an authorisation."""
        ids = list(party_ids)
        if not ids:
            return {}
        stmt = (
            select(ScreeningMatch)
            .join(Screening, Screening.id == ScreeningMatch.screening_id)
            .where(
                ScreeningMatch.party_id.in_(ids),
                Screening.is_latest,
                ScreeningMatch.status.in_([m.value for m in HOLDING_STATUSES]),
            )
            .order_by(ScreeningMatch.score.desc(), ScreeningMatch.id)
        )
        out: dict[uuid.UUID, list[ScreeningMatch]] = {}
        for match in (await self.db.execute(stmt)).scalars():
            out.setdefault(match.party_id, []).append(match)
        return out


class ScreeningContextRepository:
    """Which parties a record involves (the holds read these)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def sales_order_parties(self, sales_order_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        so = await self.db.get(SalesOrder, sales_order_id)
        if so is None:
            return []
        stmt = select(SalesOrderLine.supplier_id).where(
            SalesOrderLine.sales_order_id == sales_order_id,
            SalesOrderLine.supplier_id.is_not(None),
        )
        suppliers = [s for s in (await self.db.execute(stmt)).scalars() if s is not None]
        return _unique([so.customer_id, *suppliers])

    async def shipment_parties(self, shipment_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        shipment = await self.db.get(Shipment, shipment_id)
        if shipment is None:
            return []
        return _unique(
            [
                shipment.customer_id,
                shipment.shipper_id,
                shipment.consignee_id,
                shipment.notify_party_id,
                shipment.forwarder_id,
                shipment.cha_id,
            ]
        )

    async def purchase_order_parties(
        self, purchase_order_id: uuid.UUID
    ) -> builtins.list[uuid.UUID]:
        po = await self.db.get(PurchaseOrder, purchase_order_id)
        return [po.supplier_id] if po is not None else []

    async def document_links(
        self, document_id: uuid.UUID
    ) -> tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None, uuid.UUID | None] | None:
        """(shipment, sales order, purchase order, issuer party) of a document."""
        doc = await self.db.get(Document, document_id)
        if doc is None:
            return None
        return doc.shipment_id, doc.sales_order_id, doc.purchase_order_id, doc.issuer_party_id

    async def parties(self, party_ids: Iterable[uuid.UUID]) -> builtins.list[Party]:
        ids = list(party_ids)
        if not ids:
            return []
        stmt = select(Party).where(Party.id.in_(ids)).order_by(Party.id)
        return list((await self.db.execute(stmt)).scalars())


class ScreeningTenantDirectory:
    """Active workspaces, for scheduling re-screens after a list update (the `tenants` table is
    global; only ids are read)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def active_after(
        self, after: uuid.UUID | None, *, limit: int
    ) -> builtins.list[uuid.UUID]:
        stmt = select(Tenant.id).where(Tenant.status == TenantStatus.ACTIVE.value)
        if after is not None:
            stmt = stmt.where(Tenant.id > after)
        stmt = stmt.order_by(Tenant.id).limit(limit)
        return list((await self.db.execute(stmt)).scalars())


def _unique(ids: Iterable[uuid.UUID | None]) -> list[uuid.UUID]:
    seen: dict[uuid.UUID, None] = {}
    for i in ids:
        if i is not None:
            seen[i] = None
    return list(seen)


def sibling_sessions(db: AsyncSession) -> async_sessionmaker[AsyncSession] | None:
    """Sessions on the same engine as `db`, for a short transaction of its own (a screening a
    hold records must survive the request's rollback). None when `db` is bound to a connection
    rather than an engine."""
    bind = db.bind
    if not isinstance(bind, AsyncEngine):
        return None
    return async_sessionmaker(bind, expire_on_commit=False, autoflush=False)
