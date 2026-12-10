"""Shared FastAPI dependencies — assemble services (service <- repositories <- db session).

New features put their providers in their own module, `app/api/deps/<feature>.py`, and import them
from there. This file only re-exports the names that existed when deps.py was split (#799); the list
is frozen (`tests/scripts/registry_frozen.json`): never add to it."""

# ruff: noqa: I001 - the modules run in the old file's order.

from __future__ import annotations

from app.ai.purser.planner import PlannerSettings as PlannerSettings
from app.ai.readers.buyer_po import BuyerPoReader as BuyerPoReader
from app.ai.readers.coa import CoaReader as CoaReader
from app.ai.readers.compose_assist import ComposeAssistReader as ComposeAssistReader
from app.ai.readers.documents import NameEquivalenceReader as NameEquivalenceReader
from app.ai.readers.form_draft import FormDraftReader as FormDraftReader
from app.ai.readers.form_draft import FormDraftVisionReader as FormDraftVisionReader
from app.ai.readers.freight_quote import FreightQuoteReader as FreightQuoteReader
from app.ai.readers.import_column_mapping import (
    ImportColumnMappingReader as ImportColumnMappingReader,
)
from app.ai.readers.intake import ReplyDraftReader as ReplyDraftReader
from app.ai.readers.intake import RequirementExtractReader as RequirementExtractReader
from app.ai.readers.lc_swift import LcSwiftReader as LcSwiftReader
from app.ai.readers.payment_advice import PaymentAdviceReader as PaymentAdviceReader
from app.ai.readers.recovery_wording import RecoveryWordingReader as RecoveryWordingReader
from app.ai.reports.planner import ReportQueryPlanner as ReportQueryPlanner
from app.ai.reports.summary import ReportSummariser as ReportSummariser
from app.ai.router.factory import build_model_router as build_model_router
from app.ai.router.router import ModelRouter as ModelRouter
from app.api.ratelimits import LimitScope as LimitScope
from app.api.ratelimits import client_ip as client_ip
from app.api.ratelimits import enforce as enforce
from app.api.ratelimits import get_request_rate_limiter as get_request_rate_limiter
from app.api.ratelimits import record_auth_failure as record_auth_failure
from app.clients.accounting.factory import get_accounting_provider as get_accounting_provider
from app.clients.accounting.oauth import get_accounting_oauth as get_accounting_oauth
from app.clients.auth.base import AuthProvider as AuthProvider
from app.clients.auth.base import OrganizationDirectory as OrganizationDirectory
from app.clients.auth.factory import get_auth_provider as get_auth_provider
from app.clients.auth.factory import get_organization_directory as get_organization_directory
from app.clients.composio.base import ComposioClient as ComposioClient
from app.clients.composio.factory import get_composio as get_composio
from app.clients.drives.base import DriveClients as DriveClients
from app.clients.drives.factory import get_drive_clients as _drive_clients  # noqa: F401
from app.clients.embeddings.factory import get_embeddings as get_embeddings
from app.clients.kms.factory import get_key_encryption_keys as get_key_encryption_keys
from app.clients.ocr.base import OcrEngine as OcrEngine
from app.clients.ocr.factory import get_ocr as get_ocr
from app.clients.pdf.base import PdfRenderer as PdfRenderer
from app.clients.pdf.factory import get_pdf_renderer as get_pdf_renderer
from app.clients.queue.base import TaskQueue as TaskQueue
from app.clients.queue.factory import get_task_queue as get_task_queue
from app.clients.ratelimit.base import RateLimiter as RateLimiter
from app.clients.rendering.base import DocumentRenderer as DocumentRenderer
from app.clients.rendering.factory import get_renderer as get_renderer
from app.clients.scanning.base import VirusScanner as VirusScanner
from app.clients.scanning.factory import get_virus_scanner as get_virus_scanner
from app.clients.scanning.factory import virus_scanner_checks as virus_scanner_checks
from app.clients.signing.base import PdfSigner as PdfSigner
from app.clients.signing.factory import get_pdf_signer as get_pdf_signer
from app.clients.storage.base import ObjectStorage as ObjectStorage
from app.clients.storage.factory import get_storage as get_storage
from app.clients.stream.factory import get_stream_bus as get_stream_bus
from app.clients.tracking.factory import TrackingProviders as TrackingProviders
from app.clients.tracking.factory import get_tracking_providers as get_tracking_providers
from app.clients.vectors.factory import get_vector_store as get_vector_store
from app.clients.webhooks.factory import allow_private_targets as allow_private_targets
from app.core import copy as copy
from app.core import tenancy as tenancy
from app.core.access_policy import FieldClass as FieldClass
from app.core.access_policy import SensitiveResource as SensitiveResource
from app.core.access_policy import cost_documents_visible as cost_documents_visible
from app.core.access_policy import field_visible as field_visible
from app.core.access_policy import payables_visible as payables_visible
from app.core.ai_features import AIFeature as AIFeature
from app.core.approval_constants import ActionType as ActionType
from app.core.config import Settings as Settings
from app.core.config import get_settings as get_settings
from app.core.constants import ActorType as ActorType
from app.core.constants import DependencyName as DependencyName
from app.core.exceptions import BadRequestError as BadRequestError
from app.core.exceptions import ConfigError as ConfigError
from app.core.exceptions import NotFoundError as NotFoundError
from app.core.exceptions import PermissionDeniedError as PermissionDeniedError
from app.core.exceptions import UnauthorizedError as UnauthorizedError
from app.core.permissions import Permission as Permission
from app.core.portal import PortalErrorCode as PortalErrorCode
from app.core.portal import PortalSession as PortalSession
from app.core.portal import WORKSPACE_HEADER as WORKSPACE_HEADER
from app.core.redis import get_redis as get_redis
from app.core.tenancy import TenantContext as TenantContext
from app.db.session import SessionFactory as SessionFactory
from app.db.session import SessionMaker as SessionMaker
from app.db.session import engine as engine
from app.db.session import system_session as system_session
from app.db.session import tenant_session as tenant_session
from app.db.vectors import VectorRepository as VectorRepository
from app.repositories.access_request import AccessRequestRepository as AccessRequestRepository
from app.repositories.accounting import AccountingRepositories as AccountingRepositories
from app.repositories.accounting import AccountingSyncLogRepository as AccountingSyncLogRepository
from app.repositories.activity import AuditRepository as AuditRepository
from app.repositories.activity import EventRepository as EventRepository
from app.repositories.ai_credit_reads import AICreditReadRepository as AICreditReadRepository
from app.repositories.ai_credits import AICreditRepository as AICreditRepository
from app.repositories.ai_feature import AIFeatureSettingRepository as AIFeatureSettingRepository
from app.repositories.ai_run import AIRunRepositories as AIRunRepositories
from app.repositories.ai_run import AIRunViewRepository as AIRunViewRepository
from app.repositories.ai_run import ai_run_repositories as ai_run_repositories
from app.repositories.ai_suggestion import AISuggestionRepository as AISuggestionRepository
from app.repositories.ai_usage import AIUsageRepository as AIUsageRepository
from app.repositories.ai_workspace_settings import (
    AIWorkspaceSettingsRepository as AIWorkspaceSettingsRepository,
)
from app.repositories.approval import ApprovalRepositories as ApprovalRepositories
from app.repositories.approval import ApprovalRepository as ApprovalRepository
from app.repositories.archive import DependentsRepository as DependentsRepository
from app.repositories.bank_facility import BankFacilityRepository as BankFacilityRepository
from app.repositories.bank_guarantee import BankGuaranteeRepository as BankGuaranteeRepository
from app.repositories.bank_submission import BankDiscrepancyRepository as BankDiscrepancyRepository
from app.repositories.bank_submission import BankLookupRepository as BankLookupRepository
from app.repositories.bank_submission import (
    BankSubmissionDocumentRepository as BankSubmissionDocumentRepository,
)
from app.repositories.bank_submission import BankSubmissionRepository as BankSubmissionRepository
from app.repositories.bank_submission import (
    BankSubmissionShipmentRepository as BankSubmissionShipmentRepository,
)
from app.repositories.bom import BomRepository as BomRepository
from app.repositories.buyer_po import BuyerPoDifferenceRepository as BuyerPoDifferenceRepository
from app.repositories.buyer_po import BuyerPoLineRepository as BuyerPoLineRepository
from app.repositories.buyer_po import BuyerPoLookupRepository as BuyerPoLookupRepository
from app.repositories.buyer_po import BuyerPoRepository as BuyerPoRepository
from app.repositories.buying import BuyingRepositories as BuyingRepositories
from app.repositories.calendar import HolidayOverrideRepository as HolidayOverrideRepository
from app.repositories.case import CaseRepository as CaseRepository
from app.repositories.case import CaseSettingsRepository as CaseSettingsRepository
from app.repositories.check import CheckRuleRepository as CheckRuleRepository
from app.repositories.check import CheckRunRepository as CheckRunRepository
from app.repositories.check import DiscrepancyRepository as DiscrepancyRepository
from app.repositories.claim import ClaimRepository as ClaimRepository
from app.repositories.commission import (
    CommissionAgreementRepository as CommissionAgreementRepository,
)
from app.repositories.company import (
    ApprovalLimitSettingsRepository as ApprovalLimitSettingsRepository,
)
from app.repositories.company import CompanyBankAccountRepository as CompanyBankAccountRepository
from app.repositories.company import CompanyRegistrationRepository as CompanyRegistrationRepository
from app.repositories.company import PaymentTermRepository as PaymentTermRepository
from app.repositories.compliance_calendar import (
    ComplianceCalendarRepository as ComplianceCalendarRepository,
)
from app.repositories.component_demand import ComponentDemandRepository as ComponentDemandRepository
from app.repositories.compose import ComposeRepositories as ComposeRepositories
from app.repositories.compose import DocumentTemplateRepository as DocumentTemplateRepository
from app.repositories.compose import GeneratedDocumentRepository as GeneratedDocumentRepository
from app.repositories.cost_documents import CostDocumentRepository as CostDocumentRepository
from app.repositories.country_packs import (
    WorkspaceCountryPackRepository as WorkspaceCountryPackRepository,
)
from app.repositories.courier_dispatch import CourierDispatchRepository as CourierDispatchRepository
from app.repositories.credit import CreditHoldRepository as CreditHoldRepository
from app.repositories.credit import ExposureRepository as ExposureRepository
from app.repositories.credit import PartyCreditLimitRepository as PartyCreditLimitRepository
from app.repositories.customs import (
    CustomsChecklistFindingRepository as CustomsChecklistFindingRepository,
)
from app.repositories.customs import CustomsChecklistRepository as CustomsChecklistRepository
from app.repositories.customs import (
    CustomsDeclarationEventRepository as CustomsDeclarationEventRepository,
)
from app.repositories.customs import (
    CustomsDeclarationLineRepository as CustomsDeclarationLineRepository,
)
from app.repositories.customs import CustomsDeclarationRepository as CustomsDeclarationRepository
from app.repositories.customs import CustomsJobChargeRepository as CustomsJobChargeRepository
from app.repositories.customs import CustomsJobRepository as CustomsJobRepository
from app.repositories.customs import CustomsLookupRepository as CustomsLookupRepository
from app.repositories.dashboard import (
    DashboardDefinitionRepository as DashboardDefinitionRepository,
)
from app.repositories.dashboard import DashboardRepository as DashboardRepository
from app.repositories.dashboard import OwnerProfitRepository as OwnerProfitRepository
from app.repositories.data_rights import DataRightsRepositories as DataRightsRepositories
from app.repositories.deadline_calendar import (
    DeadlineCalendarRepository as DeadlineCalendarRepository,
)
from app.repositories.desk import DeskRepositories as DeskRepositories
from app.repositories.dg_declaration import DgDeclarationRepository as DgDeclarationRepository
from app.repositories.document import DocumentRepositories as DocumentRepositories
from app.repositories.document import DocumentRepository as DocumentRepository
from app.repositories.document_records import (
    DocumentDataOverrideRepository as DocumentDataOverrideRepository,
)
from app.repositories.document_records import DocumentRecordRepository as DocumentRecordRepository
from app.repositories.document_set import DocumentSetRepository as DocumentSetRepository
from app.repositories.drive import DriveRepositories as DriveRepositories
from app.repositories.e_invoicing import (
    EntityEInvoiceScopeRepository as EntityEInvoiceScopeRepository,
)
from app.repositories.entity import IntercompanyRepository as IntercompanyRepository
from app.repositories.entity import LegalEntityRepository as LegalEntityRepository
from app.repositories.entity import LocationRepository as LocationRepository
from app.repositories.entity import MembershipEntityRepository as MembershipEntityRepository
from app.repositories.export import ExportRepository as ExportRepository
from app.repositories.export_control_decisions import (
    ExportControlDecisionRepository as ExportControlDecisionRepository,
)
from app.repositories.export_control_decisions import ExportControlLookups as ExportControlLookups
from app.repositories.export_controls import (
    EndUserStatementRepository as EndUserStatementRepository,
)
from app.repositories.export_controls import (
    ExportControlClassificationRepository as ExportControlClassificationRepository,
)
from app.repositories.export_controls import (
    ExportLicenceDrawdownRepository as ExportLicenceDrawdownRepository,
)
from app.repositories.export_controls import ExportLicenceRepository as ExportLicenceRepository
from app.repositories.external_user import (
    ExternalAccessGrantRepository as ExternalAccessGrantRepository,
)
from app.repositories.external_user import ExternalLookups as ExternalLookups
from app.repositories.external_user import ExternalUserRepository as ExternalUserRepository
from app.repositories.extraction import ExtractionRepositories as ExtractionRepositories
from app.repositories.extraction import ExtractionRunRepository as _ExtractionRuns  # noqa: F401
from app.repositories.extraction import workflow_scope as workflow_scope
from app.repositories.follow_up import FollowUpRepositories as FollowUpRepositories
from app.repositories.fx_contract import FxContractRepository as FxContractRepository
from app.repositories.gov_file import GovFileRepository as GovFileRepository
from app.repositories.identity import AuthIdentityRepository as AuthIdentityRepository
from app.repositories.identity import TenantRepository as TenantRepository
from app.repositories.identity import UserRepository as UserRepository
from app.repositories.imports import ImportRepository as ImportRepository
from app.repositories.imports import ImportRowRepository as ImportRowRepository
from app.repositories.imports import ImportedRecordRepository as ImportedRecordRepository
from app.repositories.imports import MasterDataLookupRepository as MasterDataLookupRepository
from app.repositories.imports import OpeningLookupRepository as OpeningLookupRepository
from app.repositories.inland_trip import InlandTripRepository as InlandTripRepository
from app.repositories.insurance import InsurancePolicyRepository as InsurancePolicyRepository
from app.repositories.insurance_declaration import (
    InsuranceDeclarationRepository as InsuranceDeclarationRepository,
)
from app.repositories.intake import IntakeLookupRepository as IntakeLookupRepository
from app.repositories.integration import (
    IntegrationConnectionRepository as IntegrationConnectionRepository,
)
from app.repositories.invitation import InvitationRepository as InvitationRepository
from app.repositories.job_work import JobWorkRepository as JobWorkRepository
from app.repositories.lc_presentation_received import (
    LCPresentationReceivedRepository as LCPresentationReceivedRepository,
)
from app.repositories.lc_terms_sheet import LcTermsLookupRepository as LcTermsLookupRepository
from app.repositories.lc_terms_sheet import LcTermsSheetRepository as LcTermsSheetRepository
from app.repositories.lead_source import LeadSourceRepository as LeadSourceRepository
from app.repositories.legalisation import LegalisationRepository as LegalisationRepository
from app.repositories.letter_of_credit import LCAmendmentRepository as LCAmendmentRepository
from app.repositories.letter_of_credit import LCConditionRepository as LCConditionRepository
from app.repositories.letter_of_credit import LCLinkRepository as LCLinkRepository
from app.repositories.letter_of_credit import (
    LCRequiredDocumentRepository as LCRequiredDocumentRepository,
)
from app.repositories.letter_of_credit import LCScrutinyRepository as LCScrutinyRepository
from app.repositories.letter_of_credit import LCTradeRepository as LCTradeRepository
from app.repositories.letter_of_credit import LetterOfCreditRepository as LetterOfCreditRepository
from app.repositories.margin import MarginRepository as MarginRepository
from app.repositories.master_list import MasterListRepository as MasterListRepository
from app.repositories.master_list import StandardCodeRepository as StandardCodeRepository
from app.repositories.membership import MembershipRepository as MembershipRepository
from app.repositories.memory import MemoryItemRepository as MemoryItemRepository
from app.repositories.message import MessageAttachmentRepository as MessageAttachmentRepository
from app.repositories.message import MessageRepository as MessageRepository
from app.repositories.message import MessageThreadRepository as MessageThreadRepository
from app.repositories.messaging import MergeRepository as MergeRepository
from app.repositories.messaging import MessageTemplateRepository as MessageTemplateRepository
from app.repositories.messaging import OutboundMessageRepository as OutboundMessageRepository
from app.repositories.money import OutgoingPaymentRepository as OutgoingPaymentRepository
from app.repositories.money import StatementRepository as StatementRepository
from app.repositories.notification import (
    NotificationPreferenceRepository as NotificationPreferenceRepository,
)
from app.repositories.notification import NotificationRepository as NotificationRepository
from app.repositories.numbering import NumberingRepository as NumberingRepository
from app.repositories.onboarding import GettingStartedRepository as GettingStartedRepository
from app.repositories.onboarding import OnboardingRepository as OnboardingRepository
from app.repositories.onboarding_import import OnboardingRepositories as OnboardingRepositories
from app.repositories.operations import OperationsRepository as OperationsRepository
from app.repositories.orders import OrderLookupRepository as OrderLookupRepository
from app.repositories.orders import PurchaseOrderLineRepository as PurchaseOrderLineRepository
from app.repositories.orders import PurchaseOrderRepository as PurchaseOrderRepository
from app.repositories.orders import QuotationLineRepository as QuotationLineRepository
from app.repositories.orders import QuotationRepository as QuotationRepository
from app.repositories.orders import RequirementLineRepository as RequirementLineRepository
from app.repositories.orders import RequirementRepository as RequirementRepository
from app.repositories.orders import SalesOrderLineRepository as SalesOrderLineRepository
from app.repositories.orders import SalesOrderRepository as SalesOrderRepository
from app.repositories.origin import OriginWorksheetRepository as OriginWorksheetRepository
from app.repositories.origin_certificate import (
    OriginCertificateLineRepository as OriginCertificateLineRepository,
)
from app.repositories.origin_certificate import OriginCertificateLookups as OriginCertificateLookups
from app.repositories.origin_certificate import (
    OriginCertificateRepository as OriginCertificateRepository,
)
from app.repositories.party import ContactRepository as ContactRepository
from app.repositories.party import PartyAddressRepository as PartyAddressRepository
from app.repositories.party import PartyRepository as PartyRepository
from app.repositories.party_bank import PartyBankAccountRepository as PartyBankAccountRepository
from app.repositories.party_document_requirement import (
    PartyDocumentRequirementRepository as PartyDocumentRequirementRepository,
)
from app.repositories.party_kyc import PartyKycRepository as PartyKycRepository
from app.repositories.party_merge import PartyMergeRepository as PartyMergeRepository
from app.repositories.party_summary import PartySummaryRepository as PartySummaryRepository
from app.repositories.payments import FxRateRepository as FxRateRepository
from app.repositories.payments import IncentiveRepository as _Incentives  # noqa: F401
from app.repositories.payments import InvoiceRepository as InvoiceRepository
from app.repositories.payments import PaymentLookups as PaymentLookups
from app.repositories.payments import PaymentRepositories as PaymentRepositories
from app.repositories.payments import ShippingBillLookupRepository as ShippingBillLookupRepository
from app.repositories.platform_access import ApiKeyRepository as ApiKeyRepository
from app.repositories.platform_access import ApiKeyRequestRepository as ApiKeyRequestRepository
from app.repositories.platform_access import CustomRoleRepository as CustomRoleRepository
from app.repositories.platform_access import WebhookDeliveryRepository as WebhookDeliveryRepository
from app.repositories.platform_access import (
    WebhookSubscriptionRepository as WebhookSubscriptionRepository,
)
from app.repositories.playbook import PlaybookRepository as PlaybookRepository
from app.repositories.price_history import PriceHistoryRepository as PriceHistoryRepository
from app.repositories.price_list import PriceListRepository as PriceListRepository
from app.repositories.product import ProductDGRepository as ProductDGRepository
from app.repositories.product import ProductRepository as ProductRepository
from app.repositories.product_catalog import (
    CatalogReferenceRepository as CatalogReferenceRepository,
)
from app.repositories.product_catalog import (
    ProductClassificationRepository as ProductClassificationRepository,
)
from app.repositories.product_catalog import ProductPackingRepository as ProductPackingRepository
from app.repositories.product_catalog import ProductUnitRepository as ProductUnitRepository
from app.repositories.purser import PurserStoreRepositories as PurserStoreRepositories
from app.repositories.purser import purser_store_repositories as purser_store_repositories
from app.repositories.push_subscription import (
    PushSubscriptionRepository as PushSubscriptionRepository,
)
from app.repositories.quality import QualityLookups as QualityLookups
from app.repositories.quality import QualityRepositories as QualityRepositories
from app.repositories.realisation_request import (
    RealisationRequestRepository as RealisationRequestRepository,
)
from app.repositories.records import CommentRepository as CommentRepository
from app.repositories.records import FileLinkRepository as FileLinkRepository
from app.repositories.records import InteractionRepository as InteractionRepository
from app.repositories.records import MemberDirectory as MemberDirectory
from app.repositories.records import MemberDirectory as _AccessMemberDirectory  # noqa: F401
from app.repositories.records import TaskRecordRepository as TaskRecordRepository
from app.repositories.reference import ContainerTypeRepository as ContainerTypeRepository
from app.repositories.reference import CountryRepository as CountryRepository
from app.repositories.reference import CurrencyRepository as CurrencyRepository
from app.repositories.reference import HsRepository as HsRepository
from app.repositories.reference import ImdgClassRepository as ImdgClassRepository
from app.repositories.reference import IncotermRepository as IncotermRepository
from app.repositories.reference import PackageTypeRepository as PackageTypeRepository
from app.repositories.reference import PortRepository as PortRepository
from app.repositories.reference import TariffRepository as TariffRepository
from app.repositories.reference import UnitRepository as UnitRepository
from app.repositories.reliability import IdempotencyRepository as IdempotencyRepository
from app.repositories.reliability import OutboxRepository as OutboxRepository
from app.repositories.reliability import TimerRepository as TimerRepository
from app.repositories.relief import ReliefRepository as ReliefRepository
from app.repositories.report_question import (
    ReportQuestionRunRepository as ReportQuestionRunRepository,
)
from app.repositories.report_schedule import ReportScheduleRepository as ReportScheduleRepository
from app.repositories.reports import ReportRepository as ReportRepository
from app.repositories.rule_pack import DocRequirementRuleRepository as DocRequirementRuleRepository
from app.repositories.rule_pack import DocumentDependencyRepository as DocumentDependencyRepository
from app.repositories.rule_pack import RulePackRepository as RulePackRepository
from app.repositories.rule_pack import RulePackVersionRepository as RulePackVersionRepository
from app.repositories.rule_pack import RuleSuggestionRepository as RuleSuggestionRepository
from app.repositories.sales import SalesQueryRepository as SalesQueryRepository
from app.repositories.sales import SalesRepositories as SalesRepositories
from app.repositories.samples import SampleLineRepository as SampleLineRepository
from app.repositories.samples import SampleLookupRepository as SampleLookupRepository
from app.repositories.samples import SampleRepository as SampleRepository
from app.repositories.scrip import ScripRepository as ScripRepository
from app.repositories.shadow import ShadowRepositories as ShadowRepositories
from app.repositories.share_link import ShareLinkRepository as ShareLinkRepository
from app.repositories.shipment import ShipmentRepositories as ShipmentRepositories
from app.repositories.shipment import ShipmentRepository as ShipmentRepository
from app.repositories.shipment_costs import ShipmentCostsRepository as ShipmentCostsRepository
from app.repositories.shipment_requirement import (
    ShipmentDocRequirementRepository as ShipmentDocRequirementRepository,
)
from app.repositories.shipment_summary import ShipmentSummaryRepository as ShipmentSummaryRepository
from app.repositories.si_draft import SiDraftRepository as SiDraftRepository
from app.repositories.signing_certificate import SignedVersionRepository as SignedVersionRepository
from app.repositories.signing_certificate import (
    SigningCertificateRepository as SigningCertificateRepository,
)
from app.repositories.subjects import SubjectRepository as SubjectRepository
from app.repositories.supplier_rfq import SupplierRfqRepository as SupplierRfqRepository
from app.repositories.support_request import SupportRequestRepository as SupportRequestRepository
from app.repositories.tally import TallyRepositories as TallyRepositories
from app.repositories.tariff_codes import TariffCodeRepository as TariffCodeRepository
from app.repositories.template_buyer_variant import (
    TemplateBuyerVariantRepository as TemplateBuyerVariantRepository,
)
from app.repositories.tracking_unit import TrackingUnit as TrackingUnit
from app.repositories.trade_return import TradeReturnRepository as TradeReturnRepository
from app.repositories.unit_of_work import UnitOfWork as UnitOfWork
from app.repositories.usage_limits import UsageLimitRepository as UsageLimitRepository
from app.repositories.view import SavedViewRepository as SavedViewRepository
from app.repositories.view import ViewPreferenceRepository as ViewPreferenceRepository
from app.rules.origin.loader import AgreementCatalog as AgreementCatalog
from app.rules.origin.loader import production_agreements as production_agreements
from app.schemas.auth import CurrentUser as CurrentUser
from app.schemas.workspace_create import SignedInUser as SignedInUser
from app.services.access_request_service import AccessRequestService as AccessRequestService
from app.services.access_service import AccessService as AccessService
from app.services.accounting.service import AccountingOAuthCallback as AccountingOAuthCallback
from app.services.accounting.service import AccountingService as AccountingService
from app.services.accounting.service import OAuthFor as OAuthFor
from app.services.accounting.service import ProviderFor as ProviderFor
from app.services.activity_service import ActivityService as ActivityService
from app.services.advance_service import AdvanceService as AdvanceService
from app.services.ageing_report_service import AgeingReportService as AgeingReportService
from app.services.ai_credit_account_service import CreditAccountService as CreditAccountService
from app.services.ai_draft_service import AIDraftService as AIDraftService
from app.services.ai_feature_service import AIFeatureGate as AIFeatureGate
from app.services.ai_feature_service import AIFeatureService as AIFeatureService
from app.services.ai_run_query_service import AIRunQueryService as AIRunQueryService
from app.services.ai_run_service import AIRunService as AIRunService
from app.services.ai_settings_service import AISettingsService as AISettingsService
from app.services.ai_suggestion_service import AISuggestionService as AISuggestionService
from app.services.ai_usage_service import AIUsageService as AIUsageService
from app.services.ai_usage_service import UsageMeter as UsageMeter
from app.services.alerts.feed import AlertFeedService as AlertFeedService
from app.services.api_key_auth import ApiKeyAuthenticator as ApiKeyAuthenticator
from app.services.api_key_auth import KeyRequest as KeyRequest
from app.services.api_key_auth import RateSettings as RateSettings
from app.services.api_key_auth import is_api_key as is_api_key
from app.services.api_key_service import ApiKeyService as ApiKeyService
from app.services.approval_service import ApprovalApplier as ApprovalApplier
from app.services.approval_service import ApprovalService as ApprovalService
from app.services.approval_service import ApprovalSettings as ApprovalSettings
from app.services.auth_service import AuthService as AuthService
from app.services.automation_readiness_service import (
    AutomationReadinessService as AutomationReadinessService,
)
from app.services.automation_service import AutomationService as AutomationService
from app.services.bank_account_service import ApprovalSettler as ApprovalSettler
from app.services.bank_account_service import BankAccountService as BankAccountService
from app.services.bank_account_service import BankSettings as BankSettings
from app.services.bank_facility_service import BankFacilityRepositories as BankFacilityRepositories
from app.services.bank_facility_service import BankFacilityService as BankFacilityService
from app.services.bank_guarantee_service import (
    BankGuaranteeRepositories as BankGuaranteeRepositories,
)
from app.services.bank_guarantee_service import BankGuaranteeService as BankGuaranteeService
from app.services.bank_submission_service import BankSubmissionService as BankSubmissionService
from app.services.bom_service import BomService as BomService
from app.services.buyer_po_service import BuyerPoGate as BuyerPoGate
from app.services.buyer_po_service import BuyerPoRepositories as BuyerPoRepositories
from app.services.buyer_po_service import BuyerPoService as BuyerPoService
from app.services.buyer_po_service import RulePackDocuments as RulePackDocuments
from app.services.case_service import CaseRepositories as CaseRepositories
from app.services.case_service import CaseService as CaseService
from app.services.case_service import CaseSettingsService as CaseSettingsService
from app.services.certificate_service import CertificateService as CertificateService
from app.services.check_service import CheckService as CheckService
from app.services.check_workflow_service import CheckWorkflowService as CheckWorkflowService
from app.services.claim_service import ClaimRepositories as ClaimRepositories
from app.services.claim_service import ClaimService as ClaimService
from app.services.collections_service import CollectionsService as CollectionsService
from app.services.comment_service import CommentService as CommentService
from app.services.commission_agreement_service import (
    CommissionAgreementService as CommissionAgreementService,
)
from app.services.commission_agreement_service import (
    CommissionRepositories as CommissionRepositories,
)
from app.services.company_service import BrandSettings as BrandSettings
from app.services.company_service import CompanyService as CompanyService
from app.services.compliance_calendar_service import (
    ComplianceCalendarService as ComplianceCalendarService,
)
from app.services.component_demand.service import ComponentDemandService as ComponentDemandService
from app.services.compose.loader import SnapshotLoader as SnapshotLoader
from app.services.compose_service import ComposeService as ComposeService
from app.services.compose_service import ComposeSettings as ComposeSettings
from app.services.consistency_service import ConsistencyService as ConsistencyService
from app.services.cost_sheet_service import CostSheetService as CostSheetService
from app.services.country_pack_service import CountryPackService as CountryPackService
from app.services.courier_dispatch_service import (
    CourierDispatchRepositories as CourierDispatchRepositories,
)
from app.services.courier_dispatch_service import CourierDispatchService as CourierDispatchService
from app.services.credit_service import CreditService as CreditService
from app.services.custom_role_service import CustomRoleService as CustomRoleService
from app.services.customs_checklist_check_service import (
    CustomsChecklistCheckService as CustomsChecklistCheckService,
)
from app.services.customs_correction_note_service import (
    CustomsCorrectionNoteService as CustomsCorrectionNoteService,
)
from app.services.customs_declaration_service import (
    CustomsDeclarationService as CustomsDeclarationService,
)
from app.services.customs_job_service import CustomsJobService as CustomsJobService
from app.services.customs_shipping_bills import CustomsShippingBills as CustomsShippingBills
from app.services.dashboard_service import DashboardService as DashboardService
from app.services.data_rights_service import DataRightsService as DataRightsService
from app.services.data_rights_service import data_rights_settings as data_rights_settings
from app.services.deadline_calendar_service import (
    DeadlineCalendarService as DeadlineCalendarService,
)
from app.services.desk_case_service import DeskCaseService as DeskCaseService
from app.services.desk_overview_service import DeskOverviewService as DeskOverviewService
from app.services.dev_workspace_service import DevWorkspaceService as DevWorkspaceService
from app.services.dev_workspace_service import dev_workspaces_enabled as dev_workspaces_enabled
from app.services.dg_declaration_service import DgDeclarationService as DgDeclarationService
from app.services.document_editor_service import DocumentEditorService as DocumentEditorService
from app.services.document_field_service import DocumentFieldService as DocumentFieldService
from app.services.document_record_service import DocumentRecordService as DocumentRecordService
from app.services.document_reissue_service import DocumentReissueService as DocumentReissueService
from app.services.document_service import DocumentService as DocumentService
from app.services.document_service import DocumentSettings as DocumentSettings
from app.services.document_set_service import DocumentSetRepositories as DocumentSetRepositories
from app.services.document_set_service import DocumentSetService as DocumentSetService
from app.services.document_template_service import (
    DocumentTemplateService as DocumentTemplateService,
)
from app.services.drive_service import DriveService as DriveService
from app.services.drive_service import DriveSettings as DriveSettings
from app.services.e_invoicing_service import EInvoicingService as EInvoicingService
from app.services.entity_service import EntityService as EntityService
from app.services.exception_planner_service import (
    ExceptionPlannerService as ExceptionPlannerService,
)
from app.services.export_controls.classification_service import (
    ExportControlClassificationService as ExportControlClassificationService,
)
from app.services.export_controls.confirm_guard import (
    ExportControlConfirmGuard as ExportControlConfirmGuard,
)
from app.services.export_controls.decision_service import (
    ExportControlDecisionService as ExportControlDecisionService,
)
from app.services.export_controls.decision_service import (
    ExportControlRepositories as ExportControlRepositories,
)
from app.services.export_controls.licence_service import (
    ExportLicenceRepositories as ExportLicenceRepositories,
)
from app.services.export_controls.licence_service import (
    ExportLicenceService as ExportLicenceService,
)
from app.services.export_controls.manual_drawdowns import (
    ManualDrawdownRepositories as ManualDrawdownRepositories,
)
from app.services.export_controls.manual_drawdowns import (
    ManualDrawdownService as ManualDrawdownService,
)
from app.services.export_service import ExportService as ExportService
from app.services.export_service import export_settings as export_settings
from app.services.external_user_service import ExternalUserRepositories as ExternalUserRepositories
from app.services.external_user_service import ExternalUserService as ExternalUserService
from app.services.extraction_service import ExtractionService as ExtractionService
from app.services.file_service import FileService as FileService
from app.services.follow_up_service import FollowUpService as FollowUpService
from app.services.follow_up_service import FollowUpServiceSettings as FollowUpServiceSettings
from app.services.followups.memory import ConfirmedMemoryFacts as ConfirmedMemoryFacts
from app.services.followups.memory import MemoryFactsSource as MemoryFactsSource
from app.services.freight_quote_service import FreightQuoteService as FreightQuoteService
from app.services.freight_quote_service import MessageTextSource as MessageTextSource
from app.services.fx_contract_service import FxContractRepositories as FxContractRepositories
from app.services.fx_contract_service import FxContractService as FxContractService
from app.services.goods_receipt_service import GoodsReceiptService as GoodsReceiptService
from app.services.gov_files.inputs import InputAssembler as InputAssembler
from app.services.gov_files.service import GovFileService as GovFileService
from app.services.health_service import HealthService as HealthService
from app.services.holiday_override_service import HolidayOverrideService as HolidayOverrideService
from app.services.idempotency_service import IdempotencyService as IdempotencyService
from app.services.import_lc_service import ImportLCService as ImportLCService
from app.services.import_lc_service import LCApplicationApplier as LCApplicationApplier
from app.services.import_service import ColumnMapper as ColumnMapper
from app.services.import_service import ImportService as ImportService
from app.services.import_service import NoColumnMapper as NoColumnMapper
from app.services.import_service import ReaderColumnMapper as ReaderColumnMapper
from app.services.imports.opening.kit import OpeningKit as OpeningKit
from app.services.imports.opening.kit import workspace_facts as workspace_facts
from app.services.imports.opening.refs import WorkspaceFacts as WorkspaceFacts
from app.services.inbox_actions_service import InboxActionsService as InboxActionsService
from app.services.inbox_ai_service import InboxAIService as InboxAIService
from app.services.inbox_service import InboxService as InboxService
from app.services.incentive_service import IncentiveService as IncentiveService
from app.services.inland_trip_service import InlandTripService as InlandTripService
from app.services.inspection_service import InspectionService as InspectionService
from app.services.insurance_declaration_service import (
    DeclarationRepositories as DeclarationRepositories,
)
from app.services.insurance_declaration_service import (
    InsuranceDeclarationService as InsuranceDeclarationService,
)
from app.services.insurance_policy_service import InsurancePolicyService as InsurancePolicyService
from app.services.insurance_policy_service import InsuranceRepositories as InsuranceRepositories
from app.services.integration_service import IntegrationService as IntegrationService
from app.services.interaction_service import InteractionService as InteractionService
from app.services.invitation_preview_service import (
    InvitationPreviewService as InvitationPreviewService,
)
from app.services.invoice_lifecycle_service import (
    InvoiceLifecycleService as InvoiceLifecycleService,
)
from app.services.invoice_tax.service import InvoiceTaxService as InvoiceTaxService
from app.services.job_work_service import JobWorkRepositories as JobWorkRepositories
from app.services.job_work_service import JobWorkService as JobWorkService
from app.services.lc_presentation_received_service import (
    LCDiscrepancyAcceptanceApplier as LCDiscrepancyAcceptanceApplier,
)
from app.services.lc_presentation_received_service import (
    LCPresentationReceivedService as LCPresentationReceivedService,
)
from app.services.lc_read_service import LcReadService as LcReadService
from app.services.lc_terms_check import TermsSheetChecker as TermsSheetChecker
from app.services.lc_terms_sheet_service import LcTermsRepositories as LcTermsRepositories
from app.services.lc_terms_sheet_service import LcTermsSheetService as LcTermsSheetService
from app.services.lead_intake_service import LeadEnquiries as LeadEnquiries
from app.services.lead_intake_service import LeadIntakeService as LeadIntakeService
from app.services.lead_source_service import LeadSourceService as LeadSourceService
from app.services.legalisation_service import LegalisationRepositories as LegalisationRepositories
from app.services.legalisation_service import LegalisationService as LegalisationService
from app.services.letter_of_credit_service import CoordinatorShipmentLC as CoordinatorShipmentLC
from app.services.letter_of_credit_service import LetterOfCreditService as LetterOfCreditService
from app.services.licence_service import LicenceRepositories as LicenceRepositories
from app.services.licence_service import LicenceService as LicenceService
from app.services.load_plan_service import LoadPlanService as LoadPlanService
from app.services.location_service import LocationService as LocationService
from app.services.margin_service import MarginService as MarginService
from app.services.master_list_service import MasterListService as MasterListService
from app.services.memory_index import MemoryIndex as MemoryIndex
from app.services.memory_service import MemoryService as MemoryService
from app.services.message_service import MessageService as MessageService
from app.services.message_template_service import MessageTemplateService as MessageTemplateService
from app.services.nav_count_service import NavCountService as NavCountService
from app.services.next_steps_service import NextStepsService as NextStepsService
from app.services.notification_service import NotificationService as NotificationService
from app.services.numbering_service import NumberingService as NumberingService
from app.services.onboarding.templates import TemplateCandidateService as TemplateCandidateService
from app.services.onboarding_import_service import (
    OnboardingImportService as OnboardingImportService,
)
from app.services.onboarding_import_service import OnboardingLimits as OnboardingLimits
from app.services.onboarding_review_service import (
    OnboardingReviewService as OnboardingReviewService,
)
from app.services.onboarding_review_service import ReviewCreators as ReviewCreators
from app.services.onboarding_service import GettingStartedService as GettingStartedService
from app.services.onboarding_service import OnboardingService as OnboardingService
from app.services.operations_service import OperationsService as OperationsService
from app.services.order_support import Actor as Actor
from app.services.order_support import OrderRepositories as OrderRepositories
from app.services.origin_certificate_service import (
    OriginCertificateRepositories as OriginCertificateRepositories,
)
from app.services.origin_certificate_service import (
    OriginCertificateService as OriginCertificateService,
)
from app.services.origin_service import OriginRepositories as OriginRepositories
from app.services.origin_service import OriginWorksheetService as OriginWorksheetService
from app.services.outgoing_payment_service import OutgoingPaymentService as OutgoingPaymentService
from app.services.owner_dashboard_service import OwnerDashboardService as OwnerDashboardService
from app.services.owner_profit_service import OwnerProfitService as OwnerProfitService
from app.services.packing_list_service import PackingListService as PackingListService
from app.services.party_document_requirement_service import (
    PartyDocumentRequirementService as PartyDocumentRequirementService,
)
from app.services.party_kyc_service import PartyKycService as PartyKycService
from app.services.party_merge_service import PartyMergeService as PartyMergeService
from app.services.party_service import PartyService as PartyService
from app.services.party_summary_service import PartySummaryService as PartySummaryService
from app.services.payee_checks import BankVerificationApplier as BankVerificationApplier
from app.services.payment_advice_service import PaymentAdviceService as PaymentAdviceService
from app.services.payment_service import PaymentService as PaymentService
from app.services.payment_term_service import PaymentTermService as PaymentTermService
from app.services.payments.shipping_bills import ShippingBillDirectory as ShippingBillDirectory
from app.services.payments_support import ShipmentSignals as ShipmentSignals
from app.services.pipeline_service import PipelineService as PipelineService
from app.services.playbook_service import PlaybookService as PlaybookService
from app.services.portal_session_service import PortalSessionService as PortalSessionService
from app.services.portal_session_service import not_invited as not_invited
from app.services.price_history_service import PriceHistoryService as PriceHistoryService
from app.services.price_list_service import PriceListService as PriceListService
from app.services.product_catalog_service import CatalogRepositories as CatalogRepositories
from app.services.product_catalog_service import ProductCatalogService as ProductCatalogService
from app.services.product_certificate_service import (
    ProductCertificateService as ProductCertificateService,
)
from app.services.product_index_service import ProductIndexService as ProductIndexService
from app.services.product_records import ProductRecords as ProductRecords
from app.services.product_service import ProductService as ProductService
from app.services.product_spec_service import ProductSpecService as ProductSpecService
from app.services.product_supplier_service import ProductSupplierService as ProductSupplierService
from app.services.profile_service import ProfileService as ProfileService
from app.services.profile_service import ProfileSettings as ProfileSettings
from app.services.purchase_order_service import PurchaseOrderService as PurchaseOrderService
from app.services.purser.sources import ModuleSources as ModuleSources
from app.services.purser_service import PurserService as PurserService
from app.services.purser_service import PurserSettings as PurserSettings
from app.services.push_service import PushService as PushService
from app.services.quotation_service import QuotationService as QuotationService
from app.services.realisation_request_service import (
    RealisationRequestRepositories as RealisationRequestRepositories,
)
from app.services.realisation_request_service import (
    RealisationRequestService as RealisationRequestService,
)
from app.services.realisation_service import RealisationService as RealisationService
from app.services.realised_fx_service import RealisedFxCalculator as RealisedFxCalculator
from app.services.realised_fx_service import RealisedFxService as RealisedFxService
from app.services.receivables_service import ReceivablesService as ReceivablesService
from app.services.record_changes import RecordChangeApplier as RecordChangeApplier
from app.services.record_changes import ShipmentRecordChanges as ShipmentRecordChanges
from app.services.recovery_wording import ReaderRecoveryWriter as ReaderRecoveryWriter
from app.services.recovery_wording import RecoveryWriter as RecoveryWriter
from app.services.recovery_wording import TemplateRecoveryWriter as TemplateRecoveryWriter
from app.services.reference_service import ReferenceRepositories as ReferenceRepositories
from app.services.reference_service import ReferenceService as ReferenceService
from app.services.relief_ledger import AuthorisationLedger as AuthorisationLedger
from app.services.remittance_service import RemittanceService as RemittanceService
from app.services.report_question_service import ReportQuestionService as ReportQuestionService
from app.services.report_schedule_service import (
    ReportScheduleApprovalApplier as ReportScheduleApprovalApplier,
)
from app.services.report_schedule_service import ReportScheduleService as ReportScheduleService
from app.services.report_schedule_service import ScheduleRepositories as ScheduleRepositories
from app.services.report_service import ReportService as ReportService
from app.services.report_summary_service import ReportSummaryService as ReportSummaryService
from app.services.requirement_analysis_service import (
    RequirementAnalysisService as RequirementAnalysisService,
)
from app.services.requirement_service import RequirementService as RequirementService
from app.services.residency_service import ResidencyService as ResidencyService
from app.services.return_service import ReturnRepositories as ReturnRepositories
from app.services.return_service import ReturnService as ReturnService
from app.services.rule_pack_service import RulePackService as RulePackService
from app.services.rule_suggestion_applier import RuleSuggestionApplier as RuleSuggestionApplier
from app.services.sales_order_service import SalesOrderService as SalesOrderService
from app.services.sample_service import SampleRepositories as SampleRepositories
from app.services.sample_service import SampleService as SampleService
from app.services.screening.confirm_guard import SanctionsConfirmGuard as SanctionsConfirmGuard
from app.services.screening.service import PartyScreeningRepositories as PartyScreeningRepositories
from app.services.screening.service import PartyScreeningService as PartyScreeningService
from app.services.screening_service import ScreeningService as ScreeningService
from app.services.scrip_service import ScripRepositories as ScripRepositories
from app.services.scrip_service import ScripService as ScripService
from app.services.search_service import SearchService as SearchService
from app.services.shadow.accuracy import AccuracyService as AccuracyService
from app.services.share_link_service import ShareLinkService as ShareLinkService
from app.services.shipment_check_service import ShipmentCheckService as ShipmentCheckService
from app.services.shipment_costs_service import ShipmentCostsService as ShipmentCostsService
from app.services.shipment_duplicate_service import (
    ShipmentDuplicateService as ShipmentDuplicateService,
)
from app.services.shipment_order_service import ShipmentFromOrderService as ShipmentFromOrderService
from app.services.shipment_service import ShipmentService as ShipmentService
from app.services.shipment_split_service import ShipmentSplitService as ShipmentSplitService
from app.services.shipment_summary_service import ShipmentSummaryService as ShipmentSummaryService
from app.services.shipments.coordinator import ShipmentCoordinator as ShipmentCoordinator
from app.services.shipments.signals import TrackSignals as TrackSignals
from app.services.shipping_instructions_service import (
    ShippingInstructionsService as ShippingInstructionsService,
)
from app.services.si_draft_service import SiDraftService as SiDraftService
from app.services.signing_service import SigningRepositories as SigningRepositories
from app.services.signing_service import SigningService as SigningService
from app.services.skill_service import SkillService as SkillService
from app.services.statement_service import StatementService as StatementService
from app.services.stock_service import JobWorkStock as JobWorkStock
from app.services.stock_service import PurchasingSettingsService as PurchasingSettingsService
from app.services.stock_service import StockService as StockService
from app.services.stream_service import StreamService as StreamService
from app.services.stream_service import StreamSettings as StreamSettings
from app.services.subject_access import SubjectAccess as SubjectAccess
from app.services.supplier_coa_service import SupplierCoaService as SupplierCoaService
from app.services.supplier_rfq_service import SupplierRfqRepositories as SupplierRfqRepositories
from app.services.supplier_rfq_service import SupplierRfqService as SupplierRfqService
from app.services.support_request_service import SupportRequestService as SupportRequestService
from app.services.tally.bridge import BridgeAuthenticator as BridgeAuthenticator
from app.services.tally.bridge import BridgeIdentity as BridgeIdentity
from app.services.tally.bridge import BridgeSettings as BridgeSettings
from app.services.tally.bridge import TallyBridgeService as TallyBridgeService
from app.services.tally.service import TallyService as TallyService
from app.services.task_service import TaskService as TaskService
from app.services.template_buyer_variant_service import (
    TemplateBuyerVariantService as TemplateBuyerVariantService,
)
from app.services.tenant_service import TenantService as TenantService
from app.services.tracking_service import TrackingService as TrackingService
from app.services.tracking_sync_service import TrackingSyncService as TrackingSyncService
from app.services.tracking_wiring import build_tracking_service as build_tracking_service
from app.services.tracking_wiring import tracking_settings as tracking_settings
from app.services.transport_document_service import (
    TransportDocumentService as TransportDocumentService,
)
from app.services.vendor_bill_service import VendorBillService as VendorBillService
from app.services.vgm_service import VgmService as VgmService
from app.services.view_service import ViewService as ViewService
from app.services.webhook_service import WebhookService as WebhookService
from app.services.webhooks.service import WebhookService as OutboundWebhookService  # noqa: F401
from app.services.workspace_creation_service import (
    WorkspaceCreationService as WorkspaceCreationService,
)
from app.services.workspace_creation_service import resolve_signed_in_user as resolve_signed_in_user
from app.services.workspace_hold_service import WorkspaceHoldService as WorkspaceHoldService
from collections.abc import AsyncIterator as AsyncIterator
from collections.abc import Awaitable as Awaitable
from collections.abc import Callable as Callable
from contextlib import AbstractAsyncContextManager as AbstractAsyncContextManager
from datetime import timedelta as timedelta
from fastapi import Depends as Depends
from fastapi import Request as Request
from fastapi.security import HTTPAuthorizationCredentials as HTTPAuthorizationCredentials
from fastapi.security import HTTPBearer as HTTPBearer
from sqlalchemy import text as text
from sqlalchemy.ext.asyncio import AsyncSession as AsyncSession
from typing import Annotated as Annotated
import structlog as structlog
import uuid as uuid

