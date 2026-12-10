"""Every model is imported here so `Base.metadata` is complete (Alembic, tests)."""

from app.models.ai_feature import AIFeatureSetting
from app.models.ai_run import AIRun, LLMCall
from app.models.ai_usage import AIUsageAllowance, AIUsageEvent, AIUsageMonthly
from app.models.approval import Approval, AutonomyPolicy, Feedback
from app.models.audit import AuditLog, DomainEvent
from app.models.bank_submission import (
    BankDiscrepancy,
    BankSubmission,
    BankSubmissionDocument,
    BankSubmissionShipment,
)
from app.models.buyer_po import BuyerPoDifference, BuyerPoLine, BuyerPurchaseOrder
from app.models.buying import (
    GoodsReceipt,
    GoodsReceiptLine,
    Lot,
    LotAllocation,
    PurchasingSettings,
    StockMovement,
    VendorBill,
    VendorBillLine,
)
from app.models.check import CheckRule, CheckRun, Discrepancy
from app.models.comment import Comment, CommentRevision
from app.models.company import (
    ApprovalLimitSettings,
    CompanyBankAccount,
    CompanyRegistration,
    PaymentTerm,
)
from app.models.compose import DocumentDataOverride, DocumentTemplate, GeneratedDocument
from app.models.country_pack import WorkspaceCountryPack
from app.models.credit import PartyCreditLimit, SalesOrderCreditHold
from app.models.customs import (
    CustomsChecklist,
    CustomsDeclaration,
    CustomsDeclarationEvent,
    CustomsDeclarationLine,
    CustomsJob,
    CustomsJobCharge,
)
from app.models.data_rights import TenantDataRequest
from app.models.delivery import OutboundSend
from app.models.desk import DeskCase, DeskCaseLink, DeskTurn
from app.models.document import (
    CanonicalField,
    Document,
    DocumentField,
    DocumentPage,
    DocumentType,
    FieldCorrection,
    FieldEvidence,
)
from app.models.entity import IntercompanyLink, LegalEntity, Location, MembershipEntity
from app.models.export import ExportJob
from app.models.extraction import DiscrepancyAIReview, ExtractionRun, ExtractionThreshold
from app.models.file_link import FileLink
from app.models.follow_up import FollowUp, FollowUpStepRecord
from app.models.freight import FreightQuote, FreightQuoteLine
from app.models.imports import Import, ImportRow
from app.models.intake import Commitment, MessageAnalysis, RequirementAnalysis
from app.models.integration import IntegrationConnection, WebhookEvent
from app.models.interaction import Interaction
from app.models.invitation import Invitation
from app.models.lc_terms_sheet import LcTermsSheet
from app.models.letter_of_credit import (
    LCAmendment,
    LCCondition,
    LCLink,
    LCRequiredDocument,
    LCScrutinyItem,
    LetterOfCredit,
)
from app.models.membership import Membership
from app.models.memory import MemoryItem
from app.models.message import Message, MessageAttachment, MessageKey, MessageThread
from app.models.messaging import MessageTemplate, OutboundMessage
from app.models.money import OrderAdvance, OutgoingPayment
from app.models.notification import Notification, NotificationPreference
from app.models.numbering import NumberingSeries
from app.models.onboarding import OnboardingStepMark
from app.models.orders import (
    PurchaseOrder,
    PurchaseOrderLine,
    Quotation,
    QuotationLine,
    Requirement,
    RequirementLine,
    SalesOrder,
    SalesOrderLine,
)
from app.models.outbox import IdempotencyRecord, OutboxItem, Timer
from app.models.party import Contact, Party, PartyAddress
from app.models.party_bank import PartyBankAccount
from app.models.party_document_requirement import PartyDocumentRequirement
from app.models.party_kyc import PartyKycDocument
from app.models.party_merge import PartyMerge
from app.models.payments import (
    FxRateRecord,
    IncentiveClaim,
    Invoice,
    InvoiceNote,
    InwardRemittance,
    PaymentAllocation,
    PaymentReceived,
    PaymentReminder,
    PaymentSettings,
    RealisationCertificate,
    RealisationRecord,
    RemittanceAllocation,
)
from app.models.platform_access import (
    ApiKey,
    ApiKeyRequest,
    CustomRole,
    WebhookDelivery,
    WebhookDeliveryAttempt,
    WebhookSubscription,
)
from app.models.price_list import PriceList, PriceListBreak, PriceListBuyer, PriceListLine
from app.models.product import Product, ProductDGInfo
from app.models.product_catalog import ProductClassification, ProductPacking, ProductUnit
from app.models.purser import PurserConversation, PurserMessage
from app.models.quality import (
    Inspection,
    InspectionResult,
    ProductCertificate,
    ProductSpec,
    ProductSpecParameter,
    ProductSupplier,
)
from app.models.reference import (
    ContainerType,
    Country,
    Currency,
    HsChapter,
    HsHeading,
    HsSection,
    ImdgClass,
    Incoterm,
    PackageType,
    Port,
    TariffLine,
    Unit,
)
from app.models.rule_pack import (
    DocRequirementRule,
    DocumentDependency,
    RulePack,
    RulePackVersion,
    RuleSuggestion,
)
from app.models.sales import (
    QuotationCostSheet,
    QuotationResponse,
    QuotationResponseLine,
    SalesOrderLineCancellation,
    SalesOrderVersion,
)
from app.models.sample import Sample, SampleLine
from app.models.sanctions import (
    Screening,
    ScreeningListEntry,
    ScreeningListName,
    ScreeningListVersion,
    ScreeningMatch,
)
from app.models.screening import SignupScreening
from app.models.shadow import AIJobMetricDaily, ShadowMatch, ShadowRun
from app.models.shipment import (
    Booking,
    Container,
    ContainerContent,
    Milestone,
    Shipment,
    ShipmentLine,
    ShipmentTrackChange,
)
from app.models.shipment_execution import (
    BookingRollover,
    MilestoneRevision,
    PackingList,
    PackingListPackage,
    TransportDocument,
    VgmDeclaration,
)
from app.models.shipment_requirement import ShipmentDocRequirement
from app.models.skill import Skill, SkillVersion
from app.models.tally import (
    TallyBridge,
    TallyBridgeKey,
    TallyJob,
    TallyMaster,
    TallyPartyLedger,
    TallySettings,
    TallySyncItem,
)
from app.models.task import Task, TaskChecklistItem
from app.models.tenant import Tenant
from app.models.tracking import (
    ShipmentException,
    TrackingEvent,
    TrackingSubscription,
    VesselPositionRow,
)
from app.models.user import AuthIdentity, User
from app.models.view import SavedView, ViewPreference

