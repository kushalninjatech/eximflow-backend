"""Every model is imported here so `Base.metadata` is complete (Alembic, tests)."""

from app.models.audit import AuditLog, DomainEvent
from app.models.membership import Membership
from app.models.numbering import NumberingSeries
from app.models.outbox import IdempotencyRecord, OutboxItem, Timer
from app.models.party import Contact, Party, PartyAddress
from app.models.product import Product, ProductDGInfo
from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User

__all__ = [
    "AuditLog",
    "AuthIdentity",
    "Contact",
    "DomainEvent",
    "IdempotencyRecord",
    "Membership",
    "NumberingSeries",
    "OutboxItem",
    "Party",
    "PartyAddress",
    "Product",
    "ProductDGInfo",
    "Tenant",
    "Timer",
    "User",
]
