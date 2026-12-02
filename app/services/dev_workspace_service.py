"""Fresh, isolated workspaces for development and end-to-end tests (ADR 0120 §5).

`POST /dev/workspaces` provisions a new workspace (through the same `ProvisioningService` as
sign-up, so screening applies), a member for every role, and optionally synthetic master data, then
returns fake bearer tokens. Parallel frontend suites each take their own workspace instead of
sharing one. Development and test only: the endpoint answers 404 unless the deployment allows fake
adapters and uses the fake auth provider; this service refuses too, as a second lock.
"""

from __future__ import annotations

import uuid

from app.clients.auth.fake import fake_token
from app.core.access_policy import AccessPolicy
from app.core.config import Settings
from app.core.constants import ActorType, Role
from app.core.exceptions import ConfigError
from app.core.ids import new_id
from app.core.setup_constants import SeedProfile
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.party import ContactRepository, PartyAddressRepository, PartyRepository
from app.repositories.product import ProductDGRepository, ProductRepository
from app.repositories.rule_pack import (
    DocRequirementRuleRepository,
    DocumentDependencyRepository,
    RulePackRepository,
    RulePackVersionRepository,
    RuleSuggestionRepository,
)
from app.schemas.auth import TenantProvision
from app.schemas.dev import DevWorkspaceCreate, DevWorkspaceRead, DevWorkspaceUser
from app.schemas.party import PartyCreate
from app.schemas.product import ProductCreate
from app.seed.demo_data import PARTIES, PRODUCTS
from app.services.party_service import PartyService
from app.services.product_service import ProductService
from app.services.provisioning_service import ProvisioningService
from app.services.rule_pack_service import RulePackService

FAKE_PROVIDER = "fake"
# Owner first: it is the workspace's creator.
ROLES: tuple[Role, ...] = (
    Role.OWNER,
    Role.ADMIN,
    Role.SALES,
    Role.OPERATIONS,
    Role.PURCHASING,
    Role.FINANCE,
    Role.VIEWER,
)


def dev_workspaces_enabled(settings: Settings) -> bool:
    return settings.allows_fakes and settings.auth_provider == FAKE_PROVIDER


class DevWorkspaceService:
    def __init__(self, sessions: SessionMaker, settings: Settings) -> None:
        if not dev_workspaces_enabled(settings):
            raise ConfigError("Development workspaces need APP_ENV development/test and fake auth.")
        self._sessions = sessions

    async def create(self, data: DevWorkspaceCreate) -> DevWorkspaceRead:
        tag = new_id().hex[-12:]
        org = f"org_dev_{tag}"
        pack = get_pack(data.country)
        currency = data.base_currency or (
            pack.default_currency if pack.code != "_global" else "USD"
        )
        name = data.name or f"Dev Workspace {tag}"
        domain = f"dev-{tag}.example"
        subjects = {role: f"dev_{tag}_{role.value}" for role in ROLES}
        provisioning = ProvisioningService(self._sessions)
        tenant_id, owner_id = await provisioning.provision(
            TenantProvision(
                name=name,
                slug=f"dev-{tag}",
                country=data.country,
                base_currency=currency,
                timezone=data.timezone,
                external_org_id=org,
                owner_email=f"owner@{domain}",
                owner_name="Dev Owner",
                owner_auth_provider=FAKE_PROVIDER,
                owner_auth_subject=subjects[Role.OWNER],
            ),
            fiscal_year_start_month=pack.fiscal_year_start_month,
        )
        users = [_user(Role.OWNER, owner_id, org, subjects[Role.OWNER], f"owner@{domain}")]
        for role in ROLES[1:]:
            email = f"{role.value}@{domain}"
            user_id = await provisioning.add_member(
                tenant_id,
                email=email,
                full_name=f"Dev {role.value.title()}",
                role=role,
                auth_provider=FAKE_PROVIDER,
                auth_subject=subjects[role],
            )
            users.append(_user(role, user_id, org, subjects[role], email))
        counts: dict[str, int] = {"users": len(users)}
        if data.seed is SeedProfile.DEMO:
            counts |= await self._seed_demo(tenant_id, owner_id)
        return DevWorkspaceRead(
            tenant_id=tenant_id,
            org=org,
            slug=f"dev-{tag}",
            name=name,
            country=data.country,
            base_currency=currency,
            seed=data.seed,
            users=users,
            counts=counts,
        )

    async def _seed_demo(self, tenant_id: uuid.UUID, owner_id: uuid.UUID) -> dict[str, int]:
        """Synthetic master data through the same services a person's requests use (audit and
        events included), as the owner."""
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.HUMAN, actor_id=owner_id)
        owner = AccessPolicy.for_role(Role.OWNER).permissions
        async with tenant_session(ctx, self._sessions) as s:
            audit, events = AuditRepository(s), EventRepository(s)
            packs = await RulePackService(
                ctx,
                RulePackRepository(s),
                RulePackVersionRepository(s),
                DocRequirementRuleRepository(s),
                DocumentDependencyRepository(s),
                RuleSuggestionRepository(s),
                audit,
                events,
            ).install_starter()
            parties = PartyService(
                ctx,
                PartyRepository(s),
                PartyAddressRepository(s),
                ContactRepository(s),
                audit,
                events,
                permissions=owner,
            )
            for p in PARTIES:
                await parties.create(
                    PartyCreate(
                        legal_name=p.legal_name,
                        display_name=p.display_name,
                        roles=list(p.roles),
                        country=p.country,
                        email_domains=[p.domain],
                        default_currency=p.currency,
                        payment_terms_days=p.terms_days,
                        preferred_channel=p.preferred_channel,
                        language=p.language,
                    )
                )
            products = ProductService(
                ctx, ProductRepository(s), ProductDGRepository(s), audit, events, permissions=owner
            )
            for prod in PRODUCTS:
                await products.create(
                    ProductCreate(
                        sku=prod.sku,
                        name=prod.name,
                        category=prod.category,
                        hs_code=prod.hs_code,
                        hs_country="IN",
                        unit=prod.unit,
                        default_packing=prod.packing,
                        origin_country="IN",
                        is_dg=prod.is_dg,
                        attributes=dict(prod.attributes),
                    )
                )
        return {"rule_packs": len(packs), "parties": len(PARTIES), "products": len(PRODUCTS)}


def _user(role: Role, user_id: uuid.UUID, org: str, subject: str, email: str) -> DevWorkspaceUser:
    return DevWorkspaceUser(
        role=role,
        user_id=user_id,
        subject=subject,
        email=email,
        token=fake_token(org, subject),
        token_mfa=fake_token(org, subject, mfa=True),
    )
