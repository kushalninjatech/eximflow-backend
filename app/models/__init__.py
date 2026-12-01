"""Every model is imported here so `Base.metadata` is complete (Alembic, tests)."""

from app.models.ai_run import AIRun, LLMCall
from app.models.audit import AuditLog, DomainEvent
from app.models.check import CheckRule, CheckRun, Discrepancy
from app.models.letter_of_credit import LCAmendment, LCCondition, LCRequiredDocument, LetterOfCredit
from app.models.membership import Membership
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
from app.models.rule_pack import (
    DocRequirementRule,
    DocumentDependency,
    RulePack,
    RulePackVersion,
    RuleSuggestion,
)
from app.models.tenant import Tenant
from app.models.user import AuthIdentity, User

__all__ = [
    "AIRun",
    "AuditLog",
    "AuthIdentity",
    "CheckRule",
    "CheckRun",
    "Contact",
    "ContainerType",
    "Country",
    "Currency",
    "Discrepancy",
    "DocRequirementRule",
    "DocumentDependency",
    "DomainEvent",
    "HsChapter",
    "HsHeading",
    "HsSection",
    "IdempotencyRecord",
    "ImdgClass",
    "Incoterm",
    "LCAmendment",
    "LCCondition",
    "LCRequiredDocument",
    "LLMCall",
    "LetterOfCredit",
    "Membership",
    "NumberingSeries",
    "OutboxItem",
    "PackageType",
    "Party",
    "PartyAddress",
    "Port",
    "Product",
    "ProductDGInfo",
    "RulePack",
    "RulePackVersion",
    "RuleSuggestion",
    "Tenant",
    "Timer",
    "Unit",
    "User",
]