__all__ = [
    "AIFeatureSetting",
    "AIJobMetricDaily",
    "AIRun",
    "AIUsageAllowance",
    "AIUsageEvent",
    "AIUsageMonthly",
    "ApiKey",
    "ApiKeyRequest",
    "Approval",
    "ApprovalLimitSettings",
    "AuditLog",
    "AuthIdentity",
    "AutonomyPolicy",
    "BankDiscrepancy",
    "BankSubmission",
    "BankSubmissionDocument",
    "BankSubmissionShipment",
    "Booking",
    "BookingRollover",
    "BuyerPoDifference",
    "BuyerPoLine",
    "BuyerPurchaseOrder",
    "CanonicalField",
    "CheckRule",
    "CheckRun",
    "Comment",
    "CommentRevision",
    "Commitment",
    "CompanyBankAccount",
    "CompanyRegistration",
    "Contact",
    "Container",
    "ContainerContent",
    "ContainerType",
    "Country",
    "Currency",
    "CustomRole",
    "CustomsChecklist",
    "CustomsDeclaration",
    "CustomsDeclarationEvent",
    "CustomsDeclarationLine",
    "CustomsJob",
    "CustomsJobCharge",
    "DeskCase",
    "DeskCaseLink",
    "DeskTurn",
    "Discrepancy",
    "DiscrepancyAIReview",
    "DocRequirementRule",
    "Document",
    "DocumentDataOverride",
    "DocumentDependency",
    "DocumentField",
    "DocumentPage",
    "DocumentTemplate",
    "DocumentType",
    "DomainEvent",
    "ExportJob",
    "ExtractionRun",
    "ExtractionThreshold",
    "Feedback",
    "FieldCorrection",
    "FieldEvidence",
    "FileLink",
    "FollowUp",
    "FollowUpStepRecord",
    "FreightQuote",
    "FreightQuoteLine",
    "FxRateRecord",
    "GeneratedDocument",
    "GoodsReceipt",
    "GoodsReceiptLine",
    "HsChapter",
    "HsHeading",
    "HsSection",
    "IdempotencyRecord",
    "ImdgClass",
    "Import",
    "ImportRow",
    "IncentiveClaim",
    "Incoterm",
    "Inspection",
    "InspectionResult",
    "IntegrationConnection",
    "Interaction",
    "IntercompanyLink",
    "Invitation",
    "Invoice",
    "InvoiceNote",
    "InwardRemittance",
    "LCAmendment",
    "LCCondition",
    "LCLink",
    "LCRequiredDocument",
    "LCScrutinyItem",
    "LLMCall",
    "LcTermsSheet",
    "LegalEntity",
    "LetterOfCredit",
    "Location",
    "Lot",
    "LotAllocation",
    "Membership",
    "MembershipEntity",
    "MemoryItem",
    "Message",
    "MessageAnalysis",
    "MessageAttachment",
    "MessageKey",
    "MessageTemplate",
    "MessageThread",
    "Milestone",
    "MilestoneRevision",
    "Notification",
    "NotificationPreference",
    "NumberingSeries",
    "OnboardingStepMark",
    "OrderAdvance",
    "OutboundMessage",
    "OutboundSend",
    "OutboxItem",
    "OutgoingPayment",
    "PackageType",
    "PackingList",
    "PackingListPackage",
    "Party",
    "PartyAddress",
    "PartyBankAccount",
    "PartyCreditLimit",
    "PartyDocumentRequirement",
    "PartyKycDocument",
    "PartyMerge",
    "PaymentAllocation",
    "PaymentReceived",
    "PaymentReminder",
    "PaymentSettings",
    "PaymentTerm",
    "Port",
    "PriceList",
    "PriceListBreak",
    "PriceListBuyer",
    "PriceListLine",
    "Product",
    "ProductCertificate",
    "ProductClassification",
    "ProductDGInfo",
    "ProductPacking",
    "ProductSpec",
    "ProductSpecParameter",
    "ProductSupplier",
    "ProductUnit",
    "PurchaseOrder",
    "PurchaseOrderLine",
    "PurchasingSettings",
    "PurserConversation",
    "PurserMessage",
    "Quotation",
    "QuotationCostSheet",
    "QuotationLine",
    "QuotationResponse",
    "QuotationResponseLine",
    "RealisationCertificate",
    "RealisationRecord",
    "RemittanceAllocation",
    "Requirement",
    "RequirementAnalysis",
    "RequirementLine",
    "RulePack",
    "RulePackVersion",
    "RuleSuggestion",
    "SalesOrder",
    "SalesOrderCreditHold",
    "SalesOrderLine",
    "SalesOrderLineCancellation",
    "SalesOrderVersion",
    "Sample",
    "SampleLine",
    "SavedView",
    "Screening",
    "ScreeningListEntry",
    "ScreeningListName",
    "ScreeningListVersion",
    "ScreeningMatch",
    "ShadowMatch",
    "ShadowRun",
    "Shipment",
    "ShipmentDocRequirement",
    "ShipmentException",
    "ShipmentLine",
    "ShipmentTrackChange",
    "SignupScreening",
    "Skill",
    "SkillVersion",
    "StockMovement",
    "TallyBridge",
    "TallyBridgeKey",
    "TallyJob",
    "TallyMaster",
    "TallyPartyLedger",
    "TallySettings",
    "TallySyncItem",
    "TariffLine",
    "Task",
    "TaskChecklistItem",
    "Tenant",
    "TenantDataRequest",
    "Timer",
    "TrackingEvent",
    "TrackingSubscription",
    "TransportDocument",
    "Unit",
    "User",
    "VendorBill",
    "VendorBillLine",
    "VesselPositionRow",
    "VgmDeclaration",
    "ViewPreference",
    "WebhookDelivery",
    "WebhookDeliveryAttempt",
    "WebhookEvent",
    "WebhookSubscription",
    "WorkspaceCountryPack",
]

