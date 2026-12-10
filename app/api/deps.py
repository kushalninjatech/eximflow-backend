"""Shared FastAPI dependencies — assemble services (service ← repositories ← db session).

Endpoints depend on services from here; they never construct repositories or touch the DB directly.

The request's tenant transaction (`get_db`) is used with `scope="function"`: it commits when the
endpoint returns and BEFORE the response is sent, so a failed commit becomes an error response,
never a 2xx for a write that didn't happen.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import timedelta

import structlog
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.purser.planner import PlannerSettings
from app.ai.readers.buyer_po import BuyerPoReader
from app.ai.readers.coa import CoaReader
from app.ai.readers.compose_assist import ComposeAssistReader
from app.ai.readers.documents import NameEquivalenceReader
from app.ai.readers.freight_quote import FreightQuoteReader
from app.ai.readers.import_column_mapping import ImportColumnMappingReader
from app.ai.readers.intake import ReplyDraftReader, RequirementExtractReader
from app.ai.readers.payment_advice import PaymentAdviceReader
from app.ai.readers.recovery_wording import RecoveryWordingReader
from app.ai.router.factory import build_model_router
from app.ai.router.router import ModelRouter
from app.api.ratelimits import client_ip, enforce, get_request_rate_limiter, record_auth_failure
from app.clients.auth.base import AuthProvider
from app.clients.auth.factory import get_auth_provider
from app.clients.composio.base import ComposioClient
from app.clients.composio.factory import get_composio
from app.clients.embeddings.factory import get_embeddings
from app.clients.pdf.base import PdfRenderer
from app.clients.pdf.factory import get_pdf_renderer
from app.clients.queue.base import TaskQueue
from app.clients.queue.factory import get_task_queue
from app.clients.ratelimit.base import RateLimiter
from app.clients.scanning.base import VirusScanner
from app.clients.scanning.factory import get_virus_scanner
from app.clients.storage.base import ObjectStorage
from app.clients.storage.factory import get_storage
from app.clients.stream.factory import get_stream_bus
from app.clients.tracking.factory import TrackingProviders, get_tracking_providers
from app.clients.vectors.factory import get_vector_store
from app.clients.webhooks.factory import allow_private_targets
from app.core import copy, tenancy
from app.core.access_policy import (
    FieldClass,
    SensitiveResource,
    cost_documents_visible,
    field_visible,
    payables_visible,
)
from app.core.ai_features import AIFeature
from app.core.approval_constants import ActionType
from app.core.config import Settings, get_settings
from app.core.constants import ActorType, DependencyName
from app.core.exceptions import (
    BadRequestError,
    ConfigError,
    NotFoundError,
    PermissionDeniedError,
    UnauthorizedError,
)
from app.core.permissions import Permission
from app.core.redis import get_redis
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, SessionMaker, engine, system_session, tenant_session
from app.db.vectors import VectorRepository
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.ai_run import AIRunRepositories, ai_run_repositories
from app.repositories.ai_usage import AIUsageRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.archive import DependentsRepository
from app.repositories.bank_submission import (
    BankDiscrepancyRepository,
    BankLookupRepository,
    BankSubmissionDocumentRepository,
    BankSubmissionRepository,
    BankSubmissionShipmentRepository,
)
from app.repositories.buyer_po import (
    BuyerPoDifferenceRepository,
    BuyerPoLineRepository,
    BuyerPoLookupRepository,
    BuyerPoRepository,
)
from app.repositories.buying import BuyingRepositories
from app.repositories.check import CheckRuleRepository, CheckRunRepository, DiscrepancyRepository
from app.repositories.company import (
    ApprovalLimitSettingsRepository,
    CompanyBankAccountRepository,
    CompanyRegistrationRepository,
    PaymentTermRepository,
)
from app.repositories.compose import ComposeRepositories, GeneratedDocumentRepository
from app.repositories.cost_documents import CostDocumentRepository
from app.repositories.country_packs import WorkspaceCountryPackRepository
from app.repositories.credit import (
    CreditHoldRepository,
    ExposureRepository,
    PartyCreditLimitRepository,
)
from app.repositories.customs import (
    CustomsChecklistRepository,
    CustomsDeclarationEventRepository,
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
    CustomsJobChargeRepository,
    CustomsJobRepository,
    CustomsLookupRepository,
)
from app.repositories.dashboard import DashboardRepository
from app.repositories.data_rights import DataRightsRepositories
from app.repositories.desk import DeskRepositories
from app.repositories.document import DocumentRepositories
from app.repositories.document_records import (
    DocumentDataOverrideRepository,
    DocumentRecordRepository,
)
from app.repositories.entity import (
    IntercompanyRepository,
    LegalEntityRepository,
    LocationRepository,
    MembershipEntityRepository,
)
from app.repositories.export import ExportRepository
from app.repositories.extraction import ExtractionRepositories, workflow_scope
from app.repositories.follow_up import FollowUpRepositories
from app.repositories.identity import AuthIdentityRepository, TenantRepository, UserRepository
from app.repositories.imports import (
    ImportedRecordRepository,
    ImportRepository,
    ImportRowRepository,
    MasterDataLookupRepository,
    OpeningLookupRepository,
)
from app.repositories.intake import IntakeLookupRepository
from app.repositories.integration import IntegrationConnectionRepository
from app.repositories.invitation import InvitationRepository
from app.repositories.lc_terms_sheet import LcTermsLookupRepository, LcTermsSheetRepository
from app.repositories.letter_of_credit import (
    LCAmendmentRepository,
    LCConditionRepository,
    LCLinkRepository,
    LCRequiredDocumentRepository,
    LCScrutinyRepository,
    LCTradeRepository,
    LetterOfCreditRepository,
)
from app.repositories.membership import MembershipRepository
from app.repositories.memory import MemoryItemRepository
from app.repositories.message import (
    MessageAttachmentRepository,
    MessageRepository,
    MessageThreadRepository,
)
from app.repositories.messaging import (
    MergeRepository,
    MessageTemplateRepository,
    OutboundMessageRepository,
)
from app.repositories.money import OutgoingPaymentRepository, StatementRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.onboarding import OnboardingRepository
from app.repositories.operations import OperationsRepository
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
from app.repositories.party_bank import PartyBankAccountRepository
from app.repositories.party_document_requirement import PartyDocumentRequirementRepository
from app.repositories.party_kyc import PartyKycRepository
from app.repositories.party_merge import PartyMergeRepository
from app.repositories.party_summary import PartySummaryRepository
from app.repositories.payments import (
    FxRateRepository,
    InvoiceRepository,
    PaymentLookups,
    PaymentRepositories,
    ShippingBillLookupRepository,
)
from app.repositories.platform_access import (
    ApiKeyRepository,
    ApiKeyRequestRepository,
    CustomRoleRepository,
    WebhookDeliveryRepository,
    WebhookSubscriptionRepository,
)
from app.repositories.price_history import PriceHistoryRepository
from app.repositories.price_list import PriceListRepository
from app.repositories.product import ProductDGRepository, ProductRepository
from app.repositories.product_catalog import (
    CatalogReferenceRepository,
    ProductClassificationRepository,
    ProductPackingRepository,
    ProductUnitRepository,
)
from app.repositories.purser import PurserStoreRepositories, purser_store_repositories
from app.repositories.quality import QualityRepositories
from app.repositories.records import (
    CommentRepository,
    FileLinkRepository,
    InteractionRepository,
    MemberDirectory,
    TaskRecordRepository,
)
from app.repositories.reference import (
    ContainerTypeRepository,
    CountryRepository,
    CurrencyRepository,
    HsRepository,
    ImdgClassRepository,
    IncotermRepository,
    PackageTypeRepository,
    PortRepository,
    TariffRepository,
    UnitRepository,
)
from app.repositories.reliability import IdempotencyRepository, OutboxRepository, TimerRepository
from app.repositories.reports import ReportRepository
from app.repositories.rule_pack import (
    DocRequirementRuleRepository,
    DocumentDependencyRepository,
    RulePackRepository,
    RulePackVersionRepository,
    RuleSuggestionRepository,
)
from app.repositories.sales import SalesQueryRepository, SalesRepositories
from app.repositories.samples import (
    SampleLineRepository,
    SampleLookupRepository,
    SampleRepository,
)
from app.repositories.shadow import ShadowRepositories
from app.repositories.shipment import ShipmentRepositories
from app.repositories.shipment_summary import ShipmentSummaryRepository
from app.repositories.subjects import SubjectRepository
from app.repositories.tally import TallyRepositories
from app.repositories.tariff_codes import TariffCodeRepository
from app.repositories.tracking_unit import TrackingUnit
from app.repositories.usage_limits import UsageLimitRepository
from app.repositories.view import SavedViewRepository, ViewPreferenceRepository
from app.schemas.auth import CurrentUser
from app.services.access_service import AccessService
from app.services.activity_service import ActivityService
from app.services.advance_service import AdvanceService
from app.services.ageing_report_service import AgeingReportService
from app.services.ai_feature_service import AIFeatureGate, AIFeatureService
from app.services.ai_run_service import AIRunService
from app.services.ai_usage_service import AIUsageService
from app.services.api_key_auth import ApiKeyAuthenticator, KeyRequest, RateSettings, is_api_key
from app.services.api_key_service import ApiKeyService
from app.services.approval_service import ApprovalApplier, ApprovalService, ApprovalSettings
from app.services.auth_service import AuthService
from app.services.automation_service import AutomationService
from app.services.bank_account_service import ApprovalSettler, BankAccountService, BankSettings
from app.services.bank_submission_service import BankSubmissionService
from app.services.buyer_po_service import (
    BuyerPoGate,
    BuyerPoRepositories,
    BuyerPoService,
    RulePackDocuments,
)
from app.services.certificate_service import CertificateService
from app.services.check_service import CheckService
from app.services.check_workflow_service import CheckWorkflowService
from app.services.collections_service import CollectionsService
from app.services.comment_service import CommentService
from app.services.company_service import BrandSettings, CompanyService
from app.services.compose_service import ComposeService, ComposeSettings
from app.services.consistency_service import ConsistencyService
from app.services.cost_sheet_service import CostSheetService
from app.services.country_pack_service import CountryPackService
from app.services.credit_service import CreditService
from app.services.custom_role_service import CustomRoleService
from app.services.customs_declaration_service import CustomsDeclarationService
from app.services.customs_job_service import CustomsJobService
from app.services.customs_shipping_bills import CustomsShippingBills
from app.services.data_rights_service import DataRightsService, data_rights_settings
from app.services.desk_case_service import DeskCaseService
from app.services.dev_workspace_service import DevWorkspaceService, dev_workspaces_enabled
from app.services.document_editor_service import DocumentEditorService
from app.services.document_field_service import DocumentFieldService
from app.services.document_record_service import DocumentRecordService
from app.services.document_service import DocumentService, DocumentSettings
from app.services.document_template_service import DocumentTemplateService
from app.services.entity_service import EntityService
from app.services.exception_planner_service import ExceptionPlannerService
from app.services.export_service import ExportService, export_settings
from app.services.extraction_service import ExtractionService
from app.services.file_service import FileService
from app.services.follow_up_service import FollowUpService, FollowUpServiceSettings
from app.services.followups.memory import ConfirmedMemoryFacts, MemoryFactsSource
from app.services.freight_quote_service import FreightQuoteService, MessageTextSource
from app.services.goods_receipt_service import GoodsReceiptService
from app.services.health_service import HealthService
from app.services.idempotency_service import IdempotencyService
from app.services.import_service import (
    ColumnMapper,
    ImportService,
    NoColumnMapper,
    ReaderColumnMapper,
)
from app.services.imports.opening.kit import OpeningKit, workspace_facts
from app.services.imports.opening.refs import WorkspaceFacts
from app.services.inbox_actions_service import InboxActionsService
from app.services.inbox_ai_service import InboxAIService
from app.services.inbox_service import InboxService
from app.services.incentive_service import IncentiveService
from app.services.inspection_service import InspectionService
from app.services.integration_service import IntegrationService
from app.services.interaction_service import InteractionService
from app.services.invoice_lifecycle_service import InvoiceLifecycleService
from app.services.lc_terms_check import TermsSheetChecker
from app.services.lc_terms_sheet_service import LcTermsRepositories, LcTermsSheetService
from app.services.letter_of_credit_service import CoordinatorShipmentLC, LetterOfCreditService
from app.services.location_service import LocationService
from app.services.memory_index import MemoryIndex
from app.services.memory_service import MemoryService
from app.services.message_service import MessageService
from app.services.message_template_service import MessageTemplateService
from app.services.notification_service import NotificationService
from app.services.numbering_service import NumberingService
from app.services.onboarding_service import OnboardingService
from app.services.operations_service import OperationsService
from app.services.order_support import Actor, OrderRepositories
from app.services.outgoing_payment_service import OutgoingPaymentService
from app.services.owner_dashboard_service import OwnerDashboardService
from app.services.packing_list_service import PackingListService
from app.services.party_document_requirement_service import PartyDocumentRequirementService
from app.services.party_kyc_service import PartyKycService
from app.services.party_merge_service import PartyMergeService
from app.services.party_service import PartyService
from app.services.party_summary_service import PartySummaryService
from app.services.payee_checks import BankVerificationApplier
from app.services.payment_advice_service import PaymentAdviceService
from app.services.payment_service import PaymentService
from app.services.payment_term_service import PaymentTermService
from app.services.payments.shipping_bills import ShippingBillDirectory
from app.services.payments_support import ShipmentSignals
from app.services.pipeline_service import PipelineService
from app.services.price_history_service import PriceHistoryService
from app.services.price_list_service import PriceListService
from app.services.product_catalog_service import CatalogRepositories, ProductCatalogService
from app.services.product_certificate_service import ProductCertificateService
from app.services.product_index_service import ProductIndexService
from app.services.product_records import ProductRecords
from app.services.product_service import ProductService
from app.services.product_spec_service import ProductSpecService
from app.services.product_supplier_service import ProductSupplierService
from app.services.profile_service import ProfileService, ProfileSettings
from app.services.purchase_order_service import PurchaseOrderService
from app.services.purser.sources import ModuleSources
from app.services.purser_service import PurserService, PurserSettings
from app.services.quotation_service import QuotationService
from app.services.realisation_service import RealisationService
from app.services.realised_fx_service import RealisedFxService
from app.services.receivables_service import ReceivablesService
from app.services.record_changes import RecordChangeApplier, ShipmentRecordChanges
from app.services.recovery_wording import (
    ReaderRecoveryWriter,
    RecoveryWriter,
    TemplateRecoveryWriter,
)
from app.services.reference_service import ReferenceRepositories, ReferenceService
from app.services.remittance_service import RemittanceService
from app.services.report_service import ReportService
from app.services.requirement_analysis_service import RequirementAnalysisService
from app.services.requirement_service import RequirementService
from app.services.rule_pack_service import RulePackService
from app.services.rule_suggestion_applier import RuleSuggestionApplier
from app.services.sales_order_service import SalesOrderService
from app.services.sample_service import SampleRepositories, SampleService
from app.services.screening.confirm_guard import SanctionsConfirmGuard
from app.services.screening.service import PartyScreeningRepositories, PartyScreeningService
from app.services.screening_service import ScreeningService
from app.services.search_service import SearchService
from app.services.shadow.accuracy import AccuracyService
from app.services.shipment_check_service import ShipmentCheckService
from app.services.shipment_order_service import ShipmentFromOrderService
from app.services.shipment_service import ShipmentService
from app.services.shipment_summary_service import ShipmentSummaryService
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.signals import TrackSignals
from app.services.shipping_instructions_service import ShippingInstructionsService
from app.services.skill_service import SkillService
from app.services.statement_service import StatementService
from app.services.stock_service import PurchasingSettingsService, StockService
from app.services.stream_service import StreamService, StreamSettings
from app.services.subject_access import SubjectAccess
from app.services.supplier_coa_service import SupplierCoaService
from app.services.tally.bridge import (
    BridgeAuthenticator,
    BridgeIdentity,
    BridgeSettings,
    TallyBridgeService,
)
from app.services.tally.service import TallyService
from app.services.task_service import TaskService
from app.services.tenant_service import TenantService
from app.services.tracking_service import TrackingService
from app.services.tracking_sync_service import TrackingSyncService
from app.services.tracking_wiring import build_tracking_service, tracking_settings
from app.services.transport_document_service import TransportDocumentService
from app.services.vendor_bill_service import VendorBillService
from app.services.vgm_service import VgmService
from app.services.view_service import ViewService
from app.services.webhook_service import WebhookService
from app.services.webhooks.service import WebhookService as OutboundWebhookService

_bearer = HTTPBearer(auto_error=False)
# The Tally bridge's own key (ADR 0115): a separate scheme, accepted only on `/bridge/tally/*`.
_bridge_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="TallyBridgeKey",
    description="A Tally bridge key (`eftb_…`), created in Integrations → Tally.",
)
# The legal entity the caller works in (the entity switcher, ADR 0130 §3).
ENTITY_HEADER = "X-Entity-Id"

# ---------------------------------------------------------------- infrastructure


def get_session_factory() -> SessionMaker:
    """Overridden in integration tests to point at the test database."""
    return SessionFactory


def get_auth() -> AuthProvider:
    return get_auth_provider()


def get_object_storage() -> ObjectStorage:
    """Overridden in tests (fake storage, or RustFS from the test stack)."""
    return get_storage()


def get_upload_scanner() -> VirusScanner:
    return get_virus_scanner()


def get_queue() -> TaskQueue:
    """Overridden in tests with the fake queue."""
    return get_task_queue()

    return get_storage()


def get_composio_client() -> ComposioClient:
    return get_composio()


def get_tracking_provider_registry() -> TrackingProviders:
    """Overridden in tests with a registry holding a scripted fake."""
    return get_tracking_providers()


# ---------------------------------------------------------------- identity


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    auth: AuthProvider = Depends(get_auth),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
) -> CurrentUser:
    """Verify the bearer token and resolve it to our tenant, user and role. Refused tokens count
    towards a per-IP limit (ADR 0066). A workspace API key (`efk_…`, ADR 0146) resolves to the
    member it acts for, narrowed to its scopes, on public operations only."""
    if credentials is None:
        raise UnauthorizedError("Sign in to continue.")
    if is_api_key(credentials.credentials):
        return await _api_key_principal(request, credentials.credentials, sessions, limiter)
    try:
        principal = await auth.verify(credentials.credentials)
        current = await AuthService(sessions).resolve(principal, entity_id=_entity_header(request))
    except UnauthorizedError:
        await record_auth_failure(request, limiter)
        raise
    request.state.current_user = current
    # --- #714 platform holds (ADR 0704): a held workspace's members reach only the routes that
    # explain the hold; checked before any permission check.
    if current.workspace_hold is not None:
        from app.core.platform_ops_constants import HOLD_ALLOWED_ROUTES
        from app.services.workspace_hold_service import hold_refusal

        template = getattr(request.scope.get("route"), "path_format", None)
        path = (
            template.removeprefix(get_settings().api_v1_prefix)
            if isinstance(template, str)
            else None
        )
        if (request.method, path) not in HOLD_ALLOWED_ROUTES:
            raise hold_refusal(current.workspace_hold)
    return current


def _entity_header(request: Request) -> uuid.UUID | None:
    """`X-Entity-Id`: the legal entity the caller works in (the entity switcher, ADR 0130 §3)."""
    raw = request.headers.get(ENTITY_HEADER)
    if raw is None or not raw.strip():
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError as exc:
        raise BadRequestError(copy.ENTITIES["header_invalid"]) from exc


async def _api_key_principal(
    request: Request, token: str, sessions: SessionMaker, limiter: RateLimiter
) -> CurrentUser:
    settings = get_settings()
    route = request.scope.get("route")
    rid = getattr(request.state, "request_id", None)
    authenticator = ApiKeyAuthenticator(
        sessions,
        limiter,
        RateSettings(
            enabled=settings.http_rate_limits,
            default_per_minute=settings.api_key_requests_per_minute,
        ),
    )
    try:
        current = await authenticator.authenticate(
            token,
            KeyRequest(
                method=request.method,
                path=request.url.path,
                operation=getattr(route, "name", None),
                ip=client_ip(request),
                request_id=rid if isinstance(rid, str) else None,
            ),
            entity_id=_entity_header(request),
        )
    except UnauthorizedError:
        await record_auth_failure(request, limiter)
        raise
    structlog.contextvars.bind_contextvars(api_key_id=str(current.api_key_id))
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
        entity_id=current.entity_id,
        entity_scope=current.entity_ids,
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


def require_any(*permissions: Permission) -> Callable[..., Awaitable[CurrentUser]]:
    """Endpoint/router dependency: the caller's role must grant at least one of `permissions`."""

    async def _check(current: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not any(p in current.permissions for p in permissions):
            raise PermissionDeniedError(
                "You don't have permission to do that.",
                context={
                    "permissions": [p.value for p in permissions],
                    "role": current.role.value,
                },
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

# ---------------------------------------------------------------- AI feature switches (ADR 0080)


def get_ai_feature_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AIFeatureService:
    return AIFeatureService(
        ctx, AIFeatureSettingRepository(db), AuditRepository(db), EventRepository(db)
    )


def get_ai_usage_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AIUsageService:
    return AIUsageService(
        ctx,
        AIUsageRepository(db),
        AuditRepository(db),
        EventRepository(db),
        UsageLimitRepository(db),
    )


def require_ai(feature: AIFeature) -> Callable[..., Awaitable[None]]:
    """Endpoint dependency for a route that only makes sense with AI: 409 `ai_feature_disabled`
    when the feature is off for the deployment or the workspace."""

    async def _check(features: AIFeatureService = Depends(get_ai_feature_service)) -> None:
        await features.require(feature)

    return _check


def get_desk_case_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> DeskCaseService:
    """Desk cases (ADR 0211): reads, pause/resume and wake, on the request's transaction."""
    return DeskCaseService(ctx, DeskRepositories.on(db), features)


def get_ai_feature_gate(sessions: SessionMaker = Depends(get_session_factory)) -> AIFeatureGate:
    """The switches in short transactions of their own (services that hold none across calls)."""
    return AIFeatureGate.on(sessions)


def get_accuracy_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    features: AIFeatureService = Depends(get_ai_feature_service),
    current: CurrentUser = Depends(get_current_user),
) -> AccuracyService:
    """The accuracy dashboard (ADR 0212): shadow runs, matches and daily metrics. Reads history
    only, so it works with AI switched off. Samples from supplier-cost documents follow the
    reader's field policy (ADR 0145)."""
    return AccuracyService(
        ctx,
        ShadowRepositories.for_session(db),
        features,
        cost_documents=(
            None if cost_documents_visible(current.policy) else CostDocumentRepository(db)
        ),
    )


# ---------------------------------------------------------------- services


def get_party_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PartyService:
    return PartyService(
        ctx,
        PartyRepository(db),
        PartyAddressRepository(db),
        ContactRepository(db),
        AuditRepository(db),
        EventRepository(db),
        payment_terms=PaymentTermRepository(db),
        dependents=DependentsRepository(db),
        permissions=current.permissions,
    )


def get_party_screening_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    sessions: SessionMaker = Depends(get_session_factory),
) -> PartyScreeningService:
    """Sanctions and denied-party screening, holds and decisions (ADRs 0234, 0235). A hold
    records an on-the-spot screening in a transaction of its own (`sessions`)."""
    return PartyScreeningService(
        ctx, PartyScreeningRepositories.on(db), permissions=current.permissions, sessions=sessions
    )


