"""Data access for claims (ADR 0378). Tenant-scoped by RLS: a record of another workspace is not
found. The list is keyset-paginated newest first; the board's counts and per-currency totals are
one GROUP BY, its items one windowed query; a page's labels (trade numbers, buyer, owner, policy)
load in one query per kind, never per row."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.claim_constants import CLOSED_CLAIM_STATUSES, ClaimDirection, ClaimGroupBy
from app.core.payment_constants import InvoiceStatus
from app.core.permissions import Permission
from app.models.claim import Claim, ClaimEvent, ClaimEvidence
from app.models.document import Document
from app.models.insurance import InsurancePolicy
from app.models.orders import SalesOrder
from app.models.party import Party
from app.models.payments import Invoice
from app.models.shipment import Shipment
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.base import BaseRepository
from app.repositories.cost_documents import cost_bearing
from app.repositories.records import MemberDirectory
from app.schemas.claim import ClaimFilter


@dataclass(frozen=True)
class Linked:
    """A trade record a claim points at: its number and its buyer."""

    id: uuid.UUID
    ref: str | None
    customer_id: uuid.UUID | None


@dataclass(frozen=True)
class GroupTotal:
    key: str
    currency: str
    count: int
    # Sum of the claimed amounts the reader may see, and how many claims that covers.
    visible_count: int
    visible_sum: Decimal | None


@dataclass(frozen=True)
class EvidenceRow:
    evidence: ClaimEvidence
    document: Document
    uploader: str | None


@dataclass
class ClaimLabels:
    shipments: dict[uuid.UUID, Linked] = field(default_factory=dict)
    orders: dict[uuid.UUID, Linked] = field(default_factory=dict)
    invoices: dict[uuid.UUID, Linked] = field(default_factory=dict)
    policies: dict[uuid.UUID, str] = field(default_factory=dict)
    users: dict[uuid.UUID, str] = field(default_factory=dict)
    parties: dict[uuid.UUID, str] = field(default_factory=dict)
    evidence_counts: dict[uuid.UUID, int] = field(default_factory=dict)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ClaimRepository(BaseRepository[Claim]):
    model = Claim

    async def get_one(self, claim_id: uuid.UUID, *, lock: bool = False) -> Claim | None:
        stmt = select(Claim).where(Claim.id == claim_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # ---------------------------------------------------------------- list and board

    @staticmethod
    def _filtered(f: ClaimFilter) -> Select[Claim]:
        stmt = select(Claim)
        if not f.include_archived:
            stmt = stmt.where(Claim.archived_at.is_(None))
        if f.kind is not None:
            stmt = stmt.where(Claim.kind == f.kind.value)
        if f.direction is not None:
            stmt = stmt.where(Claim.direction == f.direction.value)
        if f.statuses:
            stmt = stmt.where(Claim.status.in_([s.value for s in f.statuses]))
        if f.party_id is not None:
            stmt = stmt.where(Claim.counterparty_party_id == f.party_id)
        if f.shipment_id is not None:
            stmt = stmt.where(Claim.shipment_id == f.shipment_id)
        if f.policy_id is not None:
            stmt = stmt.where(Claim.policy_id == f.policy_id)
        closed = [s.value for s in CLOSED_CLAIM_STATUSES]
        if f.open is True:
            stmt = stmt.where(Claim.status.not_in(closed))
        elif f.open is False:
            stmt = stmt.where(Claim.status.in_(closed))
        if f.q:
            pattern = f"%{_escape_like(f.q.strip())}%"
            stmt = stmt.where(
                or_(
                    Claim.ref.ilike(pattern, escape="\\"),
                    Claim.title.ilike(pattern, escape="\\"),
                    Claim.counterparty_name.ilike(pattern, escape="\\"),
                )
            )
        return stmt

    async def search(
        self, f: ClaimFilter, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[Claim], str | None]:
        return await self.page(
            self._filtered(f),
            sort=[Claim.created_at, Claim.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def board(
        self,
        f: ClaimFilter,
        group_by: ClaimGroupBy,
        *,
        per_group: int,
        received_amounts_visible: bool,
    ) -> tuple[builtins.list[GroupTotal], builtins.list[Claim]]:
        """Counts and claimed totals per group and currency over every matching claim (totals
        only over the amounts the reader may see), and the newest `per_group` claims of each."""
        column: Any = getattr(Claim, group_by.value)
        base = self._filtered(f).subquery("matching")
        key = base.c[group_by.value]
        visible: ColumnElement[bool] = (
            and_(True)
            if received_amounts_visible
            else base.c.direction == ClaimDirection.FILED.value
        )
        totals_stmt = select(
            key,
            base.c.currency,
            func.count(),
            func.count().filter(visible),
            func.sum(base.c.claimed_amount).filter(visible),
        ).group_by(key, base.c.currency)
        totals = [
            GroupTotal(str(r[0]), str(r[1]), int(r[2]), int(r[3]), r[4])
            for r in (await self.db.execute(totals_stmt)).all()
        ]
        rank = (
            func.row_number()
            .over(partition_by=column, order_by=(Claim.created_at.desc(), Claim.id.desc()))
            .label("rank")
        )
        ranked = self._filtered(f).with_only_columns(Claim.id, rank).subquery("ranked")
        items_stmt = (
            select(Claim)
            .join(ranked, ranked.c.id == Claim.id)
            .where(ranked.c.rank <= per_group)
            .order_by(Claim.created_at.desc(), Claim.id.desc())
        )
        items = list((await self.db.execute(items_stmt)).scalars())
        return totals, items

    # ---------------------------------------------------------------- timeline

    async def events(self, claim_id: uuid.UUID) -> builtins.list[ClaimEvent]:
        stmt = (
            select(ClaimEvent)
            .where(ClaimEvent.claim_id == claim_id)
            .order_by(ClaimEvent.at, ClaimEvent.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def add_event(self, event: ClaimEvent) -> ClaimEvent:
        self.db.add(event)
        await self.db.flush()
        return event

    # ---------------------------------------------------------------- evidence

    async def evidence_rows(
        self,
        claim_id: uuid.UUID,
        *,
        evidence_id: uuid.UUID | None = None,
        hide_cost: bool = False,
    ) -> builtins.list[EvidenceRow]:
        """The claim's evidence with the file facts, oldest first. `hide_cost`: leave out the
        documents that show supplier costs (ADR 0025) for readers who may not see them."""
        stmt = (
            select(ClaimEvidence, Document, User.full_name)
            .join(Document, Document.id == ClaimEvidence.document_id)
            .outerjoin(User, User.id == ClaimEvidence.created_by)
            .where(ClaimEvidence.claim_id == claim_id)
            .order_by(ClaimEvidence.created_at, ClaimEvidence.id)
        )
        if evidence_id is not None:
            stmt = stmt.where(ClaimEvidence.id == evidence_id)
        if hide_cost:
            stmt = stmt.where(~cost_bearing())
        return [
            EvidenceRow(e, d, None if name is None else str(name))
            for e, d, name in (await self.db.execute(stmt)).all()
        ]

    async def evidence_ids(
        self, claim_id: uuid.UUID, *, hide_cost: bool = False
    ) -> builtins.set[uuid.UUID]:
        stmt = (
            select(ClaimEvidence.id)
            .join(Document, Document.id == ClaimEvidence.document_id)
            .where(ClaimEvidence.claim_id == claim_id)
        )
        if hide_cost:
            stmt = stmt.where(~cost_bearing())
        return set((await self.db.execute(stmt)).scalars())

    async def evidence_counts(
        self, claim_ids: Sequence[uuid.UUID], *, hide_cost: bool = False
    ) -> dict[uuid.UUID, int]:
        if not claim_ids:
            return {}
        stmt = (
            select(ClaimEvidence.claim_id, func.count())
            .join(Document, Document.id == ClaimEvidence.document_id)
            .where(ClaimEvidence.claim_id.in_(set(claim_ids)))
            .group_by(ClaimEvidence.claim_id)
        )
        if hide_cost:
            stmt = stmt.where(~cost_bearing())
        return {r[0]: int(r[1]) for r in (await self.db.execute(stmt)).all()}

    async def evidence_for_document(
        self, claim_id: uuid.UUID, document_id: uuid.UUID
    ) -> ClaimEvidence | None:
        stmt = select(ClaimEvidence).where(
            ClaimEvidence.claim_id == claim_id, ClaimEvidence.document_id == document_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_evidence(self, evidence: ClaimEvidence) -> ClaimEvidence | None:
        """None when the document is already on the claim (also under a concurrent insert: the
        unique key decides, inside a savepoint so the transaction stays usable)."""
        try:
            async with self.db.begin_nested():
                self.db.add(evidence)
                await self.db.flush()
        except IntegrityError:
            return None
        return evidence

    async def remove_evidence(
        self, claim_id: uuid.UUID, evidence_id: uuid.UUID
    ) -> ClaimEvidence | None:
        stmt = select(ClaimEvidence).where(
            ClaimEvidence.id == evidence_id, ClaimEvidence.claim_id == claim_id
        )
        found = (await self.db.execute(stmt)).scalar_one_or_none()
        if found is not None:
            await self.db.delete(found)
            await self.db.flush()
        return found

    # ---------------------------------------------------------------- what a claim links to

    async def base_currency(self, tenant_id: uuid.UUID) -> str:
        stmt = select(Tenant.base_currency).where(Tenant.id == tenant_id)
        return str((await self.db.execute(stmt)).scalar_one())

    async def party(self, party_id: uuid.UUID) -> Party | None:
        """A live party of this workspace."""
        stmt = select(Party).where(Party.id == party_id, Party.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def shipment(self, shipment_id: uuid.UUID | None, ref: str | None) -> Linked | None:
        stmt = select(Shipment.id, Shipment.ref, Shipment.customer_id)
        if shipment_id is not None:
            stmt = stmt.where(Shipment.id == shipment_id)
        else:
            stmt = stmt.where(
                func.upper(Shipment.ref) == (ref or "").upper(), Shipment.archived_at.is_(None)
            )
        row = (await self.db.execute(stmt.limit(1))).one_or_none()
        return None if row is None else Linked(row[0], row[1], row[2])

    async def sales_order(self, order_id: uuid.UUID | None, ref: str | None) -> Linked | None:
        stmt = select(SalesOrder.id, SalesOrder.ref, SalesOrder.customer_id)
        if order_id is not None:
            stmt = stmt.where(SalesOrder.id == order_id)
        else:
            stmt = stmt.where(
                func.upper(SalesOrder.ref) == (ref or "").upper(),
                SalesOrder.archived_at.is_(None),
            )
        row = (await self.db.execute(stmt.limit(1))).one_or_none()
        return None if row is None else Linked(row[0], row[1], row[2])

    async def invoice(self, invoice_id: uuid.UUID | None, ref: str | None) -> Linked | None:
        stmt = select(Invoice.id, Invoice.ref, Invoice.customer_id)
        if invoice_id is not None:
            stmt = stmt.where(Invoice.id == invoice_id)
        else:
            stmt = stmt.where(
                func.upper(Invoice.ref) == (ref or "").upper(),
                Invoice.status != InvoiceStatus.CANCELLED.value,
            )
        row = (await self.db.execute(stmt.limit(1))).one_or_none()
        return None if row is None else Linked(row[0], row[1], row[2])

    async def policy(self, policy_id: uuid.UUID) -> InsurancePolicy | None:
        stmt = select(InsurancePolicy).where(
            InsurancePolicy.id == policy_id, InsurancePolicy.archived_at.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def member_can_write(self, user_id: uuid.UUID) -> bool | None:
        """None when `user_id` isn't an active member of this workspace; else whether their access
        (fixed or custom role) grants `trade:write`."""
        member = (await MemberDirectory(self.db).by_ids([user_id])).get(user_id)
        return None if member is None else Permission.TRADE_WRITE in member.permissions

    async def user_names(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(User.id, User.full_name).where(User.id.in_(set(ids)))
        return {r[0]: str(r[1]) for r in (await self.db.execute(stmt)).all()}

    async def labels(self, claims: Sequence[Claim], *, hide_cost: bool = False) -> ClaimLabels:
        """Numbers, buyer names, owner names and policy numbers for a page of claims."""
        out = ClaimLabels()
        shipment_ids = {c.shipment_id for c in claims if c.shipment_id}
        order_ids = {c.sales_order_id for c in claims if c.sales_order_id}
        invoice_ids = {c.invoice_id for c in claims if c.invoice_id}
        policy_ids = {c.policy_id for c in claims if c.policy_id}
        owner_ids = [c.owner_id for c in claims if c.owner_id]
        if shipment_ids:
            stmt = select(Shipment.id, Shipment.ref, Shipment.customer_id).where(
                Shipment.id.in_(shipment_ids)
            )
            out.shipments = {
                r[0]: Linked(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).all()
            }
        if order_ids:
            stmt = select(SalesOrder.id, SalesOrder.ref, SalesOrder.customer_id).where(
                SalesOrder.id.in_(order_ids)
            )
            out.orders = {
                r[0]: Linked(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).all()
            }
        if invoice_ids:
            istmt = select(Invoice.id, Invoice.ref, Invoice.customer_id).where(
                Invoice.id.in_(invoice_ids)
            )
            out.invoices = {
                r[0]: Linked(r[0], r[1], r[2]) for r in (await self.db.execute(istmt)).all()
            }
        if policy_ids:
            pstmt = select(InsurancePolicy.id, InsurancePolicy.policy_no).where(
                InsurancePolicy.id.in_(policy_ids)
            )
            out.policies = {r[0]: str(r[1]) for r in (await self.db.execute(pstmt)).all()}
        out.users = await self.user_names(owner_ids)
        out.evidence_counts = await self.evidence_counts(
            [c.id for c in claims], hide_cost=hide_cost
        )
        customers = {
            linked.customer_id
            for table in (out.shipments, out.orders, out.invoices)
            for linked in table.values()
            if linked.customer_id is not None
        }
        if customers:
            names = select(Party.id, func.coalesce(Party.display_name, Party.legal_name)).where(
                Party.id.in_(customers)
            )
            out.parties = {r[0]: str(r[1]) for r in (await self.db.execute(names)).all()}
        return out