# Bank details on document fields are encrypted at rest (ADR 0067): ORM events on these models.
from app.db.field_encryption import install as _install_field_encryption

_install_field_encryption()

# --- #236 fx contracts (ADR 0373)
from app.models.fx_contract import (  # noqa: E402
    FxContract,
    FxContractRollover,
    FxContractUtilisation,
)

__all__ += ["FxContract", "FxContractRollover", "FxContractUtilisation"]

# --- #23 autonomy gates (ADR 0213)
from app.models.ai_workspace_settings import AIWorkspaceSettings  # noqa: E402

__all__ += ["AIWorkspaceSettings"]


# --- #57 e-invoicing scopes
from app.models.e_invoicing import EntityEInvoiceScope  # noqa: E402

__all__ += ["EntityEInvoiceScope"]


# --- #78 import side contracts (ADR 0283)
from app.models.import_side import (  # noqa: E402
    AdvanceFilingRecord,
    CustomsDutyLine,
    ShipmentPreAlert,
)

__all__ += ["AdvanceFilingRecord", "CustomsDutyLine", "ShipmentPreAlert"]


# --- #109 export-control contracts (ADR 0284)
from app.models.export_controls import (  # noqa: E402
    EndUserStatement,
    ExportControlClassification,
    ExportLicence,
    ExportLicenceDrawdown,
)