def get_product_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ProductService:
    return ProductService(
        ctx,
        ProductRepository(db),
        ProductDGRepository(db),
        AuditRepository(db),
        EventRepository(db),
        TimerRepository(db),
        dependents=DependentsRepository(db),
        permissions=current.permissions,
        catalog=_catalog_repositories(db),
    )


# ---------------------------------------------------------------- products and pricing (C1)


def _catalog_repositories(db: AsyncSession) -> CatalogRepositories:
    return CatalogRepositories(
        classifications=ProductClassificationRepository(db),
        units=ProductUnitRepository(db),
        packings=ProductPackingRepository(db),
        reference=CatalogReferenceRepository(db),
    )


def get_product_catalog_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ProductCatalogService:
    return ProductCatalogService(
        ctx,
        ProductRepository(db),
        _catalog_repositories(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )


def get_price_history_service(db: AsyncSession = DB) -> PriceHistoryService:
    return PriceHistoryService(ProductRepository(db), PriceHistoryRepository(db))


# ---------------------------------------------------------------- record framework (ADR 0075)


def get_subject_access(
    db: AsyncSession = DB, current: CurrentUser = Depends(get_current_user)
) -> SubjectAccess:
    return SubjectAccess(current.permissions, SubjectRepository(db), policy=current.policy)


def get_task_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
) -> TaskService:
    return TaskService(
        ctx,
        access,
        TaskRecordRepository(db),
        MemberDirectory(db),
        ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db)),
        AuditRepository(db),
        EventRepository(db),
        TimerRepository(db),
    )


def get_comment_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
) -> CommentService:
    return CommentService(
        ctx,
        access,
        CommentRepository(db),
        MemberDirectory(db),
        AuditRepository(db),
        EventRepository(db),
    )


def get_interaction_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    # --- #319 interactions: the follow-up task is made and moved by the task service
    tasks: TaskService = Depends(get_task_service),
) -> InteractionService:
    return InteractionService(
        ctx,
        access,
        InteractionRepository(db),
        ContactRepository(db),
        AuditRepository(db),
        EventRepository(db),
        tasks,
        MemberDirectory(db),
    )


def get_notification_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> NotificationService:
    return NotificationService(
        ctx,
        current.user_id,
        NotificationRepository(db),
        NotificationPreferenceRepository(db),
        MemberDirectory(db),
        TenantRepository(db),
        TimerRepository(db),
        OutboxRepository(db),
        AuditRepository(db),
    )


def get_search_service(
    db: AsyncSession = DB, access: SubjectAccess = Depends(get_subject_access)
) -> SearchService:
    return SearchService(access, SubjectRepository(db))


def get_document_repositories(db: AsyncSession = DB) -> DocumentRepositories:
    return DocumentRepositories.for_session(db)


def get_document_service(
    db: AsyncSession = DB,
    repos: DocumentRepositories = Depends(get_document_repositories),
    ctx: TenantContext = Depends(get_tenant_context),
    storage: ObjectStorage = Depends(get_object_storage),
    scanner: VirusScanner = Depends(get_upload_scanner),
    queue: TaskQueue = Depends(get_queue),
    current: CurrentUser = Depends(get_current_user),
) -> DocumentService:
    settings = get_settings()
    return DocumentService(
        ctx,
        repos,
        storage,
        scanner,
        queue,
        DocumentSettings(
            max_bytes=settings.document_max_bytes,
            signed_url_ttl=timedelta(seconds=settings.document_signed_url_ttl_s),
            api_prefix=settings.api_v1_prefix,
        ),
        shipment_facts=TrackSignals(
            ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
        ),
        costs_visible=cost_documents_visible(current.policy),
    )


def get_file_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    documents: DocumentService = Depends(get_document_service),
) -> FileService:
    return FileService(
        ctx, access, FileLinkRepository(db), documents, AuditRepository(db), EventRepository(db)
    )


def get_report_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ReportService:
    return ReportService(
        ctx,
        current.permissions,
        ReportRepository(db),
        TenantRepository(db),
        policy=current.policy,
    )


def get_export_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    queue: TaskQueue = Depends(get_queue),
    storage: ObjectStorage = Depends(get_object_storage),
    reports: ReportService = Depends(get_report_service),
) -> ExportService:
    return ExportService(
        ctx,
        current.permissions,
        ExportRepository(db),
        AuditRepository(db),
        EventRepository(db),
        queue,
        storage,
        export_settings(get_settings()),
        reports,
        policy=current.policy,
    )


def get_document_field_service(
    repos: DocumentRepositories = Depends(get_document_repositories),
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> DocumentFieldService:
    # Bank details on documents are shown in full only to people with finance access, unless
    # their role hides them (ADR 0145).
    return DocumentFieldService(
        ctx,
        repos,
        reveal_sensitive=field_visible(current.policy, FieldClass.BANK, SensitiveResource.DOCUMENT),
        costs_visible=cost_documents_visible(current.policy),
    )


def get_extraction_service(
    db: AsyncSession = DB,
    repos: DocumentRepositories = Depends(get_document_repositories),
    ctx: TenantContext = Depends(get_tenant_context),
    queue: TaskQueue = Depends(get_queue),
    current: CurrentUser = Depends(get_current_user),
) -> ExtractionService:
    return ExtractionService(
        ctx,
        repos,
        ExtractionRepositories.for_session(db),
        queue,
        reveal_sensitive=field_visible(current.policy, FieldClass.BANK, SensitiveResource.DOCUMENT),
        costs_visible=cost_documents_visible(current.policy),
    )


def get_check_workflow_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> CheckWorkflowService:
    """No request transaction: the workflow opens short ones and holds none across model calls."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    router = build_model_router(AIRunService(scope))
    return CheckWorkflowService(
        workflow_scope(sessions), NameEquivalenceReader(router), approvals=approval_settings()
    )


def get_data_rights_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    queue: TaskQueue = Depends(get_queue),
    storage: ObjectStorage = Depends(get_object_storage),
) -> DataRightsService:
    return DataRightsService(
        ctx,
        DataRightsRepositories.on(db),
        queue,
        storage,
        data_rights_settings(get_settings()),
    )


def get_custom_role_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CustomRoleService:
    return CustomRoleService(
        ctx, CustomRoleRepository(db), AuditRepository(db), EventRepository(db)
    )


def get_api_key_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> ApiKeyService:
    return ApiKeyService(
        ctx,
        ApiKeyRepository(db),
        ApiKeyRequestRepository(db),
        CustomRoleRepository(db),
        AuditRepository(db),
        EventRepository(db),
        default_rate_per_minute=get_settings().api_key_requests_per_minute,
    )


def get_outbound_webhook_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> OutboundWebhookService:
    return OutboundWebhookService(
        ctx,
        WebhookSubscriptionRepository(db),
        WebhookDeliveryRepository(db),
        CustomRoleRepository(db),
        OutboxRepository(db),
        AuditRepository(db),
        EventRepository(db),
        allow_private_targets=allow_private_targets(get_settings()),
    )


def get_tenant_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    sessions: SessionMaker = Depends(get_session_factory),
    roles: CustomRoleService = Depends(get_custom_role_service),
) -> TenantService:
    return TenantService(
        ctx,
        TenantRepository(db),
        UserRepository(db),
        MembershipRepository(db),
        AuditRepository(db),
        EventRepository(db),
        screening=ScreeningService(sessions),
        entities=LegalEntityRepository(db),
        roles=roles,
        role_repo=CustomRoleRepository(db),
        invitations=InvitationRepository(db),
        usage_limits=UsageLimitRepository(db),
    )


def get_app_settings() -> Settings:
    """The deployment's settings, as a dependency (tests override it)."""
    return get_settings()


def get_dev_workspace_service(
    settings: Settings = Depends(get_app_settings),
    sessions: SessionMaker = Depends(get_session_factory),
) -> DevWorkspaceService:
    """404 (not 403) outside development and test: the route must look absent (ADR 0120 §5)."""
    if not dev_workspaces_enabled(settings):
        raise NotFoundError("Not found.")
    return DevWorkspaceService(sessions, settings)


def get_onboarding_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> OnboardingService:
    return OnboardingService(
        ctx,
        OnboardingRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )


# ---------------------------------------------------------------- access and company (ADR 0077-0079)


def get_profile_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    storage: ObjectStorage = Depends(get_object_storage),
    scanner: VirusScanner = Depends(get_upload_scanner),
) -> ProfileService:
    return ProfileService(
        ctx,
        current,
        users=UserRepository(db),
        tenants=TenantRepository(db),
        memberships=MembershipRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        storage=storage,
        scanner=scanner,
        settings=ProfileSettings(signature_max_bytes=get_settings().signature_max_bytes),
    )


def get_access_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AccessService:
    settings = get_settings()
    return AccessService(
        ctx,
        invitations=InvitationRepository(db),
        memberships=MembershipRepository(db),
        tenants=TenantRepository(db),
        identities=AuthIdentityRepository(db),
        outbox=OutboxRepository(db),
        limits=ApprovalLimitSettingsRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        auth_provider=settings.auth_provider,
        invitation_ttl=timedelta(days=settings.invitation_expiry_days),
        redirect_url=settings.invitation_redirect_url,
        api_keys=ApiKeyRepository(db),
        usage_limits=UsageLimitRepository(db),
    )


def get_company_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    storage: ObjectStorage = Depends(get_object_storage),
    scanner: VirusScanner = Depends(get_upload_scanner),
) -> CompanyService:
    settings = get_settings()
    return CompanyService(
        ctx,
        entities=LegalEntityRepository(db),
        locations=LocationRepository(db),
        tenants=TenantRepository(db),
        registrations=CompanyRegistrationRepository(db),
        timers=TimerRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        storage=storage,
        scanner=scanner,
        settings=BrandSettings(
            logo_max_bytes=settings.brand_logo_max_bytes,
            letterhead_max_bytes=settings.brand_letterhead_max_bytes,
        ),
        permissions=current.permissions,
    )


def bank_account_service(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    reveal: bool,
    settler: ApprovalSettler | None = None,
    permissions: frozenset[Permission] = frozenset(),
) -> BankAccountService:
    return BankAccountService(
        ctx,
        entities=LegalEntityRepository(db),
        company=CompanyBankAccountRepository(db),
        party_accounts=PartyBankAccountRepository(db),
        parties=PartyRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        reveal=reveal,
        settler=settler,
        settings=BankSettings(cooling=timedelta(hours=get_settings().bank_change_cooling_hours)),
        permissions=permissions,
    )


def get_payment_term_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PaymentTermService:
    return PaymentTermService(
        ctx,
        PaymentTermRepository(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )


def get_party_summary_service(
    db: AsyncSession = DB, current: CurrentUser = Depends(get_current_user)
) -> PartySummaryService:
    return PartySummaryService(
        PartyRepository(db),
        PartySummaryRepository(db),
        PartyBankAccountRepository(db),
        money_visible=Permission.FINANCE_READ in current.permissions,
    )


async def get_numbering_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> NumberingService:
    tenant = await TenantRepository(db).get(ctx.tenant_id)
    fy_start = tenant.fiscal_year_start_month if tenant is not None else 1
    return NumberingService(
        ctx, NumberingRepository(db), AuditRepository(db), fiscal_year_start_month=fy_start
    )


def get_price_list_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    numbering: NumberingService = Depends(get_numbering_service),
) -> PriceListService:
    return PriceListService(
        ctx,
        PriceListRepository(db),
        ProductUnitRepository(db),
        CatalogReferenceRepository(db),
        AuditRepository(db),
        EventRepository(db),
        numbering,
        permissions=current.permissions,
    )


def get_activity_service(
    db: AsyncSession = DB, access: SubjectAccess = Depends(get_subject_access)
) -> ActivityService:
    return ActivityService(AuditRepository(db), EventRepository(db), access)


def get_idempotency_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> IdempotencyService:
    return IdempotencyService(ctx, IdempotencyRepository(db))


def get_shipment_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> ShipmentService:
    repos = ShipmentRepositories.from_session(db)
    unit = TrackingUnit.on(db)
    return ShipmentService(
        ctx,
        repos,
        ShipmentCoordinator(ctx, repos, numbering),
        TenantRepository(db),
        map_overlay=TrackingService(ctx, unit.tracking, unit.shipments),
    )


