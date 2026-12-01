"""Onboarding progress (ADR 0119 §2): the facts each step is computed from, in one query, and the
marks a person recorded."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import exists, func, select

from app.core.access_constants import OPEN_INVITATION_STATUSES, InvitationStatus
from app.core.constants import MembershipStatus
from app.core.integration_constants import ConnectionStatus, ImportStatus
from app.models.company import CompanyBankAccount, CompanyRegistration
from app.models.imports import Import
from app.models.integration import IntegrationConnection
from app.models.invitation import Invitation
from app.models.membership import Membership
from app.models.onboarding import OnboardingStepMark
from app.models.party import Party
from app.models.product import Product
from app.models.rule_pack import RulePack
from app.repositories.base import BaseRepository


@dataclass(frozen=True, slots=True)
class OnboardingFacts:
    registrations: int
    bank_accounts: int
    members: int  # active
    invitations: int  # open or accepted
    imports_completed: bool
    has_parties: bool
    has_products: bool
    connections: int  # active email/WhatsApp connections
    rule_packs: int


class OnboardingRepository(BaseRepository[OnboardingStepMark]):
    model = OnboardingStepMark

    async def facts(self) -> OnboardingFacts:
        """Everything the steps need, in one round trip (RLS keeps it to this workspace)."""
        invited = [s.value for s in OPEN_INVITATION_STATUSES] + [InvitationStatus.ACCEPTED.value]
        stmt = select(
            select(func.count())
            .select_from(CompanyRegistration)
            .where(CompanyRegistration.archived_at.is_(None))
            .scalar_subquery(),
            select(func.count())
            .select_from(CompanyBankAccount)
            .where(CompanyBankAccount.archived_at.is_(None))
            .scalar_subquery(),
            select(func.count())
            .select_from(Membership)
            .where(Membership.status == MembershipStatus.ACTIVE.value)
            .scalar_subquery(),
            select(func.count())
            .select_from(Invitation)
            .where(Invitation.status.in_(invited))
            .scalar_subquery(),
            exists().where(Import.status == ImportStatus.COMPLETED.value),
            exists().where(Party.archived_at.is_(None)),
            exists().where(Product.archived_at.is_(None)),
            select(func.count())
            .select_from(IntegrationConnection)
            .where(IntegrationConnection.status == ConnectionStatus.ACTIVE.value)
            .scalar_subquery(),
            select(func.count())
            .select_from(RulePack)
            .where(RulePack.archived_at.is_(None))
            .scalar_subquery(),
        )
        row = (await self.db.execute(stmt)).one()
        return OnboardingFacts(
            registrations=int(row[0]),
            bank_accounts=int(row[1]),
            members=int(row[2]),
            invitations=int(row[3]),
            imports_completed=bool(row[4]),
            has_parties=bool(row[5]),
            has_products=bool(row[6]),
            connections=int(row[7]),
            rule_packs=int(row[8]),
        )

    async def marks(self) -> dict[str, OnboardingStepMark]:
        rows = (await self.db.execute(select(OnboardingStepMark))).scalars()
        return {m.step: m for m in rows}

    async def mark_for_update(self, step: str) -> OnboardingStepMark | None:
        stmt = select(OnboardingStepMark).where(OnboardingStepMark.step == step).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()
