"""Every model is imported here so `Base.metadata` is complete (Alembic, tests)."""

from app.models.ai_run import AIRun, LLMCall
from app.models.audit import AuditLog, DomainEvent
from app.models.document import (
    CanonicalField,
    Document,
    DocumentField,
    DocumentPage,
    DocumentType,
    FieldCorrection,
    FieldEvidence,
)
from app.models.membership import Membership
from app.models.numbering import NumberingSeries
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
from app.models.product import Product, ProductDGInfo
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
    Unit,
)
from app.models.shipment import (
    Booking,
    Container,
    ContainerContent,
    Milestone,
    Shipment,
    ShipmentLine,
)
from app.models.task import Task
from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User
from app.models.view import SavedView, ViewPreference

__all__ = [
    "AIRun",
    "AuditLog",
    "AuthIdentity",
    "Booking",
    "CanonicalField",
    "Contact",
    "Container",
    "ContainerContent",
    "ContainerType",
    "Country",
    "Currency",
    "Document",
    "DocumentField",
    "DocumentPage",
    "DocumentType",
    "DomainEvent",
    "FieldCorrection",
    "FieldEvidence",
    "HsChapter",
    "HsHeading",
    "HsSection",
    "IdempotencyRecord",
    "ImdgClass",
    "Incoterm",
    "LLMCall",
    "Membership",
    "Milestone",
    "NumberingSeries",
    "OutboxItem",
    "PackageType",
    "Party",
    "PartyAddress",
    "Port",
    "Product",
    "ProductDGInfo",
    "PurchaseOrder",
    "PurchaseOrderLine",
    "Quotation",
    "QuotationLine",
    "Requirement",
    "RequirementLine",
    "SalesOrder",
    "SalesOrderLine",
    "SavedView",
    "Shipment",
    "ShipmentLine",
    "Task",
    "Tenant",
    "Timer",
    "Unit",
    "User",
    "ViewPreference",
]
