"""Assemble the services the intake workflow writes through, on one tenant session.

The workflow runs in a worker and opens its own short transactions (no model call ever runs
inside one, ADR 0002); this is the worker-side twin of `app/api/deps.py` for the few services it
reuses: requirements/quotations (Orders), rule packs, approvals.
"""

from __future__ import annotations

from app.core.tenancy import TenantContext
from app.db.session import DbSession
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.company import PaymentTermRepository
from app.repositories.follow_up import FollowUpRepositories
from app.repositories.identity import TenantRepository
from app.repositories.memory import MemoryItemRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.orders import (
    OrderLookupRepository,
    PurchaseOrderLineRepository,
    PurchaseOrderRepository,
    QuotationLineRepository,
    QuotationRepository,
    RequirementLineRepository,
    RequirementRepository,
    SalesOrderLineRepository,
    SalesOrderRepository,
)
from app.repositories.reliability import TimerRepository
from app.repositories.rule_pack import (
    DocRequirementRuleRepository,
    DocumentDependencyRepository,
    RulePackRepository,
    RulePackVersionRepository,
    RuleSuggestionRepository,
)
from app.services.approval_service import ApprovalService, ApprovalSettings
from app.services.follow_up_service import FollowUpService, FollowUpServiceSettings
from app.services.followups.memory import ConfirmedMemoryFacts
from app.services.numbering_service import NumberingService
from app.services.order_support import OrderRepositories
from app.services.requirement_service import RequirementService
from app.services.rule_pack_service import RulePackService


def order_repositories(db: DbSession) -> OrderRepositories:
    return OrderRepositories(
        requirements=RequirementRepository(db),
        requirement_lines=RequirementLineRepository(db),
        quotations=QuotationRepository(db),
        quotation_lines=QuotationLineRepository(db),
        sales_orders=SalesOrderRepository(db),
        sales_order_lines=SalesOrderLineRepository(db),
        purchase_orders=PurchaseOrderRepository(db),
        purchase_order_lines=PurchaseOrderLineRepository(db),
        lookups=OrderLookupRepository(db),
        tenants=TenantRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        timers=TimerRepository(db),
        payment_terms=PaymentTermRepository(db),
    )


async def requirement_service(ctx: TenantContext, db: DbSession) -> RequirementService:
    tenant = await TenantRepository(db).get(ctx.tenant_id)
    numbering = NumberingService(
        ctx,
        NumberingRepository(db),
        AuditRepository(db),
        fiscal_year_start_month=tenant.fiscal_year_start_month if tenant is not None else 1,
    )
    # Costs are internal to the analysis; nothing here is shown to a person without cost access.
    return RequirementService(ctx, order_repositories(db), numbering, costs_visible=True)


def rule_pack_service(ctx: TenantContext, db: DbSession) -> RulePackService:
    return RulePackService(
        ctx,
        RulePackRepository(db),
        RulePackVersionRepository(db),
        DocRequirementRuleRepository(db),
        DocumentDependencyRepository(db),
        RuleSuggestionRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )


def approval_service(
    ctx: TenantContext, db: DbSession, settings: ApprovalSettings | None = None
) -> ApprovalService:
    return ApprovalService(ctx, ApprovalRepositories.on(db), settings=settings)


def follow_up_service(
    ctx: TenantContext, db: DbSession, settings: ApprovalSettings | None = None
) -> FollowUpService:
    """Follow-ups chase promises found by the Smart inbox (ADR 0054, 0063)."""
    return FollowUpService(
        ctx,
        FollowUpRepositories.on(db),
        approval_service(ctx, db, settings),
        memory=ConfirmedMemoryFacts(MemoryItemRepository(db)),
        settings=FollowUpServiceSettings.from_config(),
    )
