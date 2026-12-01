"""Shared FastAPI dependencies — assemble services (service ← repositories ← db session).

Endpoints depend on services from here; they never construct repositories or touch the DB directly.

The request's tenant transaction (`get_db`) is used with `scope="function"`: it commits when the
endpoint returns and BEFORE the response is sent, so a failed commit becomes an error response,
never a 2xx for a write that didn't happen.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.auth.base import AuthProvider
from app.clients.auth.factory import get_auth_provider
from app.clients.storage.factory import get_storage
from app.clients.vectors.factory import get_vector_store
from app.core import tenancy
from app.core.config import get_settings
from app.core.constants import ActorType, DependencyName
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.core.permissions import Permission, can_see_costs
from app.core.redis import get_redis
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker, engine, system_session, tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository, UserRepository
from app.repositories.membership import MembershipRepository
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
from app.repositories.party import ContactRepository, PartyAddressRepository, PartyRepository
from app.repositories.product import ProductDGRepository, ProductRepository
from app.repositories.reference import (
    ContainerTypeRepository,
    CountryRepository,
    CurrencyRepository,
    HsRepository,
    ImdgClassRepository,
    IncotermRepository,
    PackageTypeRepository,
    PortRepository,
    UnitRepository,
)
from app.repositories.reliability import IdempotencyRepository, TimerRepository
from app.schemas.auth import CurrentUser
from app.services.activity_service import ActivityService
from app.services.auth_service import AuthService
from app.services.health_service import HealthService
from app.services.idempotency_service import IdempotencyService
from app.services.numbering_service import NumberingService
from app.services.order_support import OrderRepositories
from app.services.party_service import PartyService
from app.services.product_service import ProductService
from app.services.purchase_order_service import PurchaseOrderService
from app.services.quotation_service import QuotationService
from app.services.reference_service import ReferenceRepositories, ReferenceService
from app.services.requirement_service import RequirementService
from app.services.sales_order_service import SalesOrderService
from app.services.tenant_service import TenantService

_bearer = HTTPBearer(auto_error=False)

# ---------------------------------------------------------------- infrastructure


def get_session_factory() -> SessionMaker:
    """Overridden in integration tests to point at the test database."""
    return SessionFactory


def get_auth() -> AuthProvider:
    return get_auth_provider()


# ---------------------------------------------------------------- identity


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    auth: AuthProvider = Depends(get_auth),
) -> CurrentUser:
    """Verify the bearer token and resolve it to our tenant, user and role."""
    if credentials is None:
        raise UnauthorizedError("Sign in to continue.")
    principal = await auth.verify(credentials.credentials)
    current = await AuthService(sessions).resolve(principal)
    request.state.current_user = current
    return current


def get_tenant_context(
    request: Request, current: CurrentUser = Depends(get_current_user)
) -> TenantContext:
    rid = getattr(request.state, "request_id", None)
    return TenantContext(
        tenant_id=current.tenant_id,
        actor_type=ActorType.HUMAN,
        actor_id=current.user_id,
        request_id=rid if isinstance(rid, str) else None,
    )


def require(permission: Permission) -> Callable[..., Awaitable[CurrentUser]]:
    """Endpoint/router dependency: the caller's role must grant `permission`."""

    async def _check(current: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if permission not in current.permissions:
            raise PermissionDeniedError(
                "You don't have permission to do that.",
                context={"permission": permission.value, "role": current.role.value},
            )
        return current

    return _check


async def get_db(
    ctx: TenantContext = Depends(get_tenant_context),
    sessions: SessionMaker = Depends(get_session_factory),
) -> AsyncIterator[AsyncSession]:
    """The request's tenant transaction (RLS-scoped). Commits on success, rolls back on error."""
    with tenancy.use(ctx):
        async with tenant_session(ctx, sessions) as session:
            yield session


DB = Depends(get_db, scope="function")

# ---------------------------------------------------------------- services


def get_party_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> PartyService:
    return PartyService(
        ctx,
        PartyRepository(db),
        PartyAddressRepository(db),
        ContactRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )


def get_product_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> ProductService:
    return ProductService(
        ctx,
        ProductRepository(db),
        ProductDGRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )


def get_tenant_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> TenantService:
    return TenantService(
        ctx, TenantRepository(db), UserRepository(db), MembershipRepository(db), AuditRepository(db)
    )


async def get_numbering_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> NumberingService:
    tenant = await TenantRepository(db).get(ctx.tenant_id)
    fy_start = tenant.fiscal_year_start_month if tenant is not None else 1
    return NumberingService(
        ctx, NumberingRepository(db), AuditRepository(db), fiscal_year_start_month=fy_start
    )


def get_activity_service(db: AsyncSession = DB) -> ActivityService:
    return ActivityService(AuditRepository(db), EventRepository(db))


def get_idempotency_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> IdempotencyService:
    return IdempotencyService(ctx, IdempotencyRepository(db))


# ---------------------------------------------------------------- orders (requirements -> POs)


def _order_repositories(db: AsyncSession) -> OrderRepositories:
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
    )


async def get_requirement_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> RequirementService:
    return RequirementService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=can_see_costs(current.permissions),
    )


async def get_quotation_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> QuotationService:
    return QuotationService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=can_see_costs(current.permissions),
    )


async def get_sales_order_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> SalesOrderService:
    return SalesOrderService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=can_see_costs(current.permissions),
    )


async def get_purchase_order_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PurchaseOrderService:
    return PurchaseOrderService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=can_see_costs(current.permissions),
    )


# ---------------------------------------------------------------- reference data (global, public)


async def get_reference_db(
    sessions: SessionMaker = Depends(get_session_factory),
) -> AsyncIterator[AsyncSession]:
    """A session with no tenant, for global reference data only (tenant tables return nothing)."""
    async with system_session(sessions) as session:
        yield session


def get_reference_service(db: AsyncSession = Depends(get_reference_db)) -> ReferenceService:
    return ReferenceService(
        ReferenceRepositories(
            countries=CountryRepository(db),
            currencies=CurrencyRepository(db),
            ports=PortRepository(db),
            incoterms=IncotermRepository(db),
            units=UnitRepository(db),
            package_types=PackageTypeRepository(db),
            container_types=ContainerTypeRepository(db),
            imdg_classes=ImdgClassRepository(db),
            hs=HsRepository(db),
        )
    )


# ---------------------------------------------------------------- health


async def _ping_postgres() -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _ping_redis() -> None:
    await get_redis().ping()


def get_health_service() -> HealthService:
    settings = get_settings()
    return HealthService(
        {
            DependencyName.POSTGRES: _ping_postgres,
            DependencyName.REDIS: _ping_redis,
            DependencyName.VECTORS: get_vector_store().ping,
            DependencyName.STORAGE: get_storage().ping,
        },
        cell_id=settings.cell_id,
        timeout_s=settings.readiness_timeout_s,
    )
