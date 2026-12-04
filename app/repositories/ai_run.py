"""Repositories for `ai_runs` and `llm_calls`. RLS scopes every query to the session's tenant."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, text, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from app.core.constants import AIRunStatus
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.models.ai_run import AIRun, LLMCall
from app.models.approval import Approval
from app.models.audit import AuditLog
from app.models.desk import DeskTurn
from app.models.document import DocumentField
from app.models.orders import PurchaseOrder, Quotation, Requirement, SalesOrder
from app.models.shadow import ShadowRun
from app.models.shipment import Shipment
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.base import BaseRepository
from app.schemas.ai_run import AIRunCreate, AIRunFinish, AIRunRef, LLMCallCreate


class AIRunRepository(BaseRepository[AIRun]):
    model = AIRun

    async def create(self, data: AIRunCreate, tenant_id: uuid.UUID) -> AIRun:
        # tenant_id must equal the session's tenant, or the RLS WITH CHECK rejects the insert.
        return await self.add(AIRun(tenant_id=tenant_id, **data.model_dump()))

    async def get_ref(self, ref: AIRunRef) -> AIRun | None:
        return await self.db.get(AIRun, (ref.id, ref.created_at))

    async def get_by_id(self, run_id: uuid.UUID) -> AIRun | None:
        result = await self.db.execute(select(AIRun).where(AIRun.id == run_id))
        return result.scalar_one_or_none()

    async def finish(self, ref: AIRunRef, data: AIRunFinish, *, only_running: bool = False) -> bool:
        """Write the outcome. `only_running` makes it a claim: rows already finished stay as they
        are and False comes back (a second collector of the same batch)."""
        values = data.model_dump()
        values["status"] = data.status.value
        stmt = update(AIRun).where(AIRun.id == ref.id, AIRun.created_at == ref.created_at)
        if only_running:
            stmt = stmt.where(AIRun.status == AIRunStatus.RUNNING.value)
        result = await self.db.execute(
            stmt.values(**values).execution_options(synchronize_session=False)
        )
        return bool(getattr(result, "rowcount", 0))

    async def list_recent(self, *, task: str | None = None, limit: int = 50) -> Sequence[AIRun]:
        stmt = select(AIRun).order_by(AIRun.created_at.desc()).limit(limit)
        if task is not None:
            stmt = stmt.where(AIRun.task == task)
        return (await self.db.execute(stmt)).scalars().all()

    async def ensure_partitions(self, start: date, months: int) -> int:
        """Create monthly partitions of ai_runs and llm_calls (SECURITY DEFINER function)."""
        result = await self.db.execute(
            text("SELECT ensure_ai_log_partitions(:start, :months)"),
            {"start": start, "months": months},
        )
        return int(result.scalar_one())


class LLMCallRepository(BaseRepository[LLMCall]):
    model = LLMCall

    async def create(self, data: LLMCallCreate, tenant_id: uuid.UUID) -> LLMCall:
        values = data.model_dump()
        values["status"] = data.status.value
        values["purpose"] = data.purpose.value
        return await self.add(LLMCall(tenant_id=tenant_id, **values))

    async def list_for_run(self, run_id: uuid.UUID) -> Sequence[LLMCall]:
        stmt = (
            select(LLMCall)
            .where(LLMCall.ai_run_id == run_id)
            .order_by(LLMCall.created_at, LLMCall.attempt)
        )
        return (await self.db.execute(stmt)).scalars().all()


# Records an AI run can be about, and the column that holds their human reference.
REFERENCED_RECORDS: dict[str, Any] = {
    "shipment": (Shipment, Shipment.ref),
    "sales_order": (SalesOrder, SalesOrder.ref),
    "purchase_order": (PurchaseOrder, PurchaseOrder.ref),
    "quotation": (Quotation, Quotation.ref),
    "requirement": (Requirement, Requirement.ref),
}


# Linked rows take the caller's transaction start, which precedes the run's own `created_at`
# (taken during the model call). A day of slack keeps the lookup honest and still prunes partitions.
LINK_SLACK = timedelta(days=1)


@dataclass(frozen=True)
class ApprovalLink:
    id: uuid.UUID
    status: str
    desk_case_id: uuid.UUID | None


@dataclass(frozen=True)
class DeskTurnLink:
    desk: str
    case_id: uuid.UUID


class AIRunViewRepository:
    """Read-only queries behind the AI activity screens. RLS scopes every query to the tenant.

    Page queries touch `ai_runs` only; what each run led to (approval, desk turn, audit rows,
    shadow link) comes in one batched query per kind for the whole page, bounded below by the
    page's oldest run so the monthly partitions of the newer tables are pruned.
    """

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def page(
        self,
        *,
        tasks: Collection[str] | None,
        status: str | None,
        subject: tuple[str, uuid.UUID] | None,
        after: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[AIRun]:
        """Runs newest first, strictly after the keyset position `after` (`created_at`, `id`)."""
        stmt = select(AIRun).options(defer(AIRun.output))
        if tasks is not None:
            stmt = stmt.where(AIRun.task.in_(sorted(tasks)))
        if status is not None:
            stmt = stmt.where(AIRun.status == status)
        if subject is not None:
            stmt = stmt.where(_about(*subject))
        if after is not None:
            stmt = stmt.where(tuple_(AIRun.created_at, AIRun.id) < tuple_(*after))
        stmt = stmt.order_by(AIRun.created_at.desc(), AIRun.id.desc()).limit(limit)
        return list((await self.db.execute(stmt)).scalars())

    async def get(self, run_id: uuid.UUID) -> AIRun | None:
        stmt = select(AIRun).options(defer(AIRun.output)).where(AIRun.id == run_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def approvals(
        self, run_ids: Sequence[uuid.UUID], since: datetime
    ) -> dict[uuid.UUID, ApprovalLink]:
        """The latest approval proposed from each run."""
        stmt = (
            select(Approval.ai_run_id, Approval.id, Approval.status, Approval.desk_case_id)
            .where(Approval.ai_run_id.in_(run_ids), Approval.created_at >= since - LINK_SLACK)
            .order_by(Approval.created_at, Approval.id)
        )
        found: dict[uuid.UUID, ApprovalLink] = {}
        for run_id, approval_id, status, case_id in (await self.db.execute(stmt)).all():
            if run_id is not None:
                found[run_id] = ApprovalLink(approval_id, status, case_id)  # later rows win
        return found

    async def desk_turns(
        self, run_ids: Sequence[uuid.UUID], since: datetime
    ) -> dict[uuid.UUID, DeskTurnLink]:
        stmt = select(DeskTurn.ai_run_id, DeskTurn.desk, DeskTurn.case_id).where(
            DeskTurn.ai_run_id.in_(run_ids), DeskTurn.created_at >= since - LINK_SLACK
        )
        return {
            run_id: DeskTurnLink(desk, case_id)
            for run_id, desk, case_id in (await self.db.execute(stmt)).all()
            if run_id is not None
        }

    async def audit_counts(
        self, run_ids: Sequence[uuid.UUID], since: datetime
    ) -> dict[uuid.UUID, int]:
        stmt = (
            select(AuditLog.ai_run_id, func.count())
            .where(AuditLog.ai_run_id.in_(run_ids), AuditLog.created_at >= since - LINK_SLACK)
            .group_by(AuditLog.ai_run_id)
        )
        return {
            run_id: n for run_id, n in (await self.db.execute(stmt)).all() if run_id is not None
        }

    async def shadow_linked(self, run_ids: Sequence[uuid.UUID], since: datetime) -> set[uuid.UUID]:
        """Which of the runs a shadow run recorded (a result measured, not shown)."""
        stmt = select(ShadowRun.ai_run_ids).where(
            ShadowRun.created_at >= since - LINK_SLACK, ShadowRun.ai_run_ids.overlap(list(run_ids))
        )
        wanted = set(run_ids)
        return {
            rid for ids in (await self.db.execute(stmt)).scalars() for rid in ids if rid in wanted
        }

    async def record_refs(self, record_type: str, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Human references of records, one query per type (unknown types have none)."""
        entry = REFERENCED_RECORDS.get(record_type)
        if entry is None or not ids:
            return {}
        model, column = entry
        rows = await self.db.execute(select(model.id, column).where(model.id.in_(list(ids))))
        return {rid: ref for rid, ref in rows.all()}

    async def calls(self, run_id: uuid.UUID, since: datetime) -> Sequence[LLMCall]:
        stmt = (
            select(LLMCall)
            .where(LLMCall.ai_run_id == run_id, LLMCall.created_at >= since - LINK_SLACK)
            .order_by(LLMCall.created_at, LLMCall.attempt)
        )
        return (await self.db.execute(stmt)).scalars().all()

    async def documents(self, run_id: uuid.UUID, since: datetime) -> list[uuid.UUID]:
        stmt = (
            select(DocumentField.document_id)
            .where(
                DocumentField.ai_run_id == run_id, DocumentField.created_at >= since - LINK_SLACK
            )
            .distinct()
            .order_by(DocumentField.document_id)
        )
        return list((await self.db.execute(stmt)).scalars())