def get_shipment_summary_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ShipmentSummaryService:
    repos = ShipmentRepositories.from_session(db)
    return ShipmentSummaryService(
        repos,
        ShipmentCoordinator(ctx, repos),
        ShipmentSummaryRepository(db),
        money_visible=Permission.FINANCE_READ in current.permissions,
    )


def get_transport_document_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> TransportDocumentService:
    repos = ShipmentRepositories.from_session(db)
    return TransportDocumentService(repos, ShipmentCoordinator(ctx, repos))


def get_party_document_requirement_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PartyDocumentRequirementService:
    return PartyDocumentRequirementService(
        ctx,
        PartyDocumentRequirementRepository(db),
        PartyRepository(db),
        AuditRepository(db),
        EventRepository(db),
        ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db)),
        permissions=current.permissions,
    )


def get_view_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    reports: ReportService = Depends(get_report_service),
) -> ViewService:
    return ViewService(
        ctx,
        ViewPreferenceRepository(db),
        SavedViewRepository(db),
        AuditRepository(db),
        can_manage_team=Permission.SETTINGS_MANAGE in current.permissions,
        reports=reports,
    )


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
        payment_terms=PaymentTermRepository(db),
        sales=SalesRepositories.on(db),
        entities=LegalEntityRepository(db),
        locations=LocationRepository(db),
    )


def _actor(current: CurrentUser) -> Actor:
    return Actor(
        role=current.role, membership_id=current.membership_id, permissions=current.permissions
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
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.QUOTATION),
        policy=current.policy,
    )


async def get_cost_sheet_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CostSheetService:
    return CostSheetService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.COST_SHEET),
        # Export incentive rates from country-pack data (ADR 0138).
        tariff_codes=TariffCodeRepository(db),
        policy=current.policy,
    )


async def get_pipeline_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PipelineService:
    return PipelineService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.QUOTATION),
        policy=current.policy,
    )


# ---------------------------------------------------------------- rule packs, checks, LCs


def get_rule_pack_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> RulePackService:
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


async def get_purchase_order_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    rule_packs: RulePackService = Depends(get_rule_pack_service),
) -> PurchaseOrderService:
    """Import purchase orders list what the destination's rule packs require (ADR 0139)."""
    return PurchaseOrderService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=field_visible(
            current.policy, FieldClass.COST, SensitiveResource.PURCHASE_ORDER
        ),
        rule_packs=rule_packs,
        policy=current.policy,
    )


# ---------------------------------------------------------------- entities and locations (ADR 0130)


def get_location_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> LocationService:
    return LocationService(
        ctx,
        locations=LocationRepository(db),
        entities=LegalEntityRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        permissions=current.permissions,
    )


async def get_entity_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    rule_packs: RulePackService = Depends(get_rule_pack_service),
) -> EntityService:
    numbering = await get_numbering_service(db, ctx)
    return EntityService(
        ctx,
        entities=LegalEntityRepository(db),
        members=MembershipEntityRepository(db),
        intercompany=IntercompanyRepository(db),
        parties=PartyRepository(db),
        tenants=TenantRepository(db),
        sales_orders=SalesOrderRepository(db),
        sales_order_lines=SalesOrderLineRepository(db),
        fx_rates=FxRateRepository(db),
        numbering=numbering,
        audit=AuditRepository(db),
        events=EventRepository(db),
        # The inter-company purchase order is an import PO like any other (ADR 0139).
        purchase_orders=PurchaseOrderService(
            ctx,
            _order_repositories(db),
            numbering,
            costs_visible=field_visible(
                current.policy, FieldClass.COST, SensitiveResource.PURCHASE_ORDER
            ),
            rule_packs=rule_packs,
            policy=current.policy,
        ),
        permissions=current.permissions,
    )


# ---------------------------------------------------------------- buying and stock (ADRs 0139-0141)


async def get_vendor_bill_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> VendorBillService:
    """Supplier bills are costs and a supplier: roles that may not see both get 403
    `costs_hidden` (ADR 0145)."""
    return VendorBillService(
        ctx,
        BuyingRepositories.on(db),
        await get_numbering_service(db, ctx),
        costs_visible=payables_visible(current.policy, SensitiveResource.VENDOR_BILL),
    )


async def get_goods_receipt_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> GoodsReceiptService:
    """Receipts match their purchase order's draft bills again; that matching is internal and
    shows nothing to the caller, so it runs with costs visible. Who supplied a receipt follows
    the caller's field policy (ADR 0145)."""
    repos = BuyingRepositories.on(db)
    numbering = await get_numbering_service(db, ctx)
    bills = VendorBillService(ctx, repos, numbering, costs_visible=True)
    return GoodsReceiptService(
        ctx,
        repos,
        numbering,
        bills=bills,
        suppliers_visible=field_visible(
            current.policy, FieldClass.SUPPLIER, SensitiveResource.STOCK
        ),
    )


async def get_stock_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> StockService:
    return StockService(
        ctx,
        BuyingRepositories.on(db),
        await get_numbering_service(db, ctx),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.STOCK),
        suppliers_visible=field_visible(
            current.policy, FieldClass.SUPPLIER, SensitiveResource.STOCK
        ),
    )


async def get_purchasing_settings_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> PurchasingSettingsService:
    return PurchasingSettingsService(
        ctx, BuyingRepositories.on(db), await get_numbering_service(db, ctx), costs_visible=True
    )


def get_letter_of_credit_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> LetterOfCreditService:
    return LetterOfCreditService(
        ctx,
        LetterOfCreditRepository(db),
        LCRequiredDocumentRepository(db),
        LCConditionRepository(db),
        LCAmendmentRepository(db),
        AuditRepository(db),
        EventRepository(db),
        # ADR 0099: links, scrutiny, drawings, and the shipment's lc_id via the coordinator.
        links=LCLinkRepository(db),
        scrutiny=LCScrutinyRepository(db),
        trade=LCTradeRepository(db),
        shipments=CoordinatorShipmentLC(
            ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
        ),
        # Deviations from the LC terms sheet the buyer was sent (ADR 0137).
        terms_sheets=TermsSheetChecker(LcTermsSheetRepository(db), LcTermsLookupRepository(db)),
    )


def get_check_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    lcs: LetterOfCreditService = Depends(get_letter_of_credit_service),
) -> CheckService:
    return CheckService(
        ctx,
        CheckRuleRepository(db),
        CheckRunRepository(db),
        DiscrepancyRepository(db),
        lcs,
        AuditRepository(db),
        EventRepository(db),
    )


def approval_settings() -> ApprovalSettings:
    return ApprovalSettings.from_config()


def get_memory_index() -> MemoryIndex | None:
    """Vector side of memory retrieval; None when no embedding provider is configured (memory
    then works from Postgres only)."""
    try:
        embeddings = get_embeddings()
    except ConfigError:
        return None
    return MemoryIndex(VectorRepository(get_vector_store()), embeddings)


def _memory_service(
    db: AsyncSession, ctx: TenantContext, index: MemoryIndex | None
) -> MemoryService:
    return MemoryService(
        ctx,
        MemoryItemRepository(db),
        PartyRepository(db),
        ProductRepository(db),
        AuditRepository(db),
        EventRepository(db),
        index=index,
        features=AIFeatureSettingRepository(db),
    )


def get_approval_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    index: MemoryIndex | None = Depends(get_memory_index),
    current: CurrentUser = Depends(get_current_user),
) -> ApprovalService:
    # Internal actions (ADR 0058) are applied in the approval's own transaction.
    appliers: dict[ActionType, ApprovalApplier] = {
        ActionType.CONFIRM_MEMORY: _memory_service(db, ctx, index),
        ActionType.ADOPT_RULE: RuleSuggestionApplier(get_rule_pack_service(db, ctx)),
        # Approving "change bank details" is the second person's verification (ADR 0079).
        ActionType.CHANGE_BANK_DETAILS: BankVerificationApplier(
            bank_account_service(db, ctx, reveal=False), PartyBankAccountRepository(db)
        ),
        # A record change AI proposed, applied by the approving person (ADR 0211).
        ActionType.APPLY_RECORD_CHANGE: RecordChangeApplier(
            {
                "shipment": ShipmentRecordChanges(
                    ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
                )
            }
        ),
        # --- #349 import lc: an approved LC application moves the LC to `applied` (ADR 0397).
        ActionType.SUBMIT_LC_APPLICATION: _lc_application_applier(db, ctx),
        # --- #350 import lc presentations: an approved waiver accepts the documents.
        ActionType.ACCEPT_LC_DISCREPANCIES: _lc_discrepancy_applier(db, ctx),
        # --- #264 report schedules: approving outside recipients activates the schedule.
        ActionType.APPROVE_REPORT_SCHEDULE: _report_schedule_applier(db, ctx),
    }
    return ApprovalService(
        ctx,
        ApprovalRepositories.on(db),
        settings=approval_settings(),
        appliers=appliers,
        policy=current.policy,
    )


def get_bank_account_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    approvals: ApprovalService = Depends(get_approval_service),
) -> BankAccountService:
    # Full numbers only for owners and finance; everyone else gets them masked.
    return bank_account_service(
        db,
        ctx,
        reveal=field_visible(current.policy, FieldClass.BANK, SensitiveResource.BANK_ACCOUNT),
        settler=approvals,
        permissions=current.permissions,
    )


def get_memory_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    index: MemoryIndex | None = Depends(get_memory_index),
) -> MemoryService:
    # Deciding a memory on its own screen settles the approval that asked about it.
    return MemoryService(
        ctx,
        MemoryItemRepository(db),
        PartyRepository(db),
        ProductRepository(db),
        AuditRepository(db),
        EventRepository(db),
        index=index,
        settler=ApprovalService(ctx, ApprovalRepositories.on(db), settings=approval_settings()),
        features=AIFeatureSettingRepository(db),
    )


# ---------------------------------------------------------------- Purser, skills


def get_ai_router(sessions: SessionMaker = Depends(get_session_factory)) -> ModelRouter:
    """The model router recording `ai_runs` in their own short transactions (overridden in tests
    with a router over scripted fake providers)."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    return build_model_router(AIRunService(scope))


def get_purser_service(
    sessions: SessionMaker = Depends(get_session_factory),
    router: ModelRouter = Depends(get_ai_router),
    index: MemoryIndex | None = Depends(get_memory_index),
) -> PurserService:
    """No request transaction: a turn opens short ones around (never across) model calls."""
    settings = get_settings()
    return PurserService.on_sessions(
        sessions,
        router,
        get_stream_bus().publish,
        settings=PurserSettings(
            planner=PlannerSettings(
                max_steps=settings.purser_max_steps,
                max_turn_cost_usd=settings.purser_max_turn_cost_usd,
            )
        ),
        approval_settings=approval_settings(),
        memory_index=index,
        sources=ModuleSources(sessions),
        features=AIFeatureGate.on(sessions),
    )


def get_skill_service(
    sessions: SessionMaker = Depends(get_session_factory),
    ctx: TenantContext = Depends(get_tenant_context),
    router: ModelRouter = Depends(get_ai_router),
) -> SkillService:
    def scope(c: TenantContext) -> AbstractAsyncContextManager[PurserStoreRepositories]:
        return purser_store_repositories(c, sessions)

    return SkillService(ctx, scope, router)


# ---------------------------------------------------------------- document drafting, follow-ups


def get_pdf() -> PdfRenderer:
    """Overridden in tests (HTML-only renderer)."""
    return get_pdf_renderer()


def get_compose_repositories(db: AsyncSession = DB) -> ComposeRepositories:
    return ComposeRepositories.on(db)


async def get_compose_assist(
    sessions: SessionMaker = Depends(get_session_factory),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> ComposeAssistReader | None:
    """The optional AI assist; None while Document drafting's AI is off for the deployment
    (AI_DOCUMENT_DRAFTING_ENABLED, off by default) or the workspace (ADR 0053, 0080)."""
    if not await features.enabled(AIFeature.DOCUMENT_DRAFTING):
        return None

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    return ComposeAssistReader(build_model_router(AIRunService(scope)))


async def get_compose_service(
    repos: ComposeRepositories = Depends(get_compose_repositories),
    ctx: TenantContext = Depends(get_tenant_context),
    documents: DocumentService = Depends(get_document_service),
    checks: CheckService = Depends(get_check_service),
    approvals: ApprovalService = Depends(get_approval_service),
    numbering: NumberingService = Depends(get_numbering_service),
    pdf: PdfRenderer = Depends(get_pdf),
    storage: ObjectStorage = Depends(get_object_storage),
    assist: ComposeAssistReader | None = Depends(get_compose_assist),
    current: CurrentUser = Depends(get_current_user),
) -> ComposeService:
    settings = get_settings()
    return ComposeService(
        ctx,
        repos,
        documents=documents,
        checks=checks,
        approvals=approvals,
        numbering=numbering,
        pdf=pdf,
        storage=storage,
        assist=assist,
        settings=ComposeSettings(
            ai_assist_enabled=assist is not None,
            logo_max_bytes=settings.compose_logo_max_bytes,
            costs_visible=cost_documents_visible(current.policy),
        ),
    )


def get_consistency_service(
    db: AsyncSession = DB,
    repos: ComposeRepositories = Depends(get_compose_repositories),
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ConsistencyService:
    return ConsistencyService(
        ctx,
        repos,
        CustomsDeclarationRepository(db),
        CustomsDeclarationLineRepository(db),
        CostDocumentRepository(db),
        costs_visible=cost_documents_visible(current.policy),
    )


def get_packing_list_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    compose: ComposeService = Depends(get_compose_service),
    catalog: ProductCatalogService = Depends(get_product_catalog_service),
) -> PackingListService:
    repos = ShipmentRepositories.from_session(db)
    return PackingListService(repos, ShipmentCoordinator(ctx, repos), compose, catalog)


def get_packing_list_reader(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    catalog: ProductCatalogService = Depends(get_product_catalog_service),
) -> PackingListService:
    """Reads and saves of the packing list don't need the document engine."""
    repos = ShipmentRepositories.from_session(db)
    return PackingListService(repos, ShipmentCoordinator(ctx, repos), catalog=catalog)


def get_vgm_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    compose: ComposeService = Depends(get_compose_service),
) -> VgmService:
    repos = ShipmentRepositories.from_session(db)
    return VgmService(repos, ShipmentCoordinator(ctx, repos), compose)


async def get_quotation_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    compose: ComposeService = Depends(get_compose_service),
) -> QuotationService:
    """Accepting with `issue_pi` drafts the PI document like issue-proforma (ADR 0089)."""
    return QuotationService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.QUOTATION),
        actor=_actor(current),
        drafter=compose,
        policy=current.policy,
    )


async def get_sales_order_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    compose: ComposeService = Depends(get_compose_service),
    rule_packs: RulePackService = Depends(get_rule_pack_service),
    screening: PartyScreeningService = Depends(get_party_screening_service),
) -> SalesOrderService:
    """Issuing a PI drafts its document through compose, in the same transaction (ADR 0089);
    confirming runs the hard checks (buyer PO differences, ADR 0136; sanctions, ADR 0235), then
    the customer's credit (ADR 0132)."""
    return SalesOrderService(
        ctx,
        _order_repositories(db),
        await get_numbering_service(db, ctx),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.SALES_ORDER),
        drafter=compose,
        rule_packs=rule_packs,
        # Hard checks before confirming, in order: the buyer PO's differences are decided
        # (ADR 0136), no party has an unresolved sanctions match (ADR 0235). The credit check
        # (ADR 0132) runs after them.
        confirm_guards=(
            BuyerPoGate(BuyerPoRepository(db), BuyerPoDifferenceRepository(db)),
            SanctionsConfirmGuard(screening),
            # --- #116 every line's export controls are settled (ADR 0284)
            _export_control_confirm_guard(db, ctx),
        ),
        credit=credit_service(db, ctx, current),
        policy=current.policy,
    )


def credit_service(db: AsyncSession, ctx: TenantContext, current: CurrentUser) -> CreditService:
    return CreditService(
        ctx,
        limits=PartyCreditLimitRepository(db),
        holds=CreditHoldRepository(db),
        exposure=ExposureRepository(db),
        parties=PartyRepository(db),
        entities=LegalEntityRepository(db),
        tenants=TenantRepository(db),
        fx_rates=FxRateRepository(db),
        memberships=MembershipRepository(db),
        approval_limits=ApprovalLimitSettingsRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        actor=_actor(current),
    )


def get_party_kyc_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PartyKycService:
    return PartyKycService(
        ctx,
        documents=PartyKycRepository(db),
        parties=PartyRepository(db),
        tenants=TenantRepository(db),
        timers=TimerRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        permissions=current.permissions,
    )


def get_party_merge_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PartyMergeService:
    return PartyMergeService(
        ctx,
        merges=PartyMergeRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        permissions=current.permissions,
    )


def get_credit_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CreditService:
    return credit_service(db, ctx, current)


def get_document_template_service(
    repos: ComposeRepositories = Depends(get_compose_repositories),
    ctx: TenantContext = Depends(get_tenant_context),
) -> DocumentTemplateService:
    return DocumentTemplateService(ctx, repos, logo_max_bytes=get_settings().compose_logo_max_bytes)


def get_memory_facts(db: AsyncSession = DB) -> MemoryFactsSource:
    """Confirmed party memory (ADR 0060, 0063): proposed items never reach a follow-up."""
    return ConfirmedMemoryFacts(MemoryItemRepository(db))


def get_follow_up_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
    memory: MemoryFactsSource = Depends(get_memory_facts),
) -> FollowUpService:
    return FollowUpService(
        ctx,
        FollowUpRepositories.on(db),
        approvals,
        memory=memory,
        settings=FollowUpServiceSettings.from_config(),
    )


def get_automation_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AutomationService:
    return AutomationService(
        ctx, ApprovalRepositories.on(db), raise_after=get_settings().approvals_raise_after
    )


