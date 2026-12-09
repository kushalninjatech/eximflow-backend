"""The platform insights collector (#708 AC1, AC2, AC6; ADR 0703): one snapshot row per workspace
and day, computed in that workspace's own tenant transaction, idempotent, counting only its own
rows and holding no customer content.

Activity counts use a fixed day in 2027 (workspaces are provisioned today, so nothing else falls on
it); credit figures use today, as ledger entries are stamped by the database clock."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from app.core import clock
from app.core.ai_usage import Meter
from app.core.constants import ActorType, PartyRole
from app.core.tenancy import TenantContext
from app.db.session import system_session, tenant_session
from app.models.ai_run import AIRun
from app.models.approval import Approval
from app.models.audit import AuditLog, DomainEvent
from app.models.document import Document
from app.models.ops_insights import OpsWorkspaceStat
from app.models.party import Party
from app.services.ops_insights_service import OpsInsightsService
from tests.integration.ai_credits.support import grant
from tests.integration.ai_usage.support import new_key, record
from tests.integration.conftest import Workspace
from tests.integration.shipments.helpers import create_shipment

D = Decimal
DAY = date(2027, 5, 20)
PAGES = Meter.DOCUMENT_PAGES_READ
PARTY_NAME = "Northwind Trading Synthetic GmbH"
DOC_NUMBER = "NWT-INV-77831"
MESSAGE_BODY = "Synthetic message body: please confirm the drums ship on Friday"
CONTENT = (PARTY_NAME, DOC_NUMBER, MESSAGE_BODY)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def sys_ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def today() -> date:
    return clock.now().astimezone(UTC).date()


async def collect(ws: Workspace, day: date) -> OpsWorkspaceStat:
    assert await OpsInsightsService(ws.sessions).collect_tenant(sys_ctx(ws), day) is True
    row = await snapshot(ws, day)
    assert row is not None
    return row


async def snapshot(ws: Workspace, day: date) -> OpsWorkspaceStat | None:
    async with system_session(ws.sessions) as s:
        return await s.get(OpsWorkspaceStat, (ws.tenant_id, day))


def values(row: OpsWorkspaceStat) -> dict[str, Any]:
    return {
        c.name: getattr(row, c.key)
        for c in OpsWorkspaceStat.__table__.columns
        if c.name != "computed_at"
    }


async def add_activity(
    ws: Workspace, when: datetime, actors: list[uuid.UUID], **families: int
) -> None:
    """Human changes by `actors` (one audit row each), one system change, and domain events."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        for actor in actors:
            s.add(
                AuditLog(
                    tenant_id=ws.tenant_id,
                    created_at=when,
                    actor_type=ActorType.HUMAN.value,
                    actor_id=actor,
                    action="update",
                    subject_type="shipment",
                )
            )
        s.add(
            AuditLog(
                tenant_id=ws.tenant_id,
                created_at=when,
                actor_type=ActorType.SYSTEM.value,
                action="update",
                subject_type="shipment",
            )
        )
        for family, n in families.items():
            for _ in range(n):
                s.add(
                    DomainEvent(
                        tenant_id=ws.tenant_id,
                        created_at=when,
                        type=f"{family}.probed",
                        subject_type="shipment",
                        actor_type=ActorType.SYSTEM.value,
                        payload={"note": MESSAGE_BODY},
                    )
                )


async def add_content(ws: Workspace, *, locked_at: datetime, decided_at: datetime) -> None:
    """A party, an issued document and a decided approval carrying customer content."""
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            Party(
                tenant_id=ws.tenant_id,
                legal_name=PARTY_NAME,
                roles=[PartyRole.CUSTOMER.value],
                country="DE",
                email_domains=[],
                tax_ids=[],
            )
        )
        s.add(
            Document(
                tenant_id=ws.tenant_id,
                lineage_id=uuid.uuid4(),
                document_type_code="CI",
                source="generated",
                status="issued",
                doc_number=DOC_NUMBER,
                storage_key=f"synthetic/{uuid.uuid4().hex}.pdf",
                sha256="a" * 64,
                mime_type="application/pdf",
                size_bytes=10,
                original_filename="northwind-invoice.pdf",
                locked_at=locked_at,
            )
        )
        s.add(
            Approval(
                tenant_id=ws.tenant_id,
                automation="smart_inbox",
                action_type="send_message",
                summary="Reply to Northwind",
                payload={"body": MESSAGE_BODY},
                route="require_approval",
                route_reason="never_automatic",
                status="approved",
                decided_at=decided_at,
            )
        )


async def add_run(ws: Workspace, task: str, cost: str) -> uuid.UUID:
    run = uuid.uuid4()
    async with tenant_session(sys_ctx(ws), ws.sessions) as s:
        s.add(
            AIRun(
                id=run,
                created_at=clock.now(),
                tenant_id=ws.tenant_id,
                workflow="test",
                node="test",
                task=task,
                tier="fast",
                status="succeeded",
                prompt_id=task,
                prompt_version="v1",
                prompt_hash="0" * 64,
                trace_id="t",
                cost_usd=D(cost),
            )
        )
    return run