def _about(record_type: str, record_id: uuid.UUID) -> Any:
    """Runs about a record: its `shipment_id`, the run's `subject_type`/`subject_id` references or
    a `<type>_id` reference. Reads references only, never model output."""
    refs = AIRun.input_refs
    text_id = str(record_id)
    conditions = [
        and_(
            refs.op("->>")("subject_type") == record_type,
            refs.op("->>")("subject_id") == text_id,
        ),
        refs.op("->>")(f"{record_type}_id") == text_id,
    ]
    if record_type == "shipment":
        conditions.append(AIRun.shipment_id == record_id)
    return or_(*conditions)


@dataclass(frozen=True)
class AIRunRepositories:
    runs: AIRunRepository
    calls: LLMCallRepository
    # The workspace's AI switches, for the router's backstop check (ADR 0080).
    features: AIFeatureSettingRepository | None = None


@asynccontextmanager
async def ai_run_repositories(
    ctx: TenantContext, factory: async_sessionmaker[AsyncSession] = SessionFactory
) -> AsyncIterator[AIRunRepositories]:
    """One tenant transaction with both repositories (commits on exit)."""
    async with tenant_session(ctx, factory) as session:
        yield AIRunRepositories(
            AIRunRepository(session),
            LLMCallRepository(session),
            AIFeatureSettingRepository(session),
        )