__all__ += [
    "EndUserStatement",
    "ExportControlClassification",
    "ExportLicence",
    "ExportLicenceDrawdown",
]


# --- #181 billing model (ADR 0435)
from app.models.billing import (  # noqa: E402
    BillingPlan,
    BillingPlanEntitlement,
    BillingPlanPrice,
    WorkspaceSubscription,
)

__all__ += ["BillingPlan", "BillingPlanEntitlement", "BillingPlanPrice", "WorkspaceSubscription"]


# --- #42 master lists (ADR 0255)
from app.models.master_list import MasterListEntry  # noqa: E402

__all__ += ["MasterListEntry"]


# --- #239 insurance policies (ADR 0354)
from app.models.insurance import InsuranceBuyerLimit, InsurancePolicy  # noqa: E402

__all__ += ["InsuranceBuyerLimit", "InsurancePolicy"]


# --- #302 buyer variants
from app.models.template_buyer_variant import TemplateBuyerVariant  # noqa: E402

__all__ += ["TemplateBuyerVariant"]


# --- #55 support requests
from app.models.support_request import SupportRequest  # noqa: E402

__all__ += ["SupportRequest"]


# --- #297 relief ledgers (ADR 0376)
from app.models.relief import (  # noqa: E402
    ReliefAuthorisation,
    ReliefAuthorisationItem,
    ReliefAuthorisationLink,
)

__all__ += ["ReliefAuthorisation", "ReliefAuthorisationItem", "ReliefAuthorisationLink"]


# --- #315 scrips (ADR 0377)
from app.models.scrip import Scrip, ScripIncentiveLink, ScripMovement  # noqa: E402

__all__ += ["Scrip", "ScripIncentiveLink", "ScripMovement"]


# --- #283 realisation requests (ADR 0375)
from app.models.realisation_request import (  # noqa: E402
    RealisationRequest,
    RealisationRequestInvoice,
    RealisationRequestLink,
)

__all__ += ["RealisationRequest", "RealisationRequestInvoice", "RealisationRequestLink"]
# --- end #283


# --- #318 claims (ADR 0378)
from app.models.claim import Claim, ClaimEvent  # noqa: E402

__all__ += ["Claim", "ClaimEvent"]


# --- #185 playbooks
from app.models.playbook import Playbook  # noqa: E402

__all__ += ["Playbook"]


# --- #253 dashboards
from app.models.dashboard import Dashboard  # noqa: E402

__all__ += ["Dashboard"]


# --- #186 inland trips (ADR 0350)
from app.models.inland_trip import InlandTrip, InlandTripContainer  # noqa: E402

__all__ += ["InlandTrip", "InlandTripContainer"]


# --- #323 accounting sync (ADR 0395)
from app.models.accounting import (  # noqa: E402
    AccountingConnection,
    AccountingMapping,
    AccountingSyncItem,
)

__all__ += ["AccountingConnection", "AccountingMapping", "AccountingSyncItem"]


def _encrypt_accounting_credentials() -> None:
    """The provider tokens (or connected-account id) are encrypted at rest on every row
    (ADR 0067, ADR 0395)."""
    from app.db.field_encryption import EncryptedColumns, register

    register(
        AccountingConnection,
        EncryptedColumns(
            "accounting_connections", ("credentials_ref",), (), lambda _row, _conn: True
        ),
    )


_encrypt_accounting_credentials()
# --- end #323


# --- #255 commissions (ADR 0411)
from app.models.commission import CommissionAgreement  # noqa: E402

__all__ += ["CommissionAgreement"]


# --- #214 share links
from app.models.share_link import ShareLink  # noqa: E402

__all__ += ["ShareLink"]


# --- #241 bank facilities
from app.models.bank_facility import BankFacility, FacilityDrawdown  # noqa: E402

__all__ += ["BankFacility", "FacilityDrawdown"]


