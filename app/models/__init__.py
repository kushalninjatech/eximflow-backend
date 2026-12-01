"""Every model is imported here so `Base.metadata` is complete (Alembic, tests)."""

from app.models.ai_run import AIRun, LLMCall
from app.models.audit import AuditLog, DomainEvent
from app.models.imports import Import, ImportRow
from app.models.integration import IntegrationConnection, WebhookEvent
from app.models.membership import Membership
from app.models.message import Message, MessageAttachment, MessageKey, MessageThread
from app.models.numbering import NumberingSeries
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
from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User

__all__ = [
    "AIRun",
    "AuditLog",
    "AuthIdentity",
    "Contact",
    "ContainerType",
    "Country",
    "Currency",
    "DomainEvent",
    "HsChapter",
    "HsHeading",
    "HsSection",
    "IdempotencyRecord",
    "ImdgClass",
    "Import",
    "ImportRow",
    "Incoterm",
    "IntegrationConnection",
    "LLMCall",
    "Membership",
    "Message",
    "MessageAttachment",
    "MessageKey",
    "MessageThread",
    "NumberingSeries",
    "OutboxItem",
    "PackageType",
    "Party",
    "PartyAddress",
    "Port",
    "Product",
    "ProductDGInfo",
    "Tenant",
    "Timer",
    "Unit",
    "User",
    "WebhookEvent",
]