def get_stream_service(sessions: SessionMaker = Depends(get_session_factory)) -> StreamService:
    """No request transaction: the stream opens its own short one to replay, then holds none."""
    settings = get_settings()
    return StreamService(
        sessions,
        get_stream_bus(),
        settings=StreamSettings(
            heartbeat_s=settings.sse_heartbeat_s,
            max_connection_s=settings.sse_max_connection_s,
            replay_limit=settings.sse_replay_limit,
            replay_skew_s=settings.sse_replay_skew_s,
        ),
    )


# ---------------------------------------------------------------- live tracking, freight, exceptions


def get_tracking_unit(db: AsyncSession = DB) -> TrackingUnit:
    return TrackingUnit.on(db)


def get_tracking_service(
    unit: TrackingUnit = Depends(get_tracking_unit),
    ctx: TenantContext = Depends(get_tenant_context),
    providers: TrackingProviders = Depends(get_tracking_provider_registry),
) -> TrackingService:
    return build_tracking_service(ctx, unit, providers=providers, settings=get_settings())


def get_tracking_sync_service(
    sessions: SessionMaker = Depends(get_session_factory),
    providers: TrackingProviders = Depends(get_tracking_provider_registry),
) -> TrackingSyncService:
    """Webhooks have no bearer token: the service opens tenant transactions per subscription."""
    settings = get_settings()
    return TrackingSyncService(
        sessions,
        providers,
        settings=tracking_settings(settings),
        build=lambda ctx, unit: build_tracking_service(
            ctx, unit, providers=providers, settings=settings
        ),
    )


def get_model_router(sessions: SessionMaker = Depends(get_session_factory)) -> ModelRouter:
    """The model router, recording `ai_runs` in their own transactions."""

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    return build_model_router(AIRunService(scope))


async def get_recovery_writer(
    router: ModelRouter = Depends(get_model_router),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> RecoveryWriter:
    """AI wording for recovery plans; the fixed template wording while Live tracking's AI is off."""
    if not await features.enabled(AIFeature.LIVE_TRACKING):
        return TemplateRecoveryWriter()
    return ReaderRecoveryWriter(RecoveryWordingReader(router))


def get_freight_quote_reader(router: ModelRouter = Depends(get_model_router)) -> FreightQuoteReader:
    return FreightQuoteReader(router)


def get_exception_planner_service(
    unit: TrackingUnit = Depends(get_tracking_unit),
    ctx: TenantContext = Depends(get_tenant_context),
    writer: RecoveryWriter = Depends(get_recovery_writer),
) -> ExceptionPlannerService:
    return ExceptionPlannerService(
        ctx,
        unit,
        approvals=ApprovalService(ctx, unit.approvals, settings=approval_settings()),
        writer=writer,
    )


def require_field(
    field_class: FieldClass, resource: SensitiveResource
) -> Callable[..., Awaitable[CurrentUser]]:
    """Endpoint dependency: the caller's field policy must show `field_class` on `resource`
    (ADR 0145); 403 `costs_hidden` otherwise."""

    async def _check(current: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not field_visible(current.policy, field_class, resource):
            raise PermissionDeniedError(
                copy.COMPOSE["costs_hidden"],
                details={"code": "costs_hidden"},
                context={"field_class": field_class.value, "resource": resource.value},
            )
        return current

    return _check


async def require_cost_access(current: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Freight quotes, landed cost and exception plans are what we pay: visible to people who
    may see costs on freight (ADR 0025, 0145)."""
    if not field_visible(current.policy, FieldClass.COST, SensitiveResource.FREIGHT):
        raise PermissionDeniedError(
            "You don't have permission to do that.",
            context={"permission": "costs", "role": current.role.value},
        )
    return current


class _InboxText:
    def __init__(self, inbox: InboxService) -> None:
        self._inbox = inbox

    async def message_text(self, message_id: uuid.UUID) -> str:
        return (await self._inbox.message_body(message_id)).text


def get_payment_advice_reader(
    router: ModelRouter = Depends(get_model_router),
) -> PaymentAdviceReader:
    return PaymentAdviceReader(router)


def get_payment_advice_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    reader: PaymentAdviceReader = Depends(get_payment_advice_reader),
    storage: ObjectStorage = Depends(get_object_storage),
) -> PaymentAdviceService:
    """Bank advice emails -> a suggested payment, never applied (ADR 0063)."""
    inbox = InboxService(
        ctx,
        MessageThreadRepository(db),
        MessageRepository(db),
        MessageAttachmentRepository(db),
        AuditRepository(db),
        EventRepository(db),
        storage,
    )
    return PaymentAdviceService(
        ctx,
        inbox,
        MessageThreadRepository(db),
        MessageRepository(db),
        PartyRepository(db),
        InvoiceRepository(db),
        reader,
    )


def get_freight_quote_service(
    db: AsyncSession = DB,
    unit: TrackingUnit = Depends(get_tracking_unit),
    ctx: TenantContext = Depends(get_tenant_context),
    reader: FreightQuoteReader = Depends(get_freight_quote_reader),
    storage: ObjectStorage = Depends(get_object_storage),
) -> FreightQuoteService:
    inbox = InboxService(
        ctx,
        MessageThreadRepository(db),
        MessageRepository(db),
        MessageAttachmentRepository(db),
        AuditRepository(db),
        EventRepository(db),
        storage,
    )
    messages: MessageTextSource = _InboxText(inbox)
    return FreightQuoteService(
        ctx,
        unit,
        approvals=ApprovalService(ctx, unit.approvals, settings=approval_settings()),
        reader=reader,
        messages=messages,
    )


# ---------------------------------------------------------------- integrations, inbox, imports


def get_webhook_service(
    sessions: SessionMaker = Depends(get_session_factory),
    storage: ObjectStorage = Depends(get_object_storage),
    queue: TaskQueue = Depends(get_queue),
) -> WebhookService:
    return WebhookService(sessions, settings=get_settings(), storage=storage, queue=queue)


def get_inbox_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    storage: ObjectStorage = Depends(get_object_storage),
    current: CurrentUser = Depends(get_current_user),
) -> InboxService:
    return InboxService(
        ctx,
        MessageThreadRepository(db),
        MessageRepository(db),
        MessageAttachmentRepository(db),
        AuditRepository(db),
        EventRepository(db),
        storage,
        cost_documents=(
            None if cost_documents_visible(current.policy) else CostDocumentRepository(db)
        ),
    )


def get_integration_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    composio: ComposioClient = Depends(get_composio_client),
) -> IntegrationService:
    return IntegrationService(
        ctx,
        IntegrationConnectionRepository(db),
        OutboxRepository(db),
        AuditRepository(db),
        EventRepository(db),
        composio=composio,
        settings=get_settings(),
    )


# ---------------------------------------------------------------- Tally sync (ADR 0115-0118)


def get_tally_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> TallyService:
    return TallyService(
        ctx,
        TallyRepositories.on(db),
        AuditRepository(db),
        EventRepository(db),
        offline_after_s=get_settings().tally_offline_after_s,
    )


async def get_bridge_identity(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bridge_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
) -> BridgeIdentity:
    """The bridge key on `/bridge/tally/*` (never a user's token). A refused key counts towards
    the per-IP sign-in failure limit; a good one is limited per key (ADR 0066)."""
    if credentials is None:
        await record_auth_failure(request, limiter)
        raise UnauthorizedError(copy.TALLY["key_unauthorized"])
    try:
        identity = await BridgeAuthenticator(sessions).authenticate(
            credentials.credentials, ip=client_ip(request)
        )
    except UnauthorizedError:
        await record_auth_failure(request, limiter)
        raise
    await enforce(
        limiter,
        f"tally-bridge:{identity.key_id}",
        limit=get_settings().tally_bridge_requests_per_minute,
        window_s=60,
        fail_open=True,
    )
    return identity


def get_bridge_context(
    request: Request, identity: BridgeIdentity = Depends(get_bridge_identity)
) -> TenantContext:
    rid = getattr(request.state, "request_id", None)
    return identity.context(rid if isinstance(rid, str) else None)


async def get_bridge_db(
    ctx: TenantContext = Depends(get_bridge_context),
    sessions: SessionMaker = Depends(get_session_factory),
) -> AsyncIterator[AsyncSession]:
    """The bridge request's tenant transaction (RLS-scoped to the key's workspace)."""
    with tenancy.use(ctx):
        async with tenant_session(ctx, sessions) as session:
            yield session


BRIDGE_DB = Depends(get_bridge_db, scope="function")


def get_tally_bridge_service(
    request: Request,
    db: AsyncSession = BRIDGE_DB,
    ctx: TenantContext = Depends(get_bridge_context),
    identity: BridgeIdentity = Depends(get_bridge_identity),
) -> TallyBridgeService:
    settings = get_settings()
    return TallyBridgeService(
        ctx,
        identity,
        TallyRepositories.on(db),
        AuditRepository(db),
        EventRepository(db),
        settings=BridgeSettings(
            lease_s=settings.tally_lease_s,
            max_items=settings.tally_lease_max_items,
            poll_s=settings.tally_poll_s,
        ),
        ip=client_ip(request),
    )


async def get_column_mapper(
    sessions: SessionMaker = Depends(get_session_factory),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> ColumnMapper:
    """The AI column mapper: a quarantined reader on the model router, recording `ai_runs`.
    While Import column mapping is off, no suggestions: a person maps every column."""
    if not await features.enabled(AIFeature.IMPORT_MAPPING):
        return NoColumnMapper()

    def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIRunRepositories]:
        return ai_run_repositories(ctx, sessions)

    router = build_model_router(AIRunService(scope))
    return ReaderColumnMapper(ImportColumnMappingReader(router))


def _opening_kit(
    db: AsyncSession, ctx: TenantContext, current: CurrentUser, numbering: NumberingService
) -> OpeningKit:
    """The modules open-balance imports create records through (ADR 0112 §7), on the request's
    session: each record is created as by hand, in the import's transaction."""
    audit, events = AuditRepository(db), EventRepository(db)
    repos, lookups, signals = _payment_parts(db, ctx)
    shipping_bills = get_shipping_bills(db, ctx)
    realisation = RealisationService(
        ctx, repos, lookups, amounts_visible=True, signals=signals, shipping_bills=shipping_bills
    )
    tenants = TenantRepository(db)

    async def workspace() -> WorkspaceFacts:
        return workspace_facts(await tenants.get(ctx.tenant_id))

    return OpeningKit(
        lookup=OpeningLookupRepository(db),
        parties=MasterDataLookupRepository(db),
        records=ImportedRecordRepository(db),
        audit=audit,
        workspace=workspace,
        price_lists=PriceListService(
            ctx,
            PriceListRepository(db),
            ProductUnitRepository(db),
            CatalogReferenceRepository(db),
            audit,
            events,
            numbering,
            permissions=current.permissions,
        ),
        sales_orders=SalesOrderService(
            ctx,
            _order_repositories(db),
            numbering,
            costs_visible=field_visible(
                current.policy, FieldClass.COST, SensitiveResource.SALES_ORDER
            ),
            policy=current.policy,
        ),
        shipments=ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db), numbering),
        invoices=ReceivablesService(
            ctx, repos, lookups, numbering, amounts_visible=True, signals=signals
        ),
        fx_rates=PaymentService(ctx, repos, lookups, realisation, signals),
        realisations=realisation,
        lcs=get_letter_of_credit_service(db, ctx),
        leads=lambda: lead_enquiries(db, ctx),  # --- #316 leads
    )


async def get_import_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    storage: ObjectStorage = Depends(get_object_storage),
    mapper: ColumnMapper = Depends(get_column_mapper),
) -> ImportService:
    settings = get_settings()
    audit, events = AuditRepository(db), EventRepository(db)
    numbering = await get_numbering_service(db, ctx)
    return ImportService(
        ctx,
        ImportRepository(db),
        ImportRowRepository(db),
        MasterDataLookupRepository(db),
        PartyService(
            ctx,
            PartyRepository(db),
            PartyAddressRepository(db),
            ContactRepository(db),
            audit,
            events,
        ),
        ProductService(
            ctx,
            ProductRepository(db),
            ProductDGRepository(db),
            audit,
            events,
            TimerRepository(db),
        ),
        audit,
        events,
        storage=storage,
        mapper=mapper,
        max_bytes=settings.import_max_bytes,
        max_rows=settings.import_max_rows,
        max_columns=settings.import_max_columns,
        permissions=current.permissions,
        opening=_opening_kit(db, ctx, current, numbering),
    )


# ---------------------------------------------------------------- payments (ADR 0043-0045)


def _amounts_visible(current: CurrentUser) -> bool:
    """Receivable amounts need finance access; others see statuses and ageing (ADR 0044)."""
    return Permission.FINANCE_READ in current.permissions


def _payment_parts(
    db: AsyncSession, ctx: TenantContext
) -> tuple[PaymentRepositories, PaymentLookups, ShipmentSignals]:
    repos = PaymentRepositories.on(db)
    coordinator = ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
    return repos, PaymentLookups.on(db), ShipmentSignals(coordinator, repos.invoices)


async def get_receivables_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ReceivablesService:
    repos, lookups, signals = _payment_parts(db, ctx)
    return ReceivablesService(
        ctx,
        repos,
        lookups,
        await get_numbering_service(db, ctx),
        amounts_visible=_amounts_visible(current),
        signals=signals,
    )


def get_realisation_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> RealisationService:
    repos, lookups, signals = _payment_parts(db, ctx)
    return RealisationService(
        ctx,
        repos,
        lookups,
        amounts_visible=_amounts_visible(current),
        signals=signals,
        shipping_bills=get_shipping_bills(db, ctx),
    )


def get_payment_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> PaymentService:
    repos, lookups, signals = _payment_parts(db, ctx)
    # Only finance users reach payment endpoints, so realisation amounts are visible here.
    realisation = RealisationService(
        ctx,
        repos,
        lookups,
        amounts_visible=True,
        signals=signals,
        shipping_bills=get_shipping_bills(db, ctx),
    )
    return PaymentService(ctx, repos, lookups, realisation, signals)


def get_collections_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
    current: CurrentUser = Depends(get_current_user),
) -> CollectionsService:
    repos, lookups, signals = _payment_parts(db, ctx)
    return CollectionsService(
        ctx, repos, lookups, approvals, signals, amounts_visible=_amounts_visible(current)
    )


async def get_invoice_lifecycle_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> InvoiceLifecycleService:
    """Drafts, finalising, cancelling, credit and debit notes (ADR 0102)."""
    repos, lookups, signals = _payment_parts(db, ctx)
    numbering = await get_numbering_service(db, ctx)
    receivables = ReceivablesService(
        ctx,
        repos,
        lookups,
        numbering,
        amounts_visible=_amounts_visible(current),
        signals=signals,
    )
    return InvoiceLifecycleService(ctx, repos, lookups, numbering, receivables, signals)


def get_ageing_report_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> AgeingReportService:
    repos, lookups, _ = _payment_parts(db, ctx)
    return AgeingReportService(ctx, repos, lookups, amounts_visible=_amounts_visible(current))


def get_shipping_bills(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> ShippingBillDirectory:
    """Customs declarations as the money module reads them (ADR 0104 §3): read-only, so the
    declarations service gets no track hook."""
    declarations = CustomsDeclarationService(
        ctx,
        CustomsDeclarationRepository(db),
        CustomsDeclarationLineRepository(db),
        CustomsDeclarationEventRepository(db),
        CustomsLookupRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )
    return CustomsShippingBills(declarations, ShippingBillLookupRepository(db))


def get_remittance_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    shipping_bills: ShippingBillDirectory = Depends(get_shipping_bills),
) -> RemittanceService:
    repos, lookups, signals = _payment_parts(db, ctx)
    realisation = RealisationService(
        ctx, repos, lookups, amounts_visible=True, signals=signals, shipping_bills=shipping_bills
    )
    return RemittanceService(ctx, repos, lookups, realisation, shipping_bills)


def get_certificate_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CertificateService:
    repos, lookups, signals = _payment_parts(db, ctx)
    realisation = RealisationService(
        ctx,
        repos,
        lookups,
        amounts_visible=True,
        signals=signals,
        shipping_bills=get_shipping_bills(db, ctx),
    )
    return CertificateService(ctx, repos, lookups, realisation)


def get_country_pack_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CountryPackService:
    return CountryPackService(
        ctx,
        WorkspaceCountryPackRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )


async def get_incentive_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    approvals: ApprovalService = Depends(get_approval_service),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> IncentiveService:
    repos, lookups, signals = _payment_parts(db, ctx)
    return IncentiveService(
        ctx,
        repos,
        lookups,
        approvals,
        amounts_visible=_amounts_visible(current),
        signals=signals,
        draft_amendments=await features.enabled(AIFeature.COLLECTIONS),
        shipping_bills=get_shipping_bills(db, ctx),
        relief_ledger=get_relief_ledger(db, ctx),  # #297 relief ledgers (ADR 0376)
    )


# ---------------------------------------------------------------- Smart inbox + Orders AI analysis


def get_product_index() -> ProductIndexService:
    return ProductIndexService(VectorRepository(get_vector_store()), get_embeddings())


def get_inbox_ai_service(
    ctx: TenantContext = Depends(get_tenant_context),
    sessions: SessionMaker = Depends(get_session_factory),
    storage: ObjectStorage = Depends(get_object_storage),
    router: ModelRouter = Depends(get_ai_router),
) -> InboxAIService:
    """Opens its own short transactions: no request transaction is held across a model call."""
    return InboxAIService(
        ctx,
        sessions,
        storage=storage,
        reader=ReplyDraftReader(router),
        approvals=approval_settings(),
    )


def get_requirement_analysis_service(
    sessions: SessionMaker = Depends(get_session_factory),
    storage: ObjectStorage = Depends(get_object_storage),
    router: ModelRouter = Depends(get_ai_router),
    products: ProductIndexService = Depends(get_product_index),
) -> RequirementAnalysisService:
    return RequirementAnalysisService(
        sessions,
        storage=storage,
        reader=RequirementExtractReader(router),
        products=products,
        approvals=approval_settings(),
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
            tariff=TariffRepository(db),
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
            # --- #89 ClamAV scanner (ADR 0431): clamd answers PING when VIRUS_SCANNER=clamav
            **virus_scanner_checks(),
        },
        cell_id=settings.cell_id,
        timeout_s=settings.readiness_timeout_s,
    )