# --- #235 supplier rfqs
from app.models.supplier_rfq import SupplierRfq, SupplierRfqQuote  # noqa: E402

__all__ += ["SupplierRfq", "SupplierRfqQuote"]


# --- #233 si draft
from app.models.si_draft import ShippingInstructionDraft  # noqa: E402

__all__ += ["ShippingInstructionDraft"]


# --- #173 external users
from app.models.external_user import ExternalAccessGrant, ExternalUser  # noqa: E402

__all__ += ["ExternalAccessGrant", "ExternalUser"]


# --- #316 leads
from app.models.lead_source import LeadSource  # noqa: E402

__all__ += ["LeadSource"]


# --- #294 returns
from app.models.trade_return import TradeReturn, TradeReturnLine  # noqa: E402

__all__ += ["TradeReturn", "TradeReturnLine"]
# --- end #294


# --- #220 dg declaration
from app.models.dg_declaration import DgDeclaration  # noqa: E402

__all__ += ["DgDeclaration"]


# --- #285 document sets
from app.models.document_set import DocumentSet, DocumentSetItem  # noqa: E402

__all__ += ["DocumentSet", "DocumentSetItem"]


# --- #146 FTA origin worksheets
from app.models.origin import OriginWorksheet  # noqa: E402

__all__ += ["OriginWorksheet"]


# --- #308 cases
from app.models.case import Case, CaseLink, CaseSettings  # noqa: E402

__all__ += ["Case", "CaseLink", "CaseSettings"]


# --- #317 origin certificates
from app.models.origin_certificate import OriginCertificate, OriginCertificateLine  # noqa: E402

__all__ += ["OriginCertificate", "OriginCertificateLine"]


# --- #325 legalisation (ADR 0361)
from app.models.legalisation import (  # noqa: E402
    LegalisationJob,
    LegalisationJobDocument,
    LegalisationStepRow,
)

__all__ += ["LegalisationJob", "LegalisationJobDocument", "LegalisationStepRow"]
# --- end #325


# --- #284 guarantees
from app.models.bank_guarantee import BankGuarantee, BankGuaranteeEvent  # noqa: E402

__all__ += ["BankGuarantee", "BankGuaranteeEvent"]


# --- #301 job work
from app.models.job_work import (  # noqa: E402
    JobWorkConsumption,
    JobWorkIssue,
    JobWorkOrder,
    JobWorkOrderBill,
    JobWorkReceipt,
    JobWorkReceiptLine,
)

__all__ += [
    "JobWorkConsumption",
    "JobWorkIssue",
    "JobWorkOrder",
    "JobWorkOrderBill",
    "JobWorkReceipt",
    "JobWorkReceiptLine",
]
# --- end #301

# --- #98 web push subscriptions (ADR 0432)
from app.models.push_subscription import PushSubscription  # noqa: E402

__all__ += ["PushSubscription"]
# --- end #98

# --- #332 drives: cloud drives (ADR 0418)
from app.models.drive import DriveConnection, DriveUpload, ShipmentDriveSync  # noqa: E402

__all__ += ["DriveConnection", "DriveUpload", "ShipmentDriveSync"]
# --- end #332


# --- #331 signing certificates (ADR 0362)
from app.models.signing_certificate import SigningCertificate  # noqa: E402

__all__ += ["SigningCertificate"]
# --- end #331

# --- #64 AG2 wave base (ADR 0456)
from app.models.ai_draft import AIDraft  # noqa: E402
from app.models.report_question_run import ReportQuestionRun  # noqa: E402

__all__ += ["AIDraft", "ReportQuestionRun"]
# --- end #64

# --- #108 AG3 wave base (ADR 0463)
from app.models.owner_channel import (  # noqa: E402
    ApprovalActionToken,
    MemberChannelPref,
    UserChannel,
)
from app.models.translation import TranslationGlossaryEntry  # noqa: E402
from app.models.voice_note import VoiceNote, VoiceNoteProposal  # noqa: E402

__all__ += [
    "ApprovalActionToken",
    "MemberChannelPref",
    "TranslationGlossaryEntry",
    "UserChannel",
    "VoiceNote",
    "VoiceNoteProposal",
]
# --- end #108


# --- #350 import lc presentations
from app.models.lc_presentation_received import LCPresentationReceived  # noqa: E402

__all__ += ["LCPresentationReceived"]
# --- end #350

# --- #618 entity links
from app.models import entity_links as _entity_links  # noqa: E402, F401