async def test_counts_and_funnel(ws: Workspace) -> None:
    await create_shipment(ws)
    locked, decided, used = at(DAY, 6), at(DAY, 7), at(DAY, 8)
    await add_content(ws, locked_at=locked, decided_at=decided)
    await record(ws, PAGES, 4, new_key(PAGES), occurred_at=used)
    await record(ws, PAGES, 1, new_key(PAGES), occurred_at=at(DAY, 9))
    first = await collect(ws, DAY)

    a, b = uuid.uuid4(), uuid.uuid4()
    await add_activity(ws, at(DAY, 10), [a, b, b], insightprobe=3, otherprobe=1)
    # A change the day before counts for the 7 days, not for the day.
    c = uuid.uuid4()
    await add_activity(ws, at(DAY - timedelta(days=1), 10), [c])
    row = await collect(ws, DAY)

    assert row.members >= 1
    assert row.active_members == first.active_members + 2
    assert row.active_members_7d == first.active_members_7d + 3
    assert row.last_active_at == at(DAY, 10)
    assert row.ai_events == 2
    assert row.events_by_family["insightprobe"] == 3
    assert row.events_by_family["otherprobe"] == 1
    assert row.meters_mtd[PAGES.value]["quantity"] == "5"
    # Funnel: every step found and carried forward unchanged.
    assert row.first_party_at is not None
    assert row.first_party_at <= clock.now()
    assert row.first_shipment_at is not None
    assert row.first_document_issued_at == locked
    assert row.first_approval_at == decided
    assert row.first_ai_use_at == used
    for column in (
        "first_party_at",
        "first_shipment_at",
        "first_document_issued_at",
        "first_ai_use_at",
        "first_approval_at",
    ):
        assert getattr(row, column) == getattr(first, column)


async def test_idempotent_upsert(ws: Workspace) -> None:
    await add_activity(ws, at(DAY, 11), [uuid.uuid4()], insightprobe=2)
    once = values(await collect(ws, DAY))
    twice = values(await collect(ws, DAY))
    assert once == twice
    async with system_session(ws.sessions) as s:
        n = await s.scalar(
            select(func.count())
            .select_from(OpsWorkspaceStat)
            .where(OpsWorkspaceStat.workspace_id == ws.tenant_id, OpsWorkspaceStat.day == DAY)
        )
    assert n == 1


async def test_credit_and_cost_figures(ws: Workspace) -> None:
    day = today()
    row = await collect(ws, day)
    assert (row.credit_state, row.credits_balance, row.credits_cycle_credited) == (
        "not_metered",
        None,
        None,
    )
    assert (row.credits_used_day, row.credits_used_cycle) == (D(0), D(0))

    await grant(ws, 10)
    run = await add_run(ws, "document_fields", "0.25")
    await add_run(ws, "onboarding_import", "0.05")  # not metered, still a cost
    await record(ws, PAGES, 3, new_key(PAGES), ai_run_ids=[run])
    # 12 more pages: 7 charged (the balance), 5 unfunded.
    await record(ws, PAGES, 12, new_key(PAGES), ai_run_ids=[run])
    row = await collect(ws, day)

    assert row.credit_state == "exhausted"
    assert row.credits_balance == D(0)
    assert row.credits_cycle_credited == D(10)
    assert row.credits_used_day == D(15)
    assert row.credits_unfunded_day == D(5)
    assert row.credits_used_cycle == D(15)
    assert row.credits_unfunded_cycle == D(5)
    assert row.open_credit_requests == 0
    assert row.ai_events == 2
    assert row.cost_usd_mtd == D("0.30")
    assert row.meters_mtd == {PAGES.value: {"quantity": "15", "credits": "15", "cost_usd": "0.25"}}


async def test_snapshot_has_no_customer_content(ws: Workspace) -> None:
    await add_content(ws, locked_at=at(DAY, 6), decided_at=at(DAY, 7))
    await add_activity(ws, at(DAY, 10), [ws.owner_id], insightprobe=1)
    row = await collect(ws, DAY)
    dumped = repr(values(row))
    for text in CONTENT:
        assert text not in dumped
    assert row.first_party_at is not None
    assert row.first_document_issued_at is not None


async def test_counts_only_its_workspace(ws: Workspace, other_ws: Workspace) -> None:
    day = DAY + timedelta(days=1)
    await add_activity(ws, at(day, 9), [uuid.uuid4()], insightprobe=1)
    mine = values(await collect(ws, day))

    # Workspace B gets parties, documents, approvals, activity and usage on the same day.
    await add_content(other_ws, locked_at=at(day, 6), decided_at=at(day, 7))
    await add_activity(other_ws, at(day, 10), [uuid.uuid4(), uuid.uuid4()], insightprobe=5)
    await record(other_ws, PAGES, 9, new_key(PAGES), occurred_at=at(day, 8))
    await grant(other_ws, 50)
    theirs = await collect(other_ws, day)

    assert values(await collect(ws, day)) == mine
    assert mine["events_by_family"] == {"insightprobe": 1}
    assert mine["active_members"] == 1
    assert theirs.events_by_family["insightprobe"] == 5
    assert theirs.active_members == 2
    assert theirs.ai_events == 1
    assert theirs.first_document_issued_at == at(day, 6)
    assert mine["first_document_issued_at"] is None
    assert mine["first_approval_at"] is None
    assert mine["first_ai_use_at"] is None


async def test_platform_workspace_is_never_collected(ws: Workspace) -> None:
    from app.core.platform_ops_constants import PLATFORM_TENANT_ID

    ctx = TenantContext(tenant_id=PLATFORM_TENANT_ID, actor_type=ActorType.SYSTEM)
    assert await OpsInsightsService(ws.sessions).collect_tenant(ctx, DAY) is False
    async with system_session(ws.sessions) as s:
        assert await s.get(OpsWorkspaceStat, (PLATFORM_TENANT_ID, DAY)) is None