# ---------------------------------------------------------------- glue between modules (ADR 0040-0042)


def get_shipment_from_order_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> ShipmentFromOrderService:
    repos = ShipmentRepositories.from_session(db)
    return ShipmentFromOrderService(
        ctx, _order_repositories(db), repos, ShipmentCoordinator(ctx, repos, numbering)
    )


async def get_operations_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    receivables: ReceivablesService = Depends(get_receivables_service),
) -> OperationsService:
    return OperationsService(
        ctx, OperationsRepository(db), TenantRepository(db), receivables=receivables
    )


def get_shipment_check_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    checks: CheckService = Depends(get_check_service),
    consistency: ConsistencyService = Depends(get_consistency_service),
) -> ShipmentCheckService:
    repos = ShipmentRepositories.from_session(db)
    return ShipmentCheckService(
        ctx,
        repos,
        ShipmentCoordinator(ctx, repos),
        DocumentRepositories.for_session(db),
        DiscrepancyRepository(db),
        checks,
        ApprovalService(ctx, ApprovalRepositories.on(db), settings=approval_settings()),
        consistency,
    )


# ---------------------------------------------------------------- customs (C4, ADR 0098)


def get_customs_job_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    documents: DocumentService = Depends(get_document_service),
    current: CurrentUser = Depends(get_current_user),
) -> CustomsJobService:
    return CustomsJobService(
        ctx,
        CustomsJobRepository(db),
        CustomsJobChargeRepository(db),
        CustomsChecklistRepository(db),
        CustomsDeclarationRepository(db),
        CustomsLookupRepository(db),
        documents,
        AuditRepository(db),
        EventRepository(db),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.CUSTOMS_JOB),
    )


def get_customs_declaration_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CustomsDeclarationService:
    return CustomsDeclarationService(
        ctx,
        CustomsDeclarationRepository(db),
        CustomsDeclarationLineRepository(db),
        CustomsDeclarationEventRepository(db),
        CustomsLookupRepository(db),
        AuditRepository(db),
        EventRepository(db),
        shipment_facts=TrackSignals(
            ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
        ),
        export_control=_export_control_checks(db, ctx),  # --- #116 checks at filing
    )


# ---------------------------------------------------------------- bank submissions (C4, ADR 0100)


def get_bank_submission_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> BankSubmissionService:
    return BankSubmissionService(
        ctx,
        BankSubmissionRepository(db),
        BankSubmissionShipmentRepository(db),
        BankSubmissionDocumentRepository(db),
        BankDiscrepancyRepository(db),
        BankLookupRepository(db),
        LetterOfCreditRepository(db),
        LCTradeRepository(db),
        TimerRepository(db),
        AuditRepository(db),
        EventRepository(db),
        numbering=numbering,
        shipment_facts=TrackSignals(
            ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
        ),
    )


# ---------------------------------------------------------------- documents and messages (C3)


def get_document_record_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    documents: DocumentService = Depends(get_document_service),
    files: FileService = Depends(get_file_service),
) -> DocumentRecordService:
    """Documents as records: attach to any subject, edit metadata, archive (ADR 0094)."""
    return DocumentRecordService(
        ctx,
        access,
        documents,
        files,
        DocumentRepositories.for_session(db),
        DocumentRecordRepository(db),
        ApprovalService(ctx, ApprovalRepositories.on(db), settings=approval_settings()),
        AuditRepository(db),
        EventRepository(db),
        shipment_facts=TrackSignals(
            ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
        ),
    )


async def get_document_editor_service(
    db: AsyncSession = DB,
    repos: ComposeRepositories = Depends(get_compose_repositories),
    ctx: TenantContext = Depends(get_tenant_context),
    documents: DocumentService = Depends(get_document_service),
    checks: CheckService = Depends(get_check_service),
    approvals: ApprovalService = Depends(get_approval_service),
    numbering: NumberingService = Depends(get_numbering_service),
    pdf: PdfRenderer = Depends(get_pdf),
    storage: ObjectStorage = Depends(get_object_storage),
    current: CurrentUser = Depends(get_current_user),
) -> DocumentEditorService:
    """The document editor, finalise, revise, versions and diffs (ADR 0095); no AI assist."""
    settings = get_settings()
    return DocumentEditorService(
        ctx,
        repos,
        documents=documents,
        checks=checks,
        approvals=approvals,
        numbering=numbering,
        pdf=pdf,
        storage=storage,
        assist=None,
        settings=ComposeSettings(
            ai_assist_enabled=False,
            logo_max_bytes=settings.compose_logo_max_bytes,
            costs_visible=cost_documents_visible(current.policy),
        ),
    ).with_records(DocumentRecordRepository(db), DocumentDataOverrideRepository(db))


def get_message_template_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
) -> MessageTemplateService:
    return MessageTemplateService(
        ctx,
        access,
        MessageTemplateRepository(db),
        MergeRepository(db),
        TenantRepository(db),
        MemberDirectory(db),
        AuditRepository(db),
        EventRepository(db),
    )


def get_message_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    access: SubjectAccess = Depends(get_subject_access),
    templates: MessageTemplateService = Depends(get_message_template_service),
) -> MessageService:
    """Messages from any record and the communication log (ADR 0096)."""
    return MessageService(
        ctx,
        current,
        access,
        ApprovalService(ctx, ApprovalRepositories.on(db), settings=approval_settings()),
        templates,
        OutboundMessageRepository(db),
        PartyRepository(db),
        ContactRepository(db),
        DocumentRepositories.for_session(db).documents,
        AuditRepository(db),
        EventRepository(db),
    )


def get_shipping_instructions_service(
    db: AsyncSession = DB,
    messages: MessageService = Depends(get_message_service),
) -> ShippingInstructionsService:
    return ShippingInstructionsService(
        ShipmentRepositories.from_session(db),
        DocumentRepositories.for_session(db).documents,
        ContactRepository(db),
        messages,
    )


def get_inbox_actions_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    storage: ObjectStorage = Depends(get_object_storage),
    sender: MessageService = Depends(get_message_service),
    documents: DocumentRecordService = Depends(get_document_record_service),
) -> InboxActionsService:
    """The inbox by hand: assign/archive/read, replies, saving attachments (ADR 0097)."""
    return InboxActionsService(
        ctx,
        access,
        MessageThreadRepository(db),
        MessageRepository(db),
        MessageAttachmentRepository(db),
        OutboundMessageRepository(db),
        IntakeLookupRepository(db),
        MemberDirectory(db),
        storage,
        AuditRepository(db),
        EventRepository(db),
        sender=sender,
        documents=documents,
    )


# ---------------------------------------------------------------- money gaps (ADR 0121-0123)


def get_advance_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    payments: PaymentService = Depends(get_payment_service),
) -> AdvanceService:
    """Advances against orders (ADR 0121): writes need finance, reads hide amounts otherwise."""
    repos, lookups, _ = _payment_parts(db, ctx)
    return AdvanceService(ctx, repos, lookups, payments, amounts_visible=_amounts_visible(current))


def get_statement_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> StatementService:
    return StatementService(ctx, StatementRepository(db), PaymentLookups.on(db))


def get_realised_fx_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> RealisedFxService:
    repos, lookups, _ = _payment_parts(db, ctx)
    return RealisedFxService(ctx, repos, lookups, repos.realised_fx)


async def get_outgoing_payment_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> OutgoingPaymentService:
    """Payments out (ADR 0122): what we pay suppliers is a cost (ADR 0025)."""
    return OutgoingPaymentService(
        ctx,
        OutgoingPaymentRepository(db),
        PurchaseOrderRepository(db),
        PaymentLookups.on(db),
        await get_numbering_service(db, ctx),
        costs_visible=payables_visible(current.policy, SensitiveResource.OUTGOING_PAYMENT),
    )


def get_owner_dashboard_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> OwnerDashboardService:
    repos, lookups, _ = _payment_parts(db, ctx)
    return OwnerDashboardService(
        ctx,
        DashboardRepository(db),
        repos,
        lookups,
        amounts_visible=_amounts_visible(current),
        alerts=AlertFeedService(ctx, db, current),
    )


# ---------------------------------------------------------------- sell extras (ADRs 0136-0138)


async def get_sample_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    quotations: QuotationService = Depends(get_quotation_service),
) -> SampleService:
    """Converting an approved sample drafts a quotation through the quotation service."""
    return SampleService(
        ctx,
        SampleRepositories(
            samples=SampleRepository(db),
            lines=SampleLineRepository(db),
            lookups=SampleLookupRepository(db),
            orders=OrderLookupRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.SAMPLE),
        permissions=current.permissions,
        quotations=quotations,
    )


def get_buyer_po_reader(router: ModelRouter = Depends(get_model_router)) -> BuyerPoReader:
    return BuyerPoReader(router)


async def get_buyer_po_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    orders: SalesOrderService = Depends(get_sales_order_service),
    reader: BuyerPoReader = Depends(get_buyer_po_reader),
) -> BuyerPoService:
    """Planned documents come from the rule-pack engine through the sales-order service."""
    return BuyerPoService(
        ctx,
        BuyerPoRepositories(
            pos=BuyerPoRepository(db),
            lines=BuyerPoLineRepository(db),
            differences=BuyerPoDifferenceRepository(db),
            lookups=BuyerPoLookupRepository(db),
            sales_orders=SalesOrderRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        planned=RulePackDocuments(orders),
        reader=reader,
    )


async def get_lc_terms_sheet_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    compose: ComposeService = Depends(get_compose_service),
    orders: SalesOrderService = Depends(get_sales_order_service),
) -> LcTermsSheetService:
    """The terms sheet is generated through compose; its documents come from the rule packs."""
    return LcTermsSheetService(
        ctx,
        LcTermsRepositories(
            sheets=LcTermsSheetRepository(db),
            lookups=LcTermsLookupRepository(db),
            sales_orders=SalesOrderRepository(db),
            sales_order_lines=SalesOrderLineRepository(db),
            queries=SalesQueryRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        drafter=compose,
        planned=RulePackDocuments(orders),
    )


# ---------------------------------------------------------------- product quality (ADRs 0133-0135)


def _product_records(db: AsyncSession, ctx: TenantContext) -> ProductRecords:
    return ProductRecords(ctx, ProductRepository(db), AuditRepository(db), EventRepository(db))


def get_product_spec_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ProductSpecService:
    return ProductSpecService(
        _product_records(db, ctx), QualityRepositories.on(db), permissions=current.permissions
    )


def get_product_certificate_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ProductCertificateService:
    return ProductCertificateService(
        _product_records(db, ctx),
        QualityRepositories.on(db),
        TimerRepository(db),
        TenantRepository(db),
        permissions=current.permissions,
    )


def get_product_supplier_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ProductSupplierService:
    return ProductSupplierService(
        _product_records(db, ctx),
        QualityRepositories.on(db),
        ProductUnitRepository(db),
        CatalogReferenceRepository(db),
        costs_visible=field_visible(
            current.policy, FieldClass.COST, SensitiveResource.PRODUCT_SUPPLIER
        ),
        permissions=current.permissions,
        suppliers_visible=field_visible(
            current.policy, FieldClass.SUPPLIER, SensitiveResource.PRODUCT_SUPPLIER
        ),
    )


async def get_inspection_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> InspectionService:
    return InspectionService(
        ctx,
        QualityRepositories.on(db),
        await get_numbering_service(db, ctx),
        AuditRepository(db),
        EventRepository(db),
    )


def get_coa_reader(router: ModelRouter = Depends(get_model_router)) -> CoaReader:
    return CoaReader(router)


def get_supplier_coa_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    inspections: InspectionService = Depends(get_inspection_service),
    reader: CoaReader = Depends(get_coa_reader),
) -> SupplierCoaService:
    return SupplierCoaService(
        ctx,
        inspections,
        QualityRepositories.on(db),
        DocumentRepositories.for_session(db),
        reader,
    )


# --- #236 fx contracts (ADR 0373)
from app.repositories.fx_contract import FxContractRepository  # noqa: E402
from app.services.fx_contract_service import (  # noqa: E402
    FxContractRepositories,
    FxContractService,
)


async def get_fx_contract_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> FxContractService:
    """Forward contracts (ADR 0373): finance data, recorded only."""
    return FxContractService(
        ctx,
        FxContractRepositories(
            contracts=FxContractRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        permissions=current.permissions,
    )


# --- #17 nav counts
from app.repositories.approval import ApprovalRepository  # noqa: E402
from app.services.nav_count_service import NavCountService  # noqa: E402


def get_nav_count_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
) -> NavCountService:
    return NavCountService(
        ctx,
        ApprovalRepository(db),
        MessageThreadRepository(db),
        TaskRecordRepository(db),
        access,
    )


# --- #23 autonomy gates (ADR 0213)
from app.services.automation_readiness_service import (  # noqa: E402
    AutomationReadinessService,
)


def get_automation_readiness_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AutomationReadinessService:
    """Readiness of each automation's actions to run on their own (ADR 0210 §5.4). Reads only."""
    return AutomationReadinessService(ctx, ApprovalRepositories.on(db))


# --- #53 invoice tax treatment and e-invoice reference (ADR 0281)
from app.services.invoice_tax.service import InvoiceTaxService  # noqa: E402


async def get_invoice_tax_service(
    db: AsyncSession = DB,
    receivables: ReceivablesService = Depends(get_receivables_service),
    ctx: TenantContext = Depends(get_tenant_context),
) -> InvoiceTaxService:
    return InvoiceTaxService.on(ctx, db, receivables)


# --- #57 e-invoicing scopes
from app.repositories.e_invoicing import EntityEInvoiceScopeRepository  # noqa: E402
from app.services.e_invoicing_service import EInvoicingService  # noqa: E402


def get_e_invoicing_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> EInvoicingService:
    return EInvoicingService(
        ctx,
        entities=LegalEntityRepository(db),
        scopes=EntityEInvoiceScopeRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
    )


# --- #42 master lists (ADR 0255)
from app.repositories.master_list import (  # noqa: E402
    MasterListRepository,
    StandardCodeRepository,
)
from app.services.master_list_service import MasterListService  # noqa: E402


def get_master_list_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> MasterListService:
    return MasterListService(
        ctx,
        entries=MasterListRepository(db),
        standards=StandardCodeRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        permissions=current.permissions,
    )


# --- #239 insurance policies (ADR 0354)
from app.repositories.insurance import InsurancePolicyRepository  # noqa: E402
from app.services.insurance_policy_service import (  # noqa: E402
    InsurancePolicyService,
    InsuranceRepositories,
)