# --- end #618
# --- #138 AG4 wave base (ADR 0268)
from app.models.external_systems import (  # noqa: E402
    A2ATask,
    ExternalCallLog,
    McpClientGrant,
    PartnerConnection,
    PartyAgentEndpoint,
)

__all__ += [
    "A2ATask",
    "ExternalCallLog",
    "McpClientGrant",
    "PartnerConnection",
    "PartyAgentEndpoint",
]
# --- end #138
# --- #339 government files
from app.models.gov_file import GovFileRun  # noqa: E402

__all__ += ["GovFileRun"]
# --- end #339
# --- #168 platform operators (ADR 0269)
from app.models.platform_ops import (  # noqa: E402
    OpsAudit,
    PackChangeProposal,
    PackUpdate,
    PlatformOperator,
    PublishedAIMetric,
    RegSnapshot,
    RegSource,
)

__all__ += [
    "OpsAudit",
    "PackChangeProposal",
    "PackUpdate",
    "PlatformOperator",
    "PublishedAIMetric",
    "RegSnapshot",
    "RegSource",
]
# --- end #168
# --- #706 AI credits (ADR 0702)
from app.models.ai_credits import (  # noqa: E402
    AICreditAccount,
    AICreditEntry,
    AICreditRate,
    AICreditRequest,
)

__all__ += ["AICreditAccount", "AICreditEntry", "AICreditRate", "AICreditRequest"]
# --- end #706

__all__ += ["AICreditAccount", "AICreditEntry", "AICreditRate", "AICreditRequest"]
# --- end #706

# --- #663 onboarding import (ADR 0724)
from app.models.onboarding_import import (  # noqa: E402
    OnboardingImport,
    OnboardingImportFile,
    OnboardingProposal,
)

__all__ += ["OnboardingImport", "OnboardingImportFile", "OnboardingProposal"]
# --- end #663

# --- #651 alerts feed
from app.models.alert import AlertState  # noqa: E402

__all__ += ["AlertState"]
# --- end #651

# --- #708 platform insights (ADR 0703)
from app.models.ops_insights import OpsWorkspaceStat  # noqa: E402

__all__ += ["OpsWorkspaceStat"]
# --- end #708

# --- #741 credit policy
from app.models.ai_credit_policy import AICreditPolicyOverride  # noqa: E402
from app.models.platform_settings import PlatformSetting  # noqa: E402

__all__ += ["AICreditPolicyOverride", "PlatformSetting"]
# --- end #741


# --- #300 courier dispatches
from app.models.courier_dispatch import CourierDispatch  # noqa: E402

__all__ += ["CourierDispatch"]
# --- end #300


# --- #644 bill of materials
from app.models.bom import ProductBom, ProductBomLine  # noqa: E402

__all__ += ["ProductBom", "ProductBomLine"]
# --- end #644

# --- #252 insurance declarations
from app.models.insurance_declaration import InsuranceDeclaration  # noqa: E402

__all__ += ["InsuranceDeclaration"]
# --- end #252

# --- #717 usage limits
from app.models.usage_limit import WorkspaceUsageLimit  # noqa: E402

__all__ += ["WorkspaceUsageLimit"]
# --- end #717

# --- #675 tally read-back
from app.models.tally import TallyMasterReview, TallyStockItemLink  # noqa: E402

__all__ += ["TallyMasterReview", "TallyStockItemLink"]
# --- end #675

# --- #35 holiday overrides
from app.models.calendar import HolidayOverride  # noqa: E402

__all__ += ["HolidayOverride"]
# --- end #35

# --- #264 report schedules
from app.models.report_schedule import ReportSchedule, ReportScheduleRun  # noqa: E402

__all__ += ["ReportSchedule", "ReportScheduleRun"]
# --- end #264

# --- #716 platform AI override
from app.models.ops_ai_override import OpsWorkspaceAIOverride  # noqa: E402

__all__ += ["OpsWorkspaceAIOverride"]
# --- end #716


# --- #179 AI twins base: AI suggestions
from app.models.ai_suggestion import AISuggestion  # noqa: E402

__all__ += ["AISuggestion"]
# --- end #179


# --- #647 checklist check
from app.models.customs import CustomsChecklistFinding  # noqa: E402

__all__ += ["CustomsChecklistFinding"]
# --- end #647


# --- #674 component demand
from app.models.component_demand import ComponentDemand, PurchaseOrderLineDemand  # noqa: E402

__all__ += ["ComponentDemand", "PurchaseOrderLineDemand"]
# --- end #674