from app.api.deps.base import (
    BRIDGE_DB as BRIDGE_DB,
    DB as DB,
    ENTITY_HEADER as ENTITY_HEADER,
    _InboxText as _InboxText,
    _actor as _actor,
    _amounts_visible as _amounts_visible,
    _api_key_principal as _api_key_principal,
    _bearer as _bearer,
    _bridge_bearer as _bridge_bearer,
    _catalog_repositories as _catalog_repositories,
    _entity_header as _entity_header,
    _memory_service as _memory_service,
    _opening_kit as _opening_kit,
    _order_repositories as _order_repositories,
    _payment_parts as _payment_parts,
    _ping_postgres as _ping_postgres,
    _ping_redis as _ping_redis,
    _product_records as _product_records,
    approval_settings as approval_settings,
    bank_account_service as bank_account_service,
    credit_service as credit_service,
    get_access_service as get_access_service,
    get_accuracy_service as get_accuracy_service,
    get_activity_service as get_activity_service,
    get_advance_service as get_advance_service,
    get_ageing_report_service as get_ageing_report_service,
    get_ai_feature_gate as get_ai_feature_gate,
    get_ai_feature_service as get_ai_feature_service,
    get_ai_router as get_ai_router,
    get_ai_usage_service as get_ai_usage_service,
    get_api_key_service as get_api_key_service,
    get_app_settings as get_app_settings,
    get_approval_service as get_approval_service,
    get_auth as get_auth,
    get_automation_service as get_automation_service,
    get_bank_account_service as get_bank_account_service,
    get_bank_submission_service as get_bank_submission_service,
    get_bridge_context as get_bridge_context,
    get_bridge_db as get_bridge_db,
    get_bridge_identity as get_bridge_identity,
    get_buyer_po_reader as get_buyer_po_reader,
    get_buyer_po_service as get_buyer_po_service,
    get_certificate_service as get_certificate_service,
    get_check_service as get_check_service,
    get_check_workflow_service as get_check_workflow_service,
    get_coa_reader as get_coa_reader,
    get_collections_service as get_collections_service,
    get_column_mapper as get_column_mapper,
    get_comment_service as get_comment_service,
    get_company_service as get_company_service,
    get_compose_assist as get_compose_assist,
    get_compose_repositories as get_compose_repositories,
    get_compose_service as get_compose_service,
    get_composio_client as get_composio_client,
    get_consistency_service as get_consistency_service,
    get_cost_sheet_service as get_cost_sheet_service,
    get_country_pack_service as get_country_pack_service,
    get_credit_service as get_credit_service,
    get_current_user as get_current_user,
    get_custom_role_service as get_custom_role_service,
    get_customs_declaration_service as get_customs_declaration_service,
    get_customs_job_service as get_customs_job_service,
    get_data_rights_service as get_data_rights_service,
    get_db as get_db,
    get_desk_case_service as get_desk_case_service,
    get_dev_workspace_service as get_dev_workspace_service,
    get_document_editor_service as get_document_editor_service,
    get_document_field_service as get_document_field_service,
    get_document_record_service as get_document_record_service,
    get_document_repositories as get_document_repositories,
    get_document_service as get_document_service,
    get_document_template_service as get_document_template_service,
    get_entity_service as get_entity_service,
    get_exception_planner_service as get_exception_planner_service,
    get_export_service as get_export_service,
    get_extraction_service as get_extraction_service,
    get_file_service as get_file_service,
    get_follow_up_service as get_follow_up_service,
    get_freight_quote_reader as get_freight_quote_reader,
    get_freight_quote_service as get_freight_quote_service,
    get_goods_receipt_service as get_goods_receipt_service,
    get_health_service as get_health_service,
    get_idempotency_service as get_idempotency_service,
    get_import_service as get_import_service,
    get_inbox_actions_service as get_inbox_actions_service,
    get_inbox_ai_service as get_inbox_ai_service,
    get_inbox_service as get_inbox_service,
    get_incentive_service as get_incentive_service,
    get_inspection_service as get_inspection_service,
    get_integration_service as get_integration_service,
    get_interaction_service as get_interaction_service,
    get_invoice_lifecycle_service as get_invoice_lifecycle_service,
    get_lc_terms_sheet_service as get_lc_terms_sheet_service,
    get_letter_of_credit_service as get_letter_of_credit_service,
    get_location_service as get_location_service,
    get_memory_facts as get_memory_facts,
    get_memory_index as get_memory_index,
    get_memory_service as get_memory_service,
    get_message_service as get_message_service,
    get_message_template_service as get_message_template_service,
    get_model_router as get_model_router,
    get_notification_service as get_notification_service,
    get_numbering_service as get_numbering_service,
    get_object_storage as get_object_storage,
    get_onboarding_service as get_onboarding_service,
    get_operations_service as get_operations_service,
    get_outbound_webhook_service as get_outbound_webhook_service,
    get_outgoing_payment_service as get_outgoing_payment_service,
    get_owner_dashboard_service as get_owner_dashboard_service,
    get_packing_list_reader as get_packing_list_reader,
    get_packing_list_service as get_packing_list_service,
    get_party_document_requirement_service as get_party_document_requirement_service,
    get_party_kyc_service as get_party_kyc_service,
    get_party_merge_service as get_party_merge_service,
    get_party_screening_service as get_party_screening_service,
    get_party_service as get_party_service,
    get_party_summary_service as get_party_summary_service,
    get_payment_advice_reader as get_payment_advice_reader,
    get_payment_advice_service as get_payment_advice_service,
    get_payment_service as get_payment_service,
    get_payment_term_service as get_payment_term_service,
    get_pdf as get_pdf,
    get_pipeline_service as get_pipeline_service,
    get_price_history_service as get_price_history_service,
    get_price_list_service as get_price_list_service,
    get_product_catalog_service as get_product_catalog_service,
    get_product_certificate_service as get_product_certificate_service,
    get_product_index as get_product_index,
    get_product_service as get_product_service,
    get_product_spec_service as get_product_spec_service,
    get_product_supplier_service as get_product_supplier_service,
    get_profile_service as get_profile_service,
    get_purchase_order_service as get_purchase_order_service,
    get_purchasing_settings_service as get_purchasing_settings_service,
    get_purser_service as get_purser_service,
    get_queue as get_queue,
    get_quotation_service as get_quotation_service,
    get_realisation_service as get_realisation_service,
    get_realised_fx_service as get_realised_fx_service,
    get_receivables_service as get_receivables_service,
    get_recovery_writer as get_recovery_writer,
    get_reference_db as get_reference_db,
    get_reference_service as get_reference_service,
    get_remittance_service as get_remittance_service,
    get_report_service as get_report_service,
    get_requirement_analysis_service as get_requirement_analysis_service,
    get_requirement_service as get_requirement_service,
    get_rule_pack_service as get_rule_pack_service,
    get_sales_order_service as get_sales_order_service,
    get_sample_service as get_sample_service,
    get_search_service as get_search_service,
    get_session_factory as get_session_factory,
    get_shipment_check_service as get_shipment_check_service,
    get_shipment_from_order_service as get_shipment_from_order_service,
    get_shipment_service as get_shipment_service,
    get_shipment_summary_service as get_shipment_summary_service,
    get_shipping_bills as get_shipping_bills,
    get_shipping_instructions_service as get_shipping_instructions_service,
    get_skill_service as get_skill_service,
    get_statement_service as get_statement_service,
    get_stock_service as get_stock_service,
    get_stream_service as get_stream_service,
    get_subject_access as get_subject_access,
    get_supplier_coa_service as get_supplier_coa_service,
    get_tally_bridge_service as get_tally_bridge_service,
    get_tally_service as get_tally_service,
    get_task_service as get_task_service,
    get_tenant_context as get_tenant_context,
    get_tenant_service as get_tenant_service,
    get_tracking_provider_registry as get_tracking_provider_registry,
    get_tracking_service as get_tracking_service,
    get_tracking_sync_service as get_tracking_sync_service,
    get_tracking_unit as get_tracking_unit,
    get_transport_document_service as get_transport_document_service,
    get_upload_scanner as get_upload_scanner,
    get_vendor_bill_service as get_vendor_bill_service,
    get_vgm_service as get_vgm_service,
    get_view_service as get_view_service,
    get_webhook_service as get_webhook_service,
    require as require,
    require_ai as require_ai,
    require_any as require_any,
    require_cost_access as require_cost_access,
    require_field as require_field,
)
from app.api.deps.fx_contracts import (
    get_fx_contract_service as get_fx_contract_service,
)
from app.api.deps.nav_counts import (
    get_nav_count_service as get_nav_count_service,
)
from app.api.deps.autonomy_gates import (
    get_automation_readiness_service as get_automation_readiness_service,
)
from app.api.deps.invoice_tax_treatment_and_e_invoice_refe import (
    get_invoice_tax_service as get_invoice_tax_service,
)
from app.api.deps.e_invoicing_scopes import (
    get_e_invoicing_service as get_e_invoicing_service,
)
from app.api.deps.master_lists import (
    get_master_list_service as get_master_list_service,
)
from app.api.deps.insurance_policies import (
    get_insurance_policy_service as get_insurance_policy_service,
)
from app.api.deps.buyer_variants import (
    get_template_buyer_variant_service as get_template_buyer_variant_service,
)
from app.api.deps.getting_started_checklist import (
    get_getting_started_service as get_getting_started_service,
)
from app.api.deps.support_requests import (
    get_support_request_service as get_support_request_service,
)
from app.api.deps.relief_ledgers import (
    get_licence_service as get_licence_service,
    get_relief_ledger as get_relief_ledger,
)
from app.api.deps.scrips import (
    get_scrip_service as get_scrip_service,
)
from app.api.deps.realisation_requests import (
    get_realisation_request_service as get_realisation_request_service,
)
from app.api.deps.claims import (
    get_claim_service as get_claim_service,
)
from app.api.deps.playbooks import (
    get_playbook_service as get_playbook_service,
)
from app.api.deps.dashboards import (
    get_dashboard_service as get_dashboard_service,
)
from app.api.deps.ai_runs_api import (
    get_ai_run_query_service as get_ai_run_query_service,
)
from app.api.deps.deadlines_calendar import (
    get_deadline_calendar_service as get_deadline_calendar_service,
)
from app.api.deps.compliance_calendar import (
    get_compliance_calendar_service as get_compliance_calendar_service,
)
from app.api.deps.duplicate_shipment import (
    get_shipment_duplicate_service as get_shipment_duplicate_service,
)
from app.api.deps.access_requests import (
    get_access_request_service as get_access_request_service,
)
from app.api.deps.review_a_shadow_mode_sample import (
    get_accuracy_review_service as get_accuracy_review_service,
)
from app.api.deps.inland_trips import (
    get_inland_trip_service as get_inland_trip_service,
)
from app.api.deps.commissions import (
    get_commission_agreement_service as get_commission_agreement_service,
)
from app.api.deps.import_lc import (
    _lc_application_applier as _lc_application_applier,
    get_import_lc_service as get_import_lc_service,
    get_lc_member_service as get_lc_member_service,
)
from app.api.deps.share_links import (
    get_share_link_service as get_share_link_service,
)
from app.api.deps.container_load_plan import (
    get_load_plan_service as get_load_plan_service,
)
from app.api.deps.bank_facilities import (
    get_bank_facility_service as get_bank_facility_service,
)
from app.api.deps.supplier_rfqs import (
    get_supplier_rfq_service as get_supplier_rfq_service,
)
from app.api.deps.si_draft import (
    get_si_draft_service as get_si_draft_service,
)
from app.api.deps.external_users import (
    get_external_user_service as get_external_user_service,
)
from app.api.deps.split_merge import (
    get_shipment_split_service as get_shipment_split_service,
)
from app.api.deps.dg_declaration import (
    get_dg_declaration_service as get_dg_declaration_service,
)
from app.api.deps.document_sets import (
    get_document_renderer as get_document_renderer,
    get_document_set_service as get_document_set_service,
)
from app.api.deps.fta_origin_worksheets import (
    get_origin_agreements as get_origin_agreements,
    get_origin_service as get_origin_service,
)
from app.api.deps.cases import (
    get_case_service as get_case_service,
    get_case_settings_service as get_case_settings_service,
)
from app.api.deps.data_residency_notes import (
    get_residency_service as get_residency_service,
)
from app.api.deps.leads import (
    get_lead_intake_service as get_lead_intake_service,
    get_lead_source_service as get_lead_source_service,
    lead_enquiries as lead_enquiries,
)
from app.api.deps.returns import (
    get_return_service as get_return_service,
)
from app.api.deps.origin_certificates import (
    get_origin_certificate_service as get_origin_certificate_service,
)
from app.api.deps.legalisation import (
    get_legalisation_service as get_legalisation_service,
)
from app.api.deps.guarantees import (
    get_bank_guarantee_service as get_bank_guarantee_service,
)
from app.api.deps import clamav_scanner  # noqa: F401 - runs the block
from app.api.deps.export_control_api import (
    get_export_control_classification_service as get_export_control_classification_service,
    get_export_licence_service as get_export_licence_service,
)
from app.api.deps.export_control_checks import (
    _export_control_checks as _export_control_checks,
    _export_control_confirm_guard as _export_control_confirm_guard,
    get_export_control_decision_service as get_export_control_decision_service,
)
from app.api.deps.drawdowns_by_hand import (
    get_manual_drawdown_service as get_manual_drawdown_service,
)
from app.api.deps.job_work import (
    get_job_work_service as get_job_work_service,
)
from app.api.deps.read_an_lc_from_a_pdf_or_scan import (
    get_lc_read_ocr as get_lc_read_ocr,
    get_lc_read_service as get_lc_read_service,
    get_lc_swift_reader as get_lc_swift_reader,
)
from app.api.deps.web_push import (
    get_push_service as get_push_service,
)
from app.api.deps.drives import (
    get_drive_clients as get_drive_clients,
    get_drive_import_service as get_drive_import_service,
    get_drive_service as get_drive_service,
)
from app.api.deps.signing import (
    get_pdf_signer_factory as get_pdf_signer_factory,
    get_signing_service as get_signing_service,
)
from app.api.deps.invitation_preview import (
    get_invitation_preview_service as get_invitation_preview_service,
)
from app.api.deps.create_workspace import (
    get_signed_in_user as get_signed_in_user,
    get_workspace_creation_service as get_workspace_creation_service,
    get_workspace_directory as get_workspace_directory,
    workspace_creation_limit as workspace_creation_limit,
)
from app.api.deps.ai_settings import (
    get_ai_settings_service as get_ai_settings_service,
)
from app.api.deps.draft_with_ai import (
    get_ai_draft_service as get_ai_draft_service,
)
from app.api.deps.report_questions import (
    get_report_question_service as get_report_question_service,
)
from app.api.deps.desks_overview_and_next_steps import (
    get_desk_overview_service as get_desk_overview_service,
    get_next_steps_service as get_next_steps_service,
)
from app.api.deps.draft_with_ai_part_1b import (
    get_ai_draft_ocr as get_ai_draft_ocr,
)
from app.api.deps.import_lc_presentations import (
    _lc_discrepancy_applier as _lc_discrepancy_applier,
    _lc_presentation_service as _lc_presentation_service,
    get_lc_presentation_received_service as get_lc_presentation_received_service,
)
from app.api.deps.government_files import (
    get_gov_file_service as get_gov_file_service,
)
from app.api.deps.alerts_feed import (
    get_alert_feed_service as get_alert_feed_service,
)
from app.api.deps.platform_holds import (
    get_workspace_hold_service as get_workspace_hold_service,
)
from app.api.deps.checklist_correction_note import (
    get_customs_correction_note_service as get_customs_correction_note_service,
)
from app.api.deps.shipment_costs import (
    get_shipment_costs_service as get_shipment_costs_service,
)
from app.api.deps.accounting_integrations_api import (
    get_accounting_oauth_callback as get_accounting_oauth_callback,
    get_accounting_oauth_port as get_accounting_oauth_port,
    get_accounting_providers as get_accounting_providers,
    get_accounting_service as get_accounting_service,
)
from app.api.deps.ai_credits_for_the_workspace import (
    get_credit_account_service as get_credit_account_service,
)
from app.api.deps.courier_dispatches import (
    get_courier_dispatch_service as get_courier_dispatch_service,
)
from app.api.deps.bill_of_materials import (
    get_bom_service as get_bom_service,
)
from app.api.deps.insurance_declarations import (
    get_insurance_declaration_service as get_insurance_declaration_service,
)
from app.api.deps.holiday_overrides import (
    get_holiday_override_service as get_holiday_override_service,
)
from app.api.deps.report_schedules import (
    _report_schedule_applier as _report_schedule_applier,
    get_report_schedule_service as get_report_schedule_service,
)
from app.api.deps.ai_highlights_on_a_report import (
    get_report_summary_service as get_report_summary_service,
)
from app.api.deps.portal_session import (
    _portal_workspace as _portal_workspace,
    get_portal_directory as get_portal_directory,
    get_portal_session as get_portal_session,
    get_portal_session_service as get_portal_session_service,
)
from app.api.deps.ai_twins_base import (
    get_ai_suggestion_service as get_ai_suggestion_service,
)
from app.api.deps.checklist_check import (
    get_customs_checklist_check_service as get_customs_checklist_check_service,
)
from app.api.deps.onboarding_import_api import (
    get_onboarding_import_service as get_onboarding_import_service,
)
from app.api.deps.component_demand import (
    get_component_demand_service as get_component_demand_service,
)
from app.api.deps.onboarding_review import (
    get_onboarding_review_service as get_onboarding_review_service,
)
from app.api.deps.margin import (
    get_margin_service as get_margin_service,
)
from app.api.deps.onboarding_template_candidates import (
    get_template_candidate_service as get_template_candidate_service,
)
from app.api.deps.reissue import (
    get_document_reissue_service as get_document_reissue_service,
)
from app.api.deps.owner_dashboard_profit import (
    get_owner_profit_service as get_owner_profit_service,
)
