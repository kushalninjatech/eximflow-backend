"""The signed-in person: profile, signature and the workspaces they belong to (ACC-05; ADR 0077).

The profile lives on the global user row; the signature lives in the current workspace (on the
membership), because documents of that workspace print it and its storage is tenant-scoped.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.clients.scanning.base import VirusScanner
from app.clients.storage.base import ObjectStorage
from app.core import copy
from app.core.constants import AuditAction, MembershipStatus, Role
from app.core.diff import changes_between
from app.core.exceptions import NotFoundError
from app.core.images import ImageRules
from app.core.tenancy import TenantContext
from app.models.membership import Membership
from app.models.user import User
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository, UserRepository
from app.repositories.membership import MembershipRepository
from app.schemas.access import MeUpdate, ProfileRead, SignatureRead, WorkspaceSummary
from app.schemas.auth import CurrentUser
from app.services.brand_images import SIGNED_URL_TTL, store_image

SUBJECT = "user"


@dataclass(frozen=True)
class ProfileSettings:
    signature_max_bytes: int = 256 * 1024


class ProfileService:
    def __init__(
        self,
        ctx: TenantContext,
        current: CurrentUser,
        *,
        users: UserRepository,
        tenants: TenantRepository,
        memberships: MembershipRepository,
        audit: AuditRepository,
        events: EventRepository,
        storage: ObjectStorage,
        scanner: VirusScanner,
        settings: ProfileSettings | None = None,
    ) -> None:
        self._ctx = ctx
        self._current = current
        self._users = users
        self._tenants = tenants
        self._memberships = memberships
        self._audit = audit
        self._events = events
        self._storage = storage
        self._scanner = scanner
        self._settings = settings or ProfileSettings()

    async def get(self) -> ProfileRead:
        user, membership = await self._user(), await self._membership()
        return _profile(user, membership)

    async def update(self, data: MeUpdate) -> ProfileRead:
        user = await self._user()
        changes = data.model_dump(exclude_unset=True)
        # The API says `language`; the user row stores it as `locale`.
        fields = {("locale" if k == "language" else k): v for k, v in changes.items()}
        before = {k: getattr(user, k) for k in fields}
        for field, value in fields.items():
            setattr(user, field, value)
        await self._users.flush()
        diff = changes_between(before, {k: getattr(user, k) for k in fields})
        if diff:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=SUBJECT,
                subject_id=user.id,
                summary=copy.ACCESS["profile_updated"],
                changes=diff,
            )
            await self._events.append(
                self._ctx,
                type="user.profile_updated",
                subject_type=SUBJECT,
                subject_id=user.id,
                payload={"fields": sorted(diff)},
            )
        return _profile(user, await self._membership())

    async def put_signature(self, data: bytes) -> SignatureRead:
        membership = await self._membership()
        stored = await store_image(
            self._ctx,
            self._storage,
            self._scanner,
            data,
            rules=ImageRules(
                max_bytes=self._settings.signature_max_bytes, min_side=16, max_side=3000
            ),
            prefix=f"signatures/{membership.id}",
        )
        previous = membership.signature_key
        membership.signature_key = stored.key
        membership.updated_by = self._ctx.actor_id
        await self._memberships.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="membership",
            subject_id=membership.id,
            summary=copy.ACCESS["signature_updated"],
            changes={"signature": {"from": previous is not None, "to": True}},
        )
        await self._events.append(
            self._ctx,
            type="membership.signature_updated",
            subject_type="membership",
            subject_id=membership.id,
        )
        url = await self._storage.signed_url(self._ctx, stored.key, SIGNED_URL_TTL)
        return SignatureRead(
            mime_type=stored.info.mime_type,
            width=stored.info.width,
            height=stored.info.height,
            url=url,
        )

    async def workspaces(self) -> list[WorkspaceSummary]:
        """Workspaces the person can switch to: active memberships in active workspaces."""
        rows = await self._memberships.workspaces_for_user(self._current.user_id)
        active = {r.tenant_id: r.role for r in rows if r.status == MembershipStatus.ACTIVE.value}
        tenants = await self._tenants.get_many(list(active))
        return [
            WorkspaceSummary(
                tenant_id=t.id,
                name=t.name,
                slug=t.slug,
                external_org_id=t.external_org_id,
                country=t.country,
                role=Role(active[t.id]),
                is_current=t.id == self._ctx.tenant_id,
            )
            for t in tenants
            if t.status == "active"
        ]

    async def _user(self) -> User:
        user = await self._users.get(self._current.user_id)
        if user is None:
            raise NotFoundError("User not found.")
        return user

    async def _membership(self) -> Membership:
        membership = await self._memberships.get(self._current.membership_id)
        if membership is None:
            raise NotFoundError(copy.ACCESS["member_not_found"])
        return membership


def _profile(user: User, membership: Membership) -> ProfileRead:
    return ProfileRead(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        timezone=user.timezone,
        language=user.locale,
        has_signature=membership.signature_key is not None,
    )