def get_insurance_policy_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> InsurancePolicyService:
    """Insurance policies (ADR 0354): finance data, so `finance:read` / `finance:write`."""
    return InsurancePolicyService(
        ctx,
        InsuranceRepositories(
            policies=InsurancePolicyRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )


# --- #302 buyer variants (ADR 0358)
from app.repositories.compose import DocumentTemplateRepository  # noqa: E402
from app.repositories.template_buyer_variant import (  # noqa: E402
    TemplateBuyerVariantRepository,
)
from app.services.template_buyer_variant_service import (  # noqa: E402
    TemplateBuyerVariantService,
)


def get_template_buyer_variant_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> TemplateBuyerVariantService:
    return TemplateBuyerVariantService(
        ctx,
        TemplateBuyerVariantRepository(db),
        PartyRepository(db),
        DocumentTemplateRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )


# --- #37 getting started checklist (ONB-08)
from app.repositories.onboarding import GettingStartedRepository  # noqa: E402
from app.services.onboarding_service import GettingStartedService  # noqa: E402


def get_getting_started_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> GettingStartedService:
    """Onboarding progress plus the checklist; serves every /onboarding route."""
    return GettingStartedService(
        ctx,
        GettingStartedRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )


# --- #55 support requests
from app.repositories.support_request import SupportRequestRepository  # noqa: E402
from app.services.support_request_service import SupportRequestService  # noqa: E402


def get_support_request_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> SupportRequestService:
    return SupportRequestService(
        ctx,
        SupportRequestRepository(db),
        TenantRepository(db),
        OutboxRepository(db),
        AuditRepository(db),
        EventRepository(db),
        member_email=current.email,
    )


# --- #297 relief ledgers (ADR 0376)
from app.repositories.relief import ReliefRepository  # noqa: E402
from app.services.licence_service import LicenceRepositories, LicenceService  # noqa: E402
from app.services.relief_ledger import AuthorisationLedger  # noqa: E402


def get_relief_ledger(db: AsyncSession, ctx: TenantContext) -> AuthorisationLedger:
    """The duty-relief ledger on the request's session: claim links move with their claim."""
    return AuthorisationLedger(ctx, ReliefRepository(db), AuditRepository(db), EventRepository(db))


def get_licence_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> LicenceService:
    """Duty-relief licences (ADR 0376): values need `finance:read`."""
    return LicenceService(
        ctx,
        LicenceRepositories(
            relief=ReliefRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        get_relief_ledger(db, ctx),
        amounts_visible=_amounts_visible(current),
    )


# --- #315 scrips (ADR 0377)
from app.repositories.scrip import ScripRepository  # noqa: E402
from app.services.scrip_service import ScripRepositories, ScripService  # noqa: E402


def get_scrip_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> ScripService:
    """Duty-credit scrips (ADR 0377): finance data, recorded only."""
    return ScripService(
        ctx,
        ScripRepositories(
            scrips=ScripRepository(db),
            tenants=TenantRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
    )


# --- #283 realisation requests (ADR 0375)
from app.repositories.realisation_request import RealisationRequestRepository  # noqa: E402
from app.services.realisation_request_service import (  # noqa: E402
    RealisationRequestRepositories,
    RealisationRequestService,
)


async def get_realisation_request_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    compose: ComposeService = Depends(get_compose_service),  # --- #291
    approvals: ApprovalService = Depends(get_approval_service),  # --- #291
) -> RealisationRequestService:
    """Extension, write-off and reduction requests: finance data, recorded only. An approved
    write-off or reduction books credit notes through the invoice-note service (ADR 0102); an
    approved extension moves realisation deadlines through the realisation service."""
    repos, lookups, signals = _payment_parts(db, ctx)
    numbering = await get_numbering_service(db, ctx)
    receivables = ReceivablesService(
        ctx,
        repos,
        lookups,
        numbering,
        amounts_visible=_amounts_visible(current),
        signals=signals,
    )
    return RealisationRequestService(
        ctx,
        RealisationRequestRepositories(
            requests=RealisationRequestRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
            parties=PartyRepository(db),  # --- #291
            generated=GeneratedDocumentRepository(db),  # --- #291
            approvals=ApprovalRepository(db),  # --- #291
        ),
        numbering,
        InvoiceLifecycleService(ctx, repos, lookups, numbering, receivables, signals),
        RealisationService(
            ctx,
            repos,
            lookups,
            amounts_visible=True,
            signals=signals,
            shipping_bills=get_shipping_bills(db, ctx),
        ),
        drafter=compose,  # --- #291
        proposer=approvals,  # --- #291
    )


# --- end #283


# --- #318 claims (ADR 0378)
from app.repositories.claim import ClaimRepository  # noqa: E402
from app.services.claim_service import ClaimRepositories, ClaimService  # noqa: E402


async def get_claim_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    documents: DocumentService = Depends(get_document_service),  # #322: evidence files
) -> ClaimService:
    """Claims register (ADR 0378): received-claim amounts follow the margin rule (ADR 0145)."""
    return ClaimService(
        ctx,
        ClaimRepositories(
            claims=ClaimRepository(db),
            fx_rates=FxRateRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        documents,
        costs_visible=cost_documents_visible(current.policy),
        permissions=current.permissions,
        amounts_visible=field_visible(
            current.policy, FieldClass.MARGIN, SensitiveResource.SALES_ORDER
        ),
    )


# --- #185 playbooks (TSK-03)
from app.repositories.playbook import PlaybookRepository  # noqa: E402
from app.services.playbook_service import PlaybookService  # noqa: E402


def get_playbook_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PlaybookService:
    return PlaybookService(
        ctx,
        PlaybookRepository(db),
        MemberDirectory(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )


# --- #253 dashboards (saved sets of report widgets)
from app.repositories.dashboard import DashboardDefinitionRepository  # noqa: E402
from app.services.dashboard_service import DashboardService  # noqa: E402


def get_dashboard_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> DashboardService:
    """Saved dashboards; serves every /dashboards route except the owner dashboard."""
    return DashboardService(
        ctx,
        DashboardDefinitionRepository(db),
        SavedViewRepository(db),
        TenantRepository(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
        policy=current.policy,
    )


# --- #40 AI runs API (screen AI-13)
from app.repositories.ai_run import AIRunViewRepository  # noqa: E402
from app.services.ai_run_query_service import AIRunQueryService  # noqa: E402


def get_ai_run_query_service(
    db: AsyncSession = DB, current: CurrentUser = Depends(get_current_user)
) -> AIRunQueryService:
    """AI activity (screen AI-13): runs and their calls; cost only for members who may see it."""
    return AIRunQueryService(
        AIRunViewRepository(db),
        costs_visible=field_visible(current.policy, FieldClass.COST, SensitiveResource.APPROVAL),
    )


# --- #41 deadlines calendar (CAL-01)
from app.repositories.deadline_calendar import DeadlineCalendarRepository  # noqa: E402
from app.services.deadline_calendar_service import DeadlineCalendarService  # noqa: E402


def get_deadline_calendar_service(
    db: AsyncSession = DB, access: SubjectAccess = Depends(get_subject_access)
) -> DeadlineCalendarService:
    return DeadlineCalendarService(DeadlineCalendarRepository(db), access)


# --- #46 compliance calendar (CMP-01)
from app.repositories.compliance_calendar import ComplianceCalendarRepository  # noqa: E402
from app.services.compliance_calendar_service import ComplianceCalendarService  # noqa: E402


def get_compliance_calendar_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ComplianceCalendarService:
    """Read-only aggregation; claim and proceeds deadlines need `finance:read`."""
    return ComplianceCalendarService(
        ctx,
        ComplianceCalendarRepository(db),
        TenantRepository(db),
        finance_visible=_amounts_visible(current),
    )


# --- #210 duplicate shipment
from app.services.shipment_duplicate_service import ShipmentDuplicateService  # noqa: E402


def get_shipment_duplicate_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> ShipmentDuplicateService:
    repos = ShipmentRepositories.from_session(db)
    return ShipmentDuplicateService(ctx, repos, ShipmentCoordinator(ctx, repos, numbering))


# --- #36 access requests
from app.repositories.access_request import AccessRequestRepository  # noqa: E402
from app.repositories.records import MemberDirectory as _AccessMemberDirectory  # noqa: E402
from app.services.access_request_service import AccessRequestService  # noqa: E402


def get_access_request_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> AccessRequestService:
    """Any active member may ask for access; the requester's own membership is the subject."""
    return AccessRequestService(
        ctx,
        AccessRequestRepository(db),
        EventRepository(db),
        _AccessMemberDirectory(db),
        membership_id=current.membership_id,
    )


# --- #50 Review a shadow-mode sample
def get_accuracy_review_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    features: AIFeatureService = Depends(get_ai_feature_service),
    current: CurrentUser = Depends(get_current_user),
) -> AccuracyService:
    """The accuracy service with the audit log, for the route that writes (BM-203)."""
    return AccuracyService(
        ctx,
        ShadowRepositories.for_session(db),
        features,
        cost_documents=(
            None if cost_documents_visible(current.policy) else CostDocumentRepository(db)
        ),
        audit=AuditRepository(db),
    )


# --- #186 inland trips (ADR 0350)
from app.repositories.inland_trip import InlandTripRepository  # noqa: E402
from app.services.inland_trip_service import InlandTripService  # noqa: E402


def get_inland_trip_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> InlandTripService:
    repos = ShipmentRepositories.from_session(db)
    return InlandTripService(
        repos.shipments, InlandTripRepository(db), ShipmentCoordinator(ctx, repos)
    )


# --- #255 commissions (ADR 0411)
from app.repositories.commission import CommissionAgreementRepository  # noqa: E402
from app.services.commission_agreement_service import (  # noqa: E402
    CommissionAgreementService,
    CommissionRepositories,
)


def get_commission_agreement_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CommissionAgreementService:
    """Commission agreements (ADR 0411): their terms follow the caller's field policy."""
    return CommissionAgreementService(
        ctx,
        CommissionRepositories(
            agreements=CommissionAgreementRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        policy=current.policy,
    )


# --- #349 import lc (ADR 0397)
from app.services.import_lc_service import ImportLCService, LCApplicationApplier  # noqa: E402


def _lc_application_applier(db: AsyncSession, ctx: TenantContext) -> LCApplicationApplier:
    """Applied by the approving person, in the approval's transaction."""
    return LCApplicationApplier(get_letter_of_credit_service(db, ctx))


def get_lc_member_service(
    service: LetterOfCreditService = Depends(get_letter_of_credit_service),
    current: CurrentUser = Depends(get_current_user),
) -> LetterOfCreditService:
    """The LC service checking the member's permissions per LC role (ADR 0397 §6)."""
    return service.for_member(current.permissions)


def get_import_lc_service(
    db: AsyncSession = DB,
    lcs: LetterOfCreditService = Depends(get_lc_member_service),
    approvals: ApprovalService = Depends(get_approval_service),
) -> ImportLCService:
    return ImportLCService(lcs, LCTradeRepository(db), approvals)


# --- end #349


# --- #214 share links
from app.repositories.share_link import ShareLinkRepository  # noqa: E402
from app.services.share_link_service import ShareLinkService  # noqa: E402


def get_share_link_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ShareLinkService:
    """Share links (ADR 0391): the workspace side; the public page is #222."""
    return ShareLinkService(
        ctx,
        ShareLinkRepository(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
        policy=current.policy,
        web_app_url=get_settings().web_app_url,
    )


# --- #274 container load plan
from app.services.load_plan_service import LoadPlanService  # noqa: E402


def get_load_plan_service(db: AsyncSession = DB) -> LoadPlanService:
    return LoadPlanService(
        ShipmentRepositories.from_session(db), ProductDGRepository(db), ContainerTypeRepository(db)
    )


# --- #241 bank facilities
from app.repositories.bank_facility import BankFacilityRepository  # noqa: E402
from app.services.bank_facility_service import (  # noqa: E402
    BankFacilityRepositories,
    BankFacilityService,
)


def get_bank_facility_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> BankFacilityService:
    """Trade-finance facilities and their drawdowns: finance data."""
    return BankFacilityService(
        ctx,
        BankFacilityRepositories(
            facilities=BankFacilityRepository(db),
            lookups=BankLookupRepository(db),
            submissions=BankSubmissionRepository(db),
            tenants=TenantRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )


# --- #235 supplier rfqs
from app.repositories.supplier_rfq import SupplierRfqRepository  # noqa: E402
from app.services.supplier_rfq_service import (  # noqa: E402
    SupplierRfqRepositories,
    SupplierRfqService,
)


async def get_supplier_rfq_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
    purchase_orders: PurchaseOrderService = Depends(get_purchase_order_service),
    current: CurrentUser = Depends(get_current_user),
) -> SupplierRfqService:
    """Supplier RFQs: sending proposes approvals; awarding can draft a purchase order."""
    return SupplierRfqService(
        ctx,
        SupplierRfqRepositories(
            rfqs=SupplierRfqRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        approvals,
        purchase_orders,
        costs_visible=field_visible(
            current.policy, FieldClass.COST, SensitiveResource.PURCHASE_ORDER
        ),
        suppliers_visible=field_visible(
            current.policy, FieldClass.SUPPLIER, SensitiveResource.PURCHASE_ORDER
        ),
    )


# --- #233 si draft (ADR 0353)
from app.repositories.si_draft import SiDraftRepository  # noqa: E402
from app.services.si_draft_service import SiDraftService  # noqa: E402


def get_si_draft_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
) -> SiDraftService:
    """The shipping instructions draft; its master values come from the compose loader."""
    return SiDraftService(ctx, SiDraftRepository(db), repos)


# --- #173 external users
from app.repositories.external_user import (  # noqa: E402
    ExternalAccessGrantRepository,
    ExternalLookups,
    ExternalUserRepository,
)
from app.services.external_user_service import (  # noqa: E402
    ExternalUserRepositories,
    ExternalUserService,
)


def get_external_user_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExternalUserService:
    """Outside people (ADR 0410): invitations use the workspace invitation lifetime and go out as
    application-level invitations through the outbox (ADR 0450)."""
    settings = get_settings()
    # TODO(#182): pass the portal's sign-in address as `redirect_url` once the portal sign-in
    # ticket gives the portal one; until then Clerk's hosted sign-up is used (ADR 0410 §0).
    return ExternalUserService(
        ctx,
        ExternalUserRepositories(
            users=ExternalUserRepository(db),
            grants=ExternalAccessGrantRepository(db),
            lookups=ExternalLookups(db),
            outbox=OutboxRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
        invitation_ttl=timedelta(days=settings.invitation_expiry_days),
    )


# --- #199 split merge (ADR 0351)
from app.services.shipment_split_service import ShipmentSplitService  # noqa: E402


def get_shipment_split_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> ShipmentSplitService:
    """Split and merge go through the coordinator, which numbers the new shipment of a split."""
    repos = ShipmentRepositories.from_session(db)
    return ShipmentSplitService(ctx, repos, ShipmentCoordinator(ctx, repos, numbering))


# --- end #199


# --- #220 dg declaration (ADR 0352)
from app.repositories.dg_declaration import DgDeclarationRepository  # noqa: E402
from app.services.dg_declaration_service import DgDeclarationService  # noqa: E402


def get_dg_declaration_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
) -> DgDeclarationService:
    """The shipment's DG declaration; its lines read the products' DG data fresh."""
    return DgDeclarationService(ctx, DgDeclarationRepository(db), repos)


# --- #285 document sets (ADR 0357)
from app.clients.rendering.base import DocumentRenderer  # noqa: E402
from app.clients.rendering.factory import get_renderer  # noqa: E402
from app.repositories.document_set import DocumentSetRepository  # noqa: E402
from app.services.document_set_service import (  # noqa: E402
    DocumentSetRepositories,
    DocumentSetService,
)


def get_document_renderer() -> DocumentRenderer:
    """The rendering port (PDFium); overridden in tests."""
    return get_renderer()


def get_document_set_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    documents: DocumentService = Depends(get_document_service),
    storage: ObjectStorage = Depends(get_object_storage),
    renderer: DocumentRenderer = Depends(get_document_renderer),
    pdf: PdfRenderer = Depends(get_pdf),
    messages: MessageService = Depends(get_message_service),
    current: CurrentUser = Depends(get_current_user),
) -> DocumentSetService:
    """Document sets: merge through the rendering port, send through messages (ADR 0357).
    Items that show supplier costs stay out of reads for roles that may not see them (ADR 0025)."""
    return DocumentSetService(
        ctx,
        DocumentSetRepositories(
            sets=DocumentSetRepository(db), audit=AuditRepository(db), events=EventRepository(db)
        ),
        documents=documents,
        storage=storage,
        renderer=renderer,
        pdf=pdf,
        messages=messages,
        costs_visible=cost_documents_visible(current.policy),
    )


# --- end #285


# --- #146 FTA origin worksheets (ADR 0287)
from app.repositories.origin import OriginWorksheetRepository  # noqa: E402
from app.rules.origin.loader import AgreementCatalog, production_agreements  # noqa: E402
from app.services.origin_service import (  # noqa: E402
    OriginRepositories,
    OriginWorksheetService,
)


def get_origin_agreements() -> AgreementCatalog:
    """The trade agreements on offer (tests override this with the synthetic agreement)."""
    return production_agreements()


def get_origin_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    agreements: AgreementCatalog = Depends(get_origin_agreements),
) -> OriginWorksheetService:
    """Origin worksheets: rules of origin per product and trade agreement."""
    return OriginWorksheetService(
        ctx,
        OriginRepositories(
            worksheets=OriginWorksheetRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        agreements,
        permissions=current.permissions,
    )


# --- #308 cases
from app.repositories.case import CaseRepository, CaseSettingsRepository  # noqa: E402
from app.services.case_service import (  # noqa: E402
    CaseRepositories,
    CaseService,
    CaseSettingsService,
)


async def get_case_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CaseService:
    """Cases: buyer and supplier complaints and requests tracked to resolution."""
    return CaseService(
        ctx,
        CaseRepositories(
            cases=CaseRepository(db),
            settings=CaseSettingsRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        await get_numbering_service(db, ctx),
        permissions=current.permissions,
    )


def get_case_settings_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CaseSettingsService:
    return CaseSettingsService(
        ctx, CaseSettingsRepository(db), AuditRepository(db), EventRepository(db)
    )


# --- #74 data-residency notes
from app.services.residency_service import ResidencyService  # noqa: E402


def get_residency_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> ResidencyService:
    return ResidencyService(ctx, TenantRepository(db), LegalEntityRepository(db))


# --- #316 leads
from app.repositories.lead_source import LeadSourceRepository  # noqa: E402
from app.services.lead_intake_service import LeadEnquiries, LeadIntakeService  # noqa: E402
from app.services.lead_source_service import LeadSourceService  # noqa: E402


def get_lead_source_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> LeadSourceService:
    return LeadSourceService(
        ctx,
        LeadSourceRepository(db),
        MemberDirectory(db),
        AuditRepository(db),
        EventRepository(db),
        permissions=current.permissions,
    )


def get_lead_intake_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> LeadIntakeService:
    """The public intake: it opens its own system and tenant sessions (webhook pattern)."""
    return LeadIntakeService(sessions)


async def lead_enquiries(db: AsyncSession, ctx: TenantContext) -> LeadEnquiries:
    """Enquiries made from leads, on the request's session (the `leads` import kind)."""
    return await LeadEnquiries.on(ctx, db)


# --- #294 returns (ADR 0413)
from app.repositories.trade_return import TradeReturnRepository  # noqa: E402
from app.services.return_service import ReturnRepositories, ReturnService  # noqa: E402


async def get_return_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    credit_notes: InvoiceLifecycleService = Depends(get_invoice_lifecycle_service),
) -> ReturnService:
    """Returns: agreeing a credit-note return books its credit note through the invoice-note flow
    (ADR 0102); the re-import shipment is created by the shipment coordinator (ADR 0002)."""
    numbering = await get_numbering_service(db, ctx)
    return ReturnService(
        ctx,
        ReturnRepositories(
            returns=TradeReturnRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        numbering,
        credit_notes,
        ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db), numbering),
        permissions=frozenset(current.permissions),
    )


# --- end #294


# --- #317 origin certificates (ADR 0359)
from app.repositories.origin_certificate import (  # noqa: E402
    OriginCertificateLineRepository,
    OriginCertificateLookups,
    OriginCertificateRepository,
)
from app.services.origin_certificate_service import (  # noqa: E402
    OriginCertificateRepositories,
    OriginCertificateService,
)


def get_origin_certificate_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> OriginCertificateService:
    """Issuing a certificate re-derives the shipment's tracks through the coordinator."""
    return OriginCertificateService(
        ctx,
        OriginCertificateRepositories(
            certificates=OriginCertificateRepository(db),
            lines=OriginCertificateLineRepository(db),
            lookups=OriginCertificateLookups(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        shipment_facts=TrackSignals(
            ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
        ),
    )


# --- end #317


# --- #325 legalisation (ADR 0361)
from app.repositories.legalisation import LegalisationRepository  # noqa: E402
from app.repositories.shipment import ShipmentRepository  # noqa: E402
from app.repositories.shipment_requirement import ShipmentDocRequirementRepository  # noqa: E402
from app.services.legalisation_service import (  # noqa: E402
    LegalisationRepositories,
    LegalisationService,
)


def get_legalisation_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> LegalisationService:
    """Legalisation jobs on a shipment's documents (ADR 0361)."""
    return LegalisationService(
        ctx,
        LegalisationRepositories(
            jobs=LegalisationRepository(db),
            shipments=ShipmentRepository(db),
            rules=PartyDocumentRequirementRepository(db),
            timers=TimerRepository(db),
            requirements=ShipmentDocRequirementRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
    )


# --- end #325


# --- #284 guarantees
from app.repositories.bank_guarantee import BankGuaranteeRepository  # noqa: E402
from app.services.bank_guarantee_service import (  # noqa: E402
    BankGuaranteeRepositories,
    BankGuaranteeService,
)


def get_bank_guarantee_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> BankGuaranteeService:
    """Bank guarantees and standby LCs: finance data."""
    return BankGuaranteeService(
        ctx,
        BankGuaranteeRepositories(
            guarantees=BankGuaranteeRepository(db),
            lookups=BankLookupRepository(db),
            tenants=TenantRepository(db),
            timers=TimerRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )


# --- #89 ClamAV scanner (ADR 0431)
from app.clients.scanning.factory import virus_scanner_checks  # noqa: E402

# --- #115 export-control API (ADR 0284)
from app.repositories.document import DocumentRepository  # noqa: E402
from app.repositories.export_controls import (  # noqa: E402
    EndUserStatementRepository,
    ExportControlClassificationRepository,
    ExportLicenceDrawdownRepository,
    ExportLicenceRepository,
)
from app.repositories.quality import QualityLookups  # noqa: E402
from app.services.export_controls.classification_service import (  # noqa: E402
    ExportControlClassificationService,
)
from app.services.export_controls.licence_service import (  # noqa: E402
    ExportLicenceRepositories,
    ExportLicenceService,
)


def get_export_control_classification_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExportControlClassificationService:
    """A product's export-control classifications (master data)."""
    return ExportControlClassificationService(
        _product_records(db, ctx),
        ExportControlClassificationRepository(db),
        WorkspaceCountryPackRepository(db),
        TenantRepository(db),
        DocumentRepository(db),
        permissions=current.permissions,
    )


def get_export_licence_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExportLicenceService:
    """The export licence register and end-user statements (trade data)."""
    return ExportLicenceService(
        ctx,
        ExportLicenceRepositories(
            licences=ExportLicenceRepository(db),
            drawdowns=ExportLicenceDrawdownRepository(db),
            statements=EndUserStatementRepository(db),
            packs=WorkspaceCountryPackRepository(db),
            tenants=TenantRepository(db),
            entities=LegalEntityRepository(db),
            documents=DocumentRepository(db),
            lookups=QualityLookups(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )


# --- end #115


# --- #116 export-control checks (ADR 0284)
from app.repositories.export_control_decisions import (  # noqa: E402
    ExportControlDecisionRepository,
    ExportControlLookups,
)
from app.services.export_controls.confirm_guard import ExportControlConfirmGuard  # noqa: E402
from app.services.export_controls.decision_service import (  # noqa: E402
    ExportControlDecisionService,
    ExportControlRepositories,
)


def _export_control_checks(
    db: AsyncSession, ctx: TenantContext, permissions: frozenset[Permission] = frozenset()
) -> ExportControlDecisionService:
    return ExportControlDecisionService(
        ctx,
        ExportControlRepositories(
            decisions=ExportControlDecisionRepository(db),
            lookups=ExportControlLookups(db),
            classifications=ExportControlClassificationRepository(db),
            fx_rates=FxRateRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=permissions,
    )


def _export_control_confirm_guard(
    db: AsyncSession, ctx: TenantContext
) -> ExportControlConfirmGuard:
    return ExportControlConfirmGuard(_export_control_checks(db, ctx))


def get_export_control_decision_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExportControlDecisionService:
    """A sales order's export-control decisions and where its lines stand (SO-02i)."""
    return _export_control_checks(db, ctx, current.permissions)


# --- end #116


# --- #510 drawdowns by hand (ADR 0455 §5)
from app.services.export_controls.manual_drawdowns import (  # noqa: E402
    ManualDrawdownRepositories,
    ManualDrawdownService,
)


def get_manual_drawdown_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ManualDrawdownService:
    """Give an export licence drawdown back, or record one by hand (ECL-02)."""
    return ManualDrawdownService(
        ctx,
        ManualDrawdownRepositories(
            licences=ExportLicenceRepository(db),
            drawdowns=ExportLicenceDrawdownRepository(db),
            lookups=ExportControlLookups(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        get_export_licence_service(db, ctx, current),
        permissions=current.permissions,
    )


# --- end #510


# --- #301 job work (ADR 0414)
from app.repositories.job_work import JobWorkRepository  # noqa: E402
from app.services.job_work_service import JobWorkRepositories, JobWorkService  # noqa: E402
from app.services.stock_service import JobWorkStock  # noqa: E402


async def get_job_work_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> JobWorkService:
    """Job work orders: material leaves and comes back through the stock ledger (ADR 0140);
    costs follow the purchase-order cost rule (ADR 0025)."""
    numbering = await get_numbering_service(db, ctx)
    costs_visible = field_visible(current.policy, FieldClass.COST, SensitiveResource.PURCHASE_ORDER)
    return JobWorkService(
        ctx,
        JobWorkRepositories(
            orders=JobWorkRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
            timers=TimerRepository(db),
            fx_rates=FxRateRepository(db),
        ),
        numbering,
        JobWorkStock(
            ctx,
            BuyingRepositories.on(db),
            numbering,
            costs_visible=costs_visible,
        ),
        permissions=frozenset(current.permissions),
        costs_visible=costs_visible,
    )


# --- end #301


# --- #56 read an LC from a PDF or scan
from app.ai.readers.lc_swift import LcSwiftReader  # noqa: E402
from app.clients.ocr.base import OcrEngine  # noqa: E402
from app.clients.ocr.factory import get_ocr  # noqa: E402
from app.services.ai_usage_service import UsageMeter  # noqa: E402
from app.services.lc_read_service import LcReadService  # noqa: E402


def get_lc_swift_reader(router: ModelRouter = Depends(get_model_router)) -> LcSwiftReader:
    return LcSwiftReader(router)


def get_lc_read_ocr() -> OcrEngine | None:
    """The OCR port for scans (None when switched off); overridden in tests."""
    return get_ocr()


def get_lc_read_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    reader: LcSwiftReader = Depends(get_lc_swift_reader),
    renderer: DocumentRenderer = Depends(get_document_renderer),
    ocr: OcrEngine | None = Depends(get_lc_read_ocr),
    scanner: VirusScanner = Depends(get_upload_scanner),
) -> LcReadService:
    return LcReadService(
        ctx,
        reader,
        renderer,
        ocr,
        scanner,
        UsageMeter.on(ctx, db),
        ocr_languages=get_settings().ocr_languages,
    )


# --- end #56


# --- #98 web push (ADR 0432)
from app.repositories.push_subscription import PushSubscriptionRepository  # noqa: E402
from app.services.push_service import PushService  # noqa: E402


def get_push_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> PushService:
    return PushService(
        ctx,
        current.user_id,
        PushSubscriptionRepository(db),
        AuditRepository(db),
        EventRepository(db),
    )


# --- end #98


# --- #332 drives: cloud drives (ADR 0418)
from app.clients.drives.base import DriveClients  # noqa: E402
from app.clients.drives.factory import get_drive_clients as _drive_clients  # noqa: E402
from app.repositories.drive import DriveRepositories  # noqa: E402
from app.services.drive_service import DriveService, DriveSettings  # noqa: E402


def get_drive_clients() -> DriveClients:
    """Overridden in tests with an in-memory drive."""
    return _drive_clients()


def get_drive_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    composio: ComposioClient = Depends(get_composio_client),
    drives: DriveClients = Depends(get_drive_clients),
) -> DriveService:
    settings = get_settings()
    return DriveService(
        ctx,
        DriveRepositories.on(db),
        approvals=ApprovalService(ctx, ApprovalRepositories.on(db), settings=approval_settings()),
        approval_rows=ApprovalRepositories.on(db).approvals,
        outbox=OutboxRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        access=access,
        composio=composio,
        drives=drives,
        settings=DriveSettings(
            auth_configs=settings.composio_auth_configs,
            callback_url=settings.composio_callback_url,
            document_max_bytes=settings.document_max_bytes,
        ),
    )


def get_drive_import_service(
    service: DriveService = Depends(get_drive_service),
    documents: DocumentRecordService = Depends(get_document_record_service),
) -> DriveService:
    """The drive service with the normal document upload path (scan, size cap, versions)."""
    return service.with_documents(documents)


# --- end #332


# --- #331 signing (ADR 0362)
from app.clients.signing.base import PdfSigner  # noqa: E402
from app.clients.signing.factory import get_pdf_signer  # noqa: E402
from app.repositories.signing_certificate import (  # noqa: E402
    SignedVersionRepository,
    SigningCertificateRepository,
)
from app.services.signing_service import SigningRepositories, SigningService  # noqa: E402


def get_pdf_signer_factory() -> Callable[[], PdfSigner]:
    """How the signer is built (lazily, on first use). Overridden in tests."""
    return get_pdf_signer


def get_signing_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    storage: ObjectStorage = Depends(get_object_storage),
    queue: TaskQueue = Depends(get_queue),
    signer: Callable[[], PdfSigner] = Depends(get_pdf_signer_factory),
    current: CurrentUser = Depends(get_current_user),
) -> SigningService:
    """Signing certificates, signing on finalise and signature reports (ADR 0362)."""
    return SigningService(
        ctx,
        SigningRepositories(
            certificates=SigningCertificateRepository(db),
            documents=DocumentRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
            costs=CostDocumentRepository(db),
            signed_versions=SignedVersionRepository(db),
        ),
        storage=storage,
        queue=queue,
        signer=signer,
        costs_visible=cost_documents_visible(current.policy),
    )


# --- end #331


# --- #61 invitation preview (ACC-03)
from app.services.invitation_preview_service import InvitationPreviewService  # noqa: E402


def get_invitation_preview_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> InvitationPreviewService:
    """The public preview: it opens its own system and tenant sessions (webhook pattern)."""
    return InvitationPreviewService(sessions)


# --- end #61


# --- #28 create workspace (ADR 0457)
from app.api.ratelimits import LimitScope  # noqa: E402
from app.clients.auth.base import OrganizationDirectory  # noqa: E402
from app.clients.auth.factory import get_organization_directory  # noqa: E402
from app.schemas.workspace_create import SignedInUser  # noqa: E402
from app.services.workspace_creation_service import (  # noqa: E402
    WorkspaceCreationService,
    resolve_signed_in_user,
)


def get_workspace_directory() -> OrganizationDirectory | None:
    """The auth provider's directory that creates organizations; overridden in tests."""
    return get_organization_directory()


async def get_signed_in_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    auth: AuthProvider = Depends(get_auth),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
    directory: OrganizationDirectory | None = Depends(get_workspace_directory),
) -> SignedInUser:
    """A verified person, with or without an active organization or membership (only
    `POST /workspaces` uses it). Workspace API keys are refused. Refused tokens count towards
    the per-IP limit, like `get_current_user`."""
    if credentials is None:
        raise UnauthorizedError("Sign in to continue.")
    try:
        if is_api_key(credentials.credentials):
            raise UnauthorizedError(copy.WORKSPACE_CREATION["api_key_refused"])
        principal = await auth.verify(credentials.credentials)
        user = await resolve_signed_in_user(sessions, principal, directory)
    except UnauthorizedError:
        await record_auth_failure(request, limiter)
        raise
    structlog.contextvars.bind_contextvars(user_id=str(user.user_id))
    return user


async def workspace_creation_limit(
    user: SignedInUser = Depends(get_signed_in_user),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
) -> SignedInUser:
    """The sensitive-action limit, per person per hour (there is no tenant yet). Fails closed."""
    await enforce(
        limiter,
        f"{LimitScope.SENSITIVE}:workspaces:{user.user_id}",
        limit=get_settings().sensitive_actions_per_hour,
        window_s=3600,
        fail_open=False,
    )
    return user


def get_workspace_creation_service(
    sessions: SessionMaker = Depends(get_session_factory),
    directory: OrganizationDirectory | None = Depends(get_workspace_directory),
) -> WorkspaceCreationService:
    return WorkspaceCreationService(sessions, directory, get_settings())


# --- end #28


# --- #34 AI settings
from app.repositories.ai_workspace_settings import AIWorkspaceSettingsRepository  # noqa: E402
from app.services.ai_settings_service import AISettingsService  # noqa: E402


def get_ai_settings_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> AISettingsService:
    return AISettingsService(
        ctx, AIWorkspaceSettingsRepository(db), AuditRepository(db), EventRepository(db)
    )


# --- end #34


# --- #94 Draft with AI
from typing import Annotated  # noqa: E402

from app.ai.readers.form_draft import FormDraftReader, FormDraftVisionReader  # noqa: E402
from app.services.ai_draft_service import AIDraftService  # noqa: E402


def get_ai_draft_service(
    # #604: lazy Depends (string annotation, resolved at route build): `get_ai_draft_ocr` is
    # defined later in its own append-only block, so an eager `= Depends(...)` would NameError.
    ocr: Annotated[OcrEngine | None, Depends(get_ai_draft_ocr)],
    ctx: TenantContext = Depends(get_tenant_context),
    sessions: SessionMaker = Depends(get_session_factory),
    storage: ObjectStorage = Depends(get_object_storage),
    router: ModelRouter = Depends(get_ai_router),
    products: ProductIndexService = Depends(get_product_index),
    current: CurrentUser = Depends(get_current_user),
) -> AIDraftService:
    """Opens its own short transactions: none is held across the model call."""

    async def price_lists(s: AsyncSession) -> PriceListService:
        # As `get_price_list_service`, on the draft's own session (only `lookup` is used).
        tenant = await TenantRepository(s).get(ctx.tenant_id)
        numbering = NumberingService(
            ctx,
            NumberingRepository(s),
            AuditRepository(s),
            fiscal_year_start_month=tenant.fiscal_year_start_month if tenant else 1,
        )
        return PriceListService(
            ctx,
            PriceListRepository(s),
            ProductUnitRepository(s),
            CatalogReferenceRepository(s),
            AuditRepository(s),
            EventRepository(s),
            numbering,
            permissions=current.permissions,
        )

    return AIDraftService(
        ctx,
        sessions,
        storage=storage,
        reader=FormDraftReader(router),
        products=products,
        price_lists=price_lists,
        permissions=current.permissions,
        policy=current.policy,
        user_id=current.user_id,
        ocr=ocr,
        vision_reader=FormDraftVisionReader(router),
        ocr_languages=get_settings().ocr_languages,
    )


# --- end #94


# --- #99 report questions
from app.ai.reports.planner import ReportQueryPlanner  # noqa: E402
from app.repositories.report_question import ReportQuestionRunRepository  # noqa: E402
from app.services.report_question_service import ReportQuestionService  # noqa: E402


def get_report_question_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    reports: ReportService = Depends(get_report_service),
    router: ModelRouter = Depends(get_model_router),
) -> ReportQuestionService:
    return ReportQuestionService(
        ctx,
        current.user_id,
        reports,
        ReportQuestionRunRepository(db),
        ReportQueryPlanner(router),
    )


# --- end #99


# --- #67 desks overview and next steps
from app.services.desk_overview_service import DeskOverviewService  # noqa: E402
from app.services.next_steps_service import NextStepsService  # noqa: E402


def get_desk_overview_service(
    db: AsyncSession = DB,
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> DeskOverviewService:
    """Desks overview (ADR 0211): flat reads on the request's transaction."""
    return DeskOverviewService(DeskRepositories.on(db), ApprovalRepository(db), features)


def get_next_steps_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> NextStepsService:
    """Next steps on a record: deterministic, no model (ADR 0211)."""
    return NextStepsService(ctx, DeskRepositories.on(db), features)


# --- end #67


# --- #604 Draft with AI part 1b
def get_ai_draft_ocr() -> OcrEngine | None:
    """The OCR port for scanned draft sources (None when switched off); overridden in tests."""
    return get_ocr()


# --- end #604


# --- #350 import lc presentations (ADR 0397 §9)
from app.repositories.lc_presentation_received import (  # noqa: E402
    LCPresentationReceivedRepository,
)
from app.services.lc_presentation_received_service import (  # noqa: E402
    LCDiscrepancyAcceptanceApplier,
    LCPresentationReceivedService,
)


def _lc_presentation_service(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    approvals: ApprovalService | None = None,
    payments: OutgoingPaymentService | None = None,
    actor: CurrentUser | None = None,
) -> LCPresentationReceivedService:
    return LCPresentationReceivedService(
        ctx,
        LCPresentationReceivedRepository(db),
        TimerRepository(db),
        AuditRepository(db),
        EventRepository(db),
        approvals=approvals,
        payments=payments,
        actor=actor,
    )


def _lc_discrepancy_applier(db: AsyncSession, ctx: TenantContext) -> LCDiscrepancyAcceptanceApplier:
    """Applied by the approving person, in the approval's transaction."""
    return LCDiscrepancyAcceptanceApplier(_lc_presentation_service(db, ctx))


def get_lc_presentation_received_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
    payments: OutgoingPaymentService = Depends(get_outgoing_payment_service),
    current: CurrentUser = Depends(get_current_user),
) -> LCPresentationReceivedService:
    return _lc_presentation_service(db, ctx, approvals=approvals, payments=payments, actor=current)


# --- end #350
# --- #339 government files
from app.repositories.gov_file import GovFileRepository  # noqa: E402
from app.repositories.unit_of_work import UnitOfWork  # noqa: E402
from app.services.compose.loader import SnapshotLoader  # noqa: E402
from app.services.gov_files.inputs import InputAssembler  # noqa: E402
from app.services.gov_files.service import GovFileService  # noqa: E402


def get_gov_file_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    documents: DocumentService = Depends(get_document_service),
    files: FileService = Depends(get_file_service),
    invoice_tax: InvoiceTaxService = Depends(get_invoice_tax_service),
) -> GovFileService:
    """Government data files (ADR 0396): drafted from records, responses read back."""
    runs = GovFileRepository(db)
    entities = LegalEntityRepository(db)
    return GovFileService(
        ctx,
        access,
        runs,
        entities,
        InputAssembler(runs, entities, SnapshotLoader(ComposeRepositories.on(db), ctx.tenant_id)),
        documents,
        files,
        invoice_tax,
        UnitOfWork(db),
        AuditRepository(db),
        EventRepository(db),
    )


# --- end #339


# --- #651 alerts feed
from app.services.alerts.feed import AlertFeedService  # noqa: E402


def get_alert_feed_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> AlertFeedService:
    """The alerts feed (ADR 0700): sources registered per kind, states per alert key."""
    return AlertFeedService(ctx, db, current)


# --- end #651


# --- #714 platform holds (ADR 0704)
from app.services.workspace_hold_service import WorkspaceHoldService  # noqa: E402


def get_workspace_hold_service(
    sessions: SessionMaker = Depends(get_session_factory),
) -> WorkspaceHoldService:
    return WorkspaceHoldService(sessions)


# --- end #714


# --- #702 checklist correction note
from app.services.customs_correction_note_service import (  # noqa: E402
    CustomsCorrectionNoteService,
)


def get_customs_correction_note_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
) -> CustomsCorrectionNoteService:
    return CustomsCorrectionNoteService(
        ctx,
        CustomsJobRepository(db),
        CustomsChecklistRepository(db),
        CustomsLookupRepository(db),
        ContactRepository(db),
        TenantRepository(db),
        LegalEntityRepository(db),
        ApprovalRepository(db),
        approvals,
        AuditRepository(db),
        EventRepository(db),
    )


# --- end #702


# --- #216 shipment costs
from app.repositories.shipment_costs import ShipmentCostsRepository  # noqa: E402
from app.services.shipment_costs_service import ShipmentCostsService  # noqa: E402


def get_shipment_costs_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ShipmentCostsService:
    """Costed against actual costs of a shipment; amounts follow the caller's field policy on
    supplier bills (ADR 0371 §5, 0145)."""
    return ShipmentCostsService(ctx.tenant_id, ShipmentCostsRepository(db), current.policy)


# --- end #216

# --- #329 accounting integrations API (ADR 0395)
from app.clients.accounting.factory import get_accounting_provider  # noqa: E402
from app.clients.accounting.oauth import get_accounting_oauth  # noqa: E402
from app.clients.kms.factory import get_key_encryption_keys  # noqa: E402
from app.repositories.accounting import (  # noqa: E402
    AccountingRepositories,
    AccountingSyncLogRepository,
)
from app.services.accounting.service import (  # noqa: E402
    AccountingOAuthCallback,
    AccountingService,
    OAuthFor,
    ProviderFor,
)


def get_accounting_providers() -> ProviderFor:
    """The provider port per key (overridden in tests with the fake)."""
    return get_accounting_provider


def get_accounting_oauth_port() -> OAuthFor:
    """The vendors' sign-in, built when first needed (overridden in tests with the fake)."""
    return get_accounting_oauth


def get_accounting_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    providers: ProviderFor = Depends(get_accounting_providers),
    oauth: OAuthFor = Depends(get_accounting_oauth_port),
) -> AccountingService:
    return AccountingService(
        ctx,
        AccountingRepositories.on(db),
        AccountingSyncLogRepository(db),
        providers=providers,
        oauth=oauth,
        keys=get_key_encryption_keys(),
        member_id=current.user_id,
    )


def get_accounting_oauth_callback(
    sessions: SessionMaker = Depends(get_session_factory),
    oauth: OAuthFor = Depends(get_accounting_oauth_port),
) -> AccountingOAuthCallback:
    """The unauthenticated callback: it opens its own tenant sessions from the state."""
    return AccountingOAuthCallback(
        sessions,
        oauth=oauth,
        keys=get_key_encryption_keys(),
        web_app_url=get_settings().web_app_url,
    )


# --- end #329


# --- #710 AI credits for the workspace
from app.repositories.ai_credit_reads import AICreditReadRepository  # noqa: E402
from app.repositories.ai_credits import AICreditRepository  # noqa: E402
from app.services.ai_credit_account_service import CreditAccountService  # noqa: E402


def get_credit_account_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> CreditAccountService:
    return CreditAccountService(
        ctx,
        AICreditReadRepository(db),
        AICreditRepository(db),
        TenantRepository(db),
        OutboxRepository(db),
        AuditRepository(db),
        EventRepository(db),
        member_email=current.email,
    )


# --- end #710

# --- #300 courier dispatches
from app.repositories.courier_dispatch import CourierDispatchRepository  # noqa: E402
from app.services.courier_dispatch_service import (  # noqa: E402
    CourierDispatchRepositories,
    CourierDispatchService,
)


def get_courier_dispatch_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> CourierDispatchService:
    """Courier dispatches of original documents (ADR 0357)."""
    return CourierDispatchService(
        ctx,
        CourierDispatchRepositories(
            dispatches=CourierDispatchRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
    )


# --- end #300

# --- #644 bill of materials
from app.repositories.bom import BomRepository  # noqa: E402
from app.services.bom_service import BomService  # noqa: E402


def get_bom_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> BomService:
    """Bills of materials on products (ADR 0730)."""
    return BomService(
        ctx, BomRepository(db), ProductRepository(db), AuditRepository(db), EventRepository(db)
    )


# --- end #644

# --- #252 insurance declarations (ADR 0354)
from app.repositories.insurance_declaration import (  # noqa: E402
    InsuranceDeclarationRepository,
)
from app.services.insurance_declaration_service import (  # noqa: E402
    DeclarationRepositories,
    InsuranceDeclarationService,
)


def get_insurance_declaration_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    numbering: NumberingService = Depends(get_numbering_service),
) -> InsuranceDeclarationService:
    """Insurance declarations (ADR 0354): finance data, so `finance:read` / `finance:write`."""
    return InsuranceDeclarationService(
        ctx,
        DeclarationRepositories(
            declarations=InsuranceDeclarationRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        numbering,
    )


# --- end #252

# --- #35 holiday overrides
from app.repositories.calendar import HolidayOverrideRepository  # noqa: E402
from app.services.holiday_override_service import HolidayOverrideService  # noqa: E402


def get_holiday_override_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> HolidayOverrideService:
    return HolidayOverrideService(
        ctx, HolidayOverrideRepository(db), AuditRepository(db), EventRepository(db)
    )


# --- end #35


# --- #264 report schedules (RPT-15, ADR 0393)
from app.repositories.report_schedule import ReportScheduleRepository  # noqa: E402
from app.services.report_schedule_service import (  # noqa: E402
    ReportScheduleApprovalApplier,
    ReportScheduleService,
    ScheduleRepositories,
)


def _report_schedule_applier(db: AsyncSession, ctx: TenantContext) -> ReportScheduleApprovalApplier:
    """Applied by the approving person, in the approval's transaction."""
    return ReportScheduleApprovalApplier(
        ctx, ReportScheduleRepository(db), AuditRepository(db), EventRepository(db)
    )


def get_report_schedule_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    approvals: ApprovalService = Depends(get_approval_service),
) -> ReportScheduleService:
    """Report schedules; outside recipients are approved through Approvals."""
    return ReportScheduleService(
        ctx,
        ScheduleRepositories(
            schedules=ReportScheduleRepository(db),
            dashboards=DashboardDefinitionRepository(db),
            saved_views=SavedViewRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        approvals,
        permissions=current.permissions,
        policy=current.policy,
    )


# --- end #264


# --- #107 AI highlights on a report
from app.ai.reports.summary import ReportSummariser  # noqa: E402
from app.services.report_summary_service import ReportSummaryService  # noqa: E402


def get_report_summary_service(
    ctx: TenantContext = Depends(get_tenant_context),
    reports: ReportService = Depends(get_report_service),
    router: ModelRouter = Depends(get_model_router),
) -> ReportSummaryService:
    return ReportSummaryService(ctx, reports, ReportSummariser(router))


# --- end #107


# --- #182 portal session (ADR 0410 §5)
from app.core.portal import WORKSPACE_HEADER, PortalErrorCode, PortalSession  # noqa: E402
from app.services.portal_session_service import (  # noqa: E402
    PortalSessionService,
    not_invited,
)


def get_portal_directory() -> OrganizationDirectory | None:
    """Where the portal resolver reads a Clerk user's verified email. Overridden in tests."""
    return get_organization_directory()


def get_portal_session_service(
    sessions: SessionMaker = Depends(get_session_factory),
    directory: OrganizationDirectory | None = Depends(get_portal_directory),
) -> PortalSessionService:
    return PortalSessionService(sessions, directory)


def _portal_workspace(request: Request) -> uuid.UUID | None:
    raw = request.headers.get(WORKSPACE_HEADER)
    if raw is None or not raw.strip():
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError as exc:
        # Not a workspace id: no portal there.
        raise not_invited() from exc


async def get_portal_session(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    sessions: SessionMaker = Depends(get_session_factory),
    auth: AuthProvider = Depends(get_auth),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
    directory: OrganizationDirectory | None = Depends(get_portal_directory),
) -> PortalSession:
    """An outside person's portal session (ADR 0410 §5), never a member's. Refused tokens count
    towards the per-IP limit exactly like member tokens (ADR 0066); API keys never open it."""
    if credentials is None:
        raise UnauthorizedError(
            copy.PORTAL["sign_in_required"],
            details={"code": PortalErrorCode.SIGN_IN_REQUIRED.value},
        )
    if is_api_key(credentials.credentials):
        await record_auth_failure(request, limiter)
        raise not_invited()
    try:
        principal = await auth.verify(credentials.credentials)
    except UnauthorizedError as exc:
        await record_auth_failure(request, limiter)
        raise UnauthorizedError(
            copy.PORTAL["sign_in_required"],
            details={"code": PortalErrorCode.SIGN_IN_REQUIRED.value},
        ) from exc
    try:
        session = await PortalSessionService(sessions, directory).resolve(
            principal, _portal_workspace(request)
        )
    except PermissionDeniedError as exc:
        # A token no portal row accepts counts like a refused member token (ADR 0066).
        if (exc.details or {}).get("code") == PortalErrorCode.NOT_INVITED.value:
            await record_auth_failure(request, limiter)
        raise
    request.state.portal_session = session
    return session


# --- end #182


# --- #179 AI twins base: AI suggestions
from app.repositories.ai_suggestion import AISuggestionRepository  # noqa: E402
from app.services.ai_suggestion_service import AISuggestionService  # noqa: E402


def get_ai_suggestion_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> AISuggestionService:
    """AI suggestions (#179): the permissions to read and decide follow each subject type."""
    return AISuggestionService(
        ctx,
        db,
        suggestions=AISuggestionRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        permissions=current.permissions,
    )


# --- end #179


# --- #647 checklist check
from app.repositories.customs import CustomsChecklistFindingRepository  # noqa: E402
from app.repositories.extraction import ExtractionRunRepository as _ExtractionRuns  # noqa: E402
from app.repositories.payments import IncentiveRepository as _Incentives  # noqa: E402
from app.services.customs_checklist_check_service import (  # noqa: E402
    CustomsChecklistCheckService,
)


def get_customs_checklist_check_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
    consistency: ConsistencyService = Depends(get_consistency_service),
) -> CustomsChecklistCheckService:
    """The broker's checklist compared with our records (ADR 0720): deterministic, no AI."""
    return CustomsChecklistCheckService(
        ctx,
        CustomsJobRepository(db),
        CustomsChecklistRepository(db),
        CustomsChecklistFindingRepository(db),
        CustomsDeclarationRepository(db),
        CustomsLookupRepository(db),
        repos,
        consistency,
        _Incentives(db),
        _ExtractionRuns(db),
        AuditRepository(db),
        EventRepository(db),
    )


# --- end #647


# --- #682 onboarding import API
from app.repositories.onboarding_import import OnboardingRepositories  # noqa: E402
from app.services.onboarding_import_service import (  # noqa: E402
    OnboardingImportService,
    OnboardingLimits,
)


def get_onboarding_import_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    storage: ObjectStorage = Depends(get_object_storage),
    scanner: VirusScanner = Depends(get_upload_scanner),
    queue: TaskQueue = Depends(get_queue),
    features: AIFeatureService = Depends(get_ai_feature_service),
) -> OnboardingImportService:
    """Onboarding import batches (IMX-05): files are scanned, stored and queued for reading."""
    settings = get_settings()
    return OnboardingImportService(
        ctx,
        OnboardingRepositories.on(db),
        TenantRepository(db),
        storage,
        scanner,
        queue,
        features,
        OnboardingLimits(
            document_max_bytes=settings.document_max_bytes,
            import_max_bytes=settings.import_max_bytes,
            max_files_per_batch=settings.onboarding_max_files_per_batch,
            max_files_per_request=settings.onboarding_max_files_per_request,
            batch_budget_usd=settings.onboarding_batch_budget_usd,
        ),
    )


# --- end #682


# --- #674 component demand
from app.repositories.component_demand import ComponentDemandRepository  # noqa: E402
from app.services.component_demand.service import ComponentDemandService  # noqa: E402


def get_component_demand_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    purchase_orders: PurchaseOrderService = Depends(get_purchase_order_service),
) -> ComponentDemandService:
    """Component demand from BOMs (ADR 0731); POs are created through the purchase order service."""
    # Hidden when suppliers are hidden on purchase orders or on product suppliers (ADR 0145).
    suppliers_visible = field_visible(
        current.policy, FieldClass.SUPPLIER, SensitiveResource.PURCHASE_ORDER
    ) and field_visible(current.policy, FieldClass.SUPPLIER, SensitiveResource.PRODUCT_SUPPLIER)
    return ComponentDemandService(
        ctx,
        ComponentDemandRepository(db),
        BomRepository(db),
        AuditRepository(db),
        EventRepository(db),
        purchase_orders,
        suppliers_visible=suppliers_visible,
    )


# --- end #674

# --- #690 onboarding review
from app.services.onboarding_review_service import (  # noqa: E402
    OnboardingReviewService,
    ReviewCreators,
)


def get_onboarding_review_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    parties: PartyService = Depends(get_party_service),
    products: ProductService = Depends(get_product_service),
    company: CompanyService = Depends(get_company_service),
    numbering: NumberingService = Depends(get_numbering_service),
) -> OnboardingReviewService:
    """Reviewing an onboarding import (ADR 0724): accepted proposals are created by the services
    manual entry uses, on the request's transaction; bank numbers show to `bank:reveal` only."""
    return OnboardingReviewService(
        ctx,
        db,
        OnboardingRepositories.on(db),
        ReviewCreators(
            lookup=MasterDataLookupRepository(db),
            parties=parties,
            products=products,
            company=company,
            banks=bank_account_service(db, ctx, reveal=False, permissions=current.permissions),
            numbering=numbering,
            series=NumberingRepository(db),
        ),
        permissions=current.permissions,
        reveal_bank=field_visible(current.policy, FieldClass.BANK, SensitiveResource.BANK_ACCOUNT),
    )


# --- end #690


# --- #223 margin
from app.repositories.margin import MarginRepository  # noqa: E402
from app.services.margin_service import MarginService  # noqa: E402
from app.services.realised_fx_service import RealisedFxCalculator  # noqa: E402


def get_margin_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> MarginService:
    """Profit of a shipment or a sales order; amounts follow the caller's margin and cost
    visibility (ADR 0371 "Profit", 0145)."""
    repos = PaymentRepositories.on(db)
    costs_repo = ShipmentCostsRepository(db)
    return MarginService(
        ctx.tenant_id,
        MarginRepository(db),
        ShipmentCostsService(ctx.tenant_id, costs_repo, current.policy),
        costs_repo,
        RealisedFxCalculator(repos.realised_fx, repos.fx_rates),
        repos.realised_fx,
        current.policy,
    )


# --- end #223


# --- #692 onboarding template candidates
from app.services.onboarding.templates import TemplateCandidateService  # noqa: E402


def get_template_candidate_service(db: AsyncSession = DB) -> TemplateCandidateService:
    """Template candidates of an onboarding import (IMX-05): read-only, rules over stored rows."""
    return TemplateCandidateService(OnboardingRepositories.on(db))


# --- end #692

# --- #681 reissue (ADR 0711)
from app.services.document_reissue_service import DocumentReissueService  # noqa: E402


def get_document_reissue_service(
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
    compose: ComposeService = Depends(get_compose_service),
    sets: DocumentSetService = Depends(get_document_set_service),
) -> DocumentReissueService:
    """Reissue one document, or the out-of-date documents of a set, through compose."""
    return DocumentReissueService(ctx, repos, compose=compose, sets=sets)


# --- end #681 reissue

# --- #670 owner dashboard profit
from app.repositories.dashboard import OwnerProfitRepository  # noqa: E402
from app.services.owner_profit_service import OwnerProfitService  # noqa: E402


def get_owner_profit_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    margins: MarginService = Depends(get_margin_service),
) -> OwnerProfitService:
    """Profit of the shipments invoiced in the period: the sum of the per-shipment margins."""
    _, lookups, _ = _payment_parts(db, ctx)
    return OwnerProfitService(
        ctx,
        OwnerProfitRepository(db),
        lookups,
        margins,
        amounts_visible=field_visible(
            current.policy, FieldClass.MARGIN, SensitiveResource.SALES_ORDER
        ),
    )


# --- end #670
