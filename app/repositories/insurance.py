"""Data access for insurance policies and their credit buyer limits (ADR 0354). Tenant-scoped by
RLS; the list is keyset-paginated, furthest expiry first."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core import copy
from app.core.exceptions import ConflictError
from app.core.insurance_constants import EXPIRING_DAYS, PolicyKind, PolicyStatus
from app.models.insurance import InsuranceBuyerLimit, InsurancePolicy
from app.models.insurance_declaration import (  # --- #252
    COUNTED_STATUSES,
    InsuranceDeclaration,
    InsuranceDeclarationStatus,
)
from app.models.party import Party
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class PolicyUsage:
    """What a policy has been used for. The declarations ticket fills `declared_total` and
    `declarations_count`; claims (E09) fill `open_claims_count`."""

    declared_total: Decimal = Decimal(0)
    declarations_count: int = 0
    open_claims_count: int = 0


@dataclass(frozen=True)
class LimitRow:
    limit: InsuranceBuyerLimit
    party_name: str
    country: str


def status_clause(status: PolicyStatus, today: date) -> ColumnElement[bool]:
    """The SQL twin of `compute_status` (kept in step by a test over the boundary days)."""
    p = InsurancePolicy
    if status is PolicyStatus.UPCOMING:
        return p.valid_from > today
    if status is PolicyStatus.EXPIRED:
        return p.valid_to < today
    started = and_(p.valid_from <= today, p.valid_to >= today)
    horizon = today + timedelta(days=EXPIRING_DAYS)
    if status is PolicyStatus.EXPIRING:
        return and_(started, p.valid_to <= horizon)
    return and_(started, p.valid_to > horizon)


def _number_taken(exc: IntegrityError) -> Exception:
    """A concurrent create/restore/rename took the number between the service's check and the
    write: answer with the same 409 `policy_no_taken` instead of the generic conflict."""
    if "uq_insurance_policies_tenant_no_live" not in str(exc.orig):
        return exc
    return ConflictError(
        copy.INSURANCE_POLICIES["policy_no_taken_race"], details={"code": "policy_no_taken"}
    )


class InsurancePolicyRepository(BaseRepository[InsurancePolicy]):
    model = InsurancePolicy

    async def add(self, obj: InsurancePolicy) -> InsurancePolicy:
        try:
            return await super().add(obj)
        except IntegrityError as exc:
            raise _number_taken(exc) from exc

    async def flush(self) -> None:
        try:
            await super().flush()
        except IntegrityError as exc:
            raise _number_taken(exc) from exc

    async def get_one(self, policy_id: uuid.UUID, *, lock: bool = False) -> InsurancePolicy | None:
        stmt = select(InsurancePolicy).where(InsurancePolicy.id == policy_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_by_number(
        self, policy_no: str, *, excluding: uuid.UUID | None = None
    ) -> InsurancePolicy | None:
        stmt = select(InsurancePolicy).where(
            InsurancePolicy.policy_no == policy_no, InsurancePolicy.archived_at.is_(None)
        )
        if excluding is not None:
            stmt = stmt.where(InsurancePolicy.id != excluding)
        return (await self.db.execute(stmt)).scalars().first()

    async def search(
        self,
        *,
        q: str | None,
        kind: PolicyKind | None,
        status: PolicyStatus | None,
        today: date,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[InsurancePolicy], str | None]:
        stmt = select(InsurancePolicy)
        if not include_archived:
            stmt = stmt.where(InsurancePolicy.archived_at.is_(None))
        if kind is not None:
            stmt = stmt.where(InsurancePolicy.kind == kind.value)
        if status is not None:
            stmt = stmt.where(status_clause(status, today))
        if q and q.strip():
            escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            stmt = stmt.where(
                or_(
                    InsurancePolicy.policy_no.ilike(pattern, escape="\\"),
                    InsurancePolicy.insurer_name.ilike(pattern, escape="\\"),
                )
            )
        return await self.page(
            stmt,
            sort=[InsurancePolicy.valid_to, InsurancePolicy.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def usage(self, policy_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, PolicyUsage]:
        """Usage per policy: the declared total and count come from the declarations (#252);
        E09 fills the open claims behind this same method."""
        out = {pid: PolicyUsage() for pid in policy_ids}
        # --- #252 insurance declarations
        if not out:
            return out
        d = InsuranceDeclaration
        stmt = (
            select(d.policy_id, func.coalesce(func.sum(d.insured_amount), 0), func.count())
            .join(InsurancePolicy, InsurancePolicy.id == d.policy_id)
            .where(
                d.policy_id.in_(out),
                d.status.in_(COUNTED_STATUSES),
                d.archived_at.is_(None),
                d.departure_date.between(InsurancePolicy.valid_from, InsurancePolicy.valid_to),
            )
            .group_by(d.policy_id)
            # A policy belongs to the workspace, not to a legal entity: its usage adds up the
            # declarations of every entity, whoever asks (ADR 0130 §3: aggregates only).
            .execution_options(entity_scope=False)
        )
        for policy_id, total, count in (await self.db.execute(stmt)).all():
            out[policy_id] = PolicyUsage(declared_total=Decimal(total), declarations_count=count)
        # --- end #252
        return out

    async def limits(
        self, policy_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[LimitRow]]:
        out: dict[uuid.UUID, builtins.list[LimitRow]] = defaultdict(list)
        if not policy_ids:
            return out
        stmt = (
            select(InsuranceBuyerLimit, Party.legal_name, Party.display_name, Party.country)
            .join(Party, Party.id == InsuranceBuyerLimit.party_id)
            .where(InsuranceBuyerLimit.policy_id.in_(policy_ids))
            .order_by(InsuranceBuyerLimit.created_at, InsuranceBuyerLimit.id)
        )
        for limit, legal, display, country in (await self.db.execute(stmt)).all():
            out[limit.policy_id].append(LimitRow(limit, display or legal, country))
        return out

    async def replace_limits(
        self, policy_id: uuid.UUID, rows: Sequence[InsuranceBuyerLimit]
    ) -> None:
        """Make the policy's limits exactly `rows`: a buyer already on it keeps its row (and id)
        with the new values; buyers left out are removed; new buyers are added."""
        existing = {
            r.party_id: r
            for r in (
                await self.db.execute(
                    select(InsuranceBuyerLimit).where(InsuranceBuyerLimit.policy_id == policy_id)
                )
            ).scalars()
        }
        wanted = {r.party_id for r in rows}
        gone = [r.id for party, r in existing.items() if party not in wanted]
        if gone:
            await self.db.execute(
                delete(InsuranceBuyerLimit).where(InsuranceBuyerLimit.id.in_(gone))
            )
        for row in rows:
            current = existing.get(row.party_id)
            if current is None:
                self.db.add(row)
                continue
            current.limit_amount = row.limit_amount
            current.limit_currency = row.limit_currency
            current.status = row.status
            current.valid_to = row.valid_to
        await self.db.flush()

    async def live_parties(self, party_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Party]:
        if not party_ids:
            return {}
        stmt = select(Party).where(Party.id.in_(party_ids), Party.archived_at.is_(None))
        return {p.id: p for p in (await self.db.execute(stmt)).scalars()}

    # --- #252 insurance declarations
    async def live_declarations(self, policy_id: uuid.UUID) -> int:
        """Declarations that are neither cancelled nor archived: they block archiving the policy
        (409 `policy_in_use`). Across every legal entity, like `usage`."""
        d = InsuranceDeclaration
        stmt = (
            select(func.count())
            .select_from(d)
            .where(
                d.policy_id == policy_id,
                d.status != InsuranceDeclarationStatus.CANCELLED.value,
                d.archived_at.is_(None),
            )
            .execution_options(entity_scope=False)
        )
        return int((await self.db.execute(stmt)).scalar_one())

    # --- end #252
