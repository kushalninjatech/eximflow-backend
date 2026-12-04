"""Lead sources (settings, `settings:manage`): each channel's intake URL, secret and field map
(ticket #316).

The intake token (in the URL) and the signing secret are long random values. The secret is stored
encrypted and returned only by create and rotate; reads say whether one exists. The token is stored
in plain text (it is looked up by value) and every read returns it in `intake_path`, so in `token`
mode, where the token is the only credential, anyone with `settings:manage` can post leads to the
source: reads are sent `Cache-Control: no-store`, and archiving the source is how a leaked token
is stopped. Every change is
audited and logged as an event; archiving a source stops its intake URL (404) and keeps the
enquiries its leads made.
"""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.order_constants import (
    LEAD_SUBJECT,
    LEAD_URL_KEY_PREFIX,
    LeadAuthMode,
    LeadFieldMapPreset,
    LeadSourceKind,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.lead_source import LeadSource
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.lead_source import LeadSourceRepository
from app.repositories.records import MemberDirectory
from app.schemas.lead_source import (
    LeadSecret,
    LeadSourceCreate,
    LeadSourceRead,
    LeadSourceSecret,
    LeadSourceUpdate,
)
from app.schemas.pagination import Page
from app.services.lead_intake_service import preset_field_map, seal_secret
from app.services.record_support import ensure_can_see_archived

INTAKE_PATH = "/lead-intake/{token}"
SECRET_PREFIX = "lss_"  # noqa: S105 - the prefix of generated secrets


def new_token() -> str:
    return LEAD_URL_KEY_PREFIX + secrets.token_urlsafe(32)


def new_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def to_read(source: LeadSource) -> LeadSourceRead:
    return LeadSourceRead(
        id=source.id,
        name=source.name,
        kind=LeadSourceKind(source.kind),
        marketplace=source.marketplace,
        auth_mode=LeadAuthMode(source.auth_mode),
        field_map={str(k): str(v) for k, v in (source.field_map or {}).items()},
        default_owner_id=source.default_owner_id,
        enabled=source.enabled,
        intake_path=INTAKE_PATH.format(token=source.token),
        has_secret=source.secret_encrypted is not None,
        last_lead_at=source.last_lead_at,
        archived_at=source.archived_at,
        version=source.version,
        created_at=source.created_at,
        updated_at=source.updated_at,
    )


def _audit_view(read: LeadSourceRead) -> dict[str, Any]:
    """What the audit log compares: never the token or the secret."""
    return read.model_dump(mode="json", exclude={"intake_path", "has_secret"})


class LeadSourceService:
    def __init__(
        self,
        ctx: TenantContext,
        sources: LeadSourceRepository,
        members: MemberDirectory,
        audit: AuditRepository,
        events: EventRepository,
        *,
        permissions: frozenset[Permission],
    ) -> None:
        self._ctx = ctx
        self._sources = sources
        self._members = members
        self._audit = audit
        self._events = events
        self._permissions = permissions

    # ------------------------------------------------------------ reads

    async def list(
        self, *, include_archived: bool = False, cursor: str | None = None, limit: int | None = None
    ) -> Page[LeadSourceRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._sources.search(
            include_archived=include_archived, cursor=cursor, limit=limit
        )
        return Page(items=[to_read(r) for r in rows], next_cursor=next_cursor)

    async def get(self, source_id: uuid.UUID) -> LeadSourceRead:
        return to_read(await self._require(source_id))

    # ------------------------------------------------------------ writes

    async def create(self, data: LeadSourceCreate) -> LeadSourceSecret:
        self._check_marketplace(data.kind.value, data.marketplace)
        await self._check_name(data.name)
        await self._check_owner(data.default_owner_id)
        if data.field_map is not None:
            field_map = {f.value: key for f, key in data.field_map.items()}
        else:
            field_map = preset_field_map(data.preset or LeadFieldMapPreset.GENERIC)
        secret = new_secret()
        source = await self._sources.add(
            LeadSource(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                name=data.name,
                kind=data.kind.value,
                marketplace=data.marketplace,
                token=new_token(),
                secret_encrypted=seal_secret(self._ctx.tenant_id, secret),
                auth_mode=data.auth_mode.value,
                field_map=field_map,
                default_owner_id=data.default_owner_id,
                enabled=data.enabled,
            )
        )
        await self._sources.refresh(source)
        read = to_read(source)
        await self._log(
            AuditAction.CREATE,
            source,
            summary=f"Added lead source {source.name}",
            event="lead_source.created",
            payload={"name": source.name, "kind": source.kind, "auth_mode": source.auth_mode},
        )
        return LeadSourceSecret(**read.model_dump(), secret=secret)

    async def update(
        self, source_id: uuid.UUID, data: LeadSourceUpdate, *, expected_version: int
    ) -> LeadSourceRead:
        source = await self._require(source_id, lock=True)
        self._ensure_live(source)
        ensure_version(expected_version, source.version)
        changes = data.model_dump(exclude_unset=True)
        kind = str(changes.get("kind", source.kind))
        if changes.get("marketplace") is not None:
            self._check_marketplace(kind, changes["marketplace"])
        elif kind != LeadSourceKind.MARKETPLACE.value and source.marketplace is not None:
            changes["marketplace"] = None  # a source that is no longer a marketplace names none
        if "name" in changes:
            await self._check_name(changes["name"], exclude=source.id)
        if changes.get("default_owner_id") is not None:
            await self._check_owner(changes["default_owner_id"])
        before = _audit_view(to_read(source))
        for field, value in changes.items():
            if field == "field_map":
                value = {str(k): v for k, v in value.items()}
            setattr(source, field, value)
        source.version += 1
        source.updated_by = self._ctx.actor_id
        await self._sources.flush()
        await self._sources.refresh(source)
        read = to_read(source)
        diff = changes_between(before, _audit_view(read), fields=set(changes))
        await self._log(
            AuditAction.UPDATE,
            source,
            summary=f"Updated lead source {source.name}",
            event="lead_source.updated",
            payload={"fields": sorted(diff)},
            changes=diff,
        )
        return read

    async def archive(self, source_id: uuid.UUID) -> LeadSourceRead:
        """Its intake URL stops answering (404); enquiries its leads made stay as they are."""
        source = await self._require(source_id, lock=True)
        if source.archived_at is None:
            source.archived_at = clock.now()
            source.version += 1
            source.updated_by = self._ctx.actor_id
            await self._sources.flush()
            await self._sources.refresh(source)
            await self._log(
                AuditAction.ARCHIVE,
                source,
                summary=f"Archived lead source {source.name}",
                event="lead_source.archived",
                payload={"name": source.name},
            )
        return to_read(source)

    async def rotate_secret(self, source_id: uuid.UUID) -> LeadSecret:
        """A new signing secret, shown once; the old one stops working at once."""
        source = await self._require(source_id, lock=True)
        self._ensure_live(source)
        secret = new_secret()
        source.secret_encrypted = seal_secret(self._ctx.tenant_id, secret)
        source.version += 1
        source.updated_by = self._ctx.actor_id
        await self._sources.flush()
        await self._log(
            AuditAction.UPDATE,
            source,
            summary=f"Rotated the signing secret of lead source {source.name}",
            event="lead_source.secret_rotated",
            payload={"name": source.name},
            changes={"secret": {"from": "(hidden)", "to": "(new)"}},
        )
        return LeadSecret(secret=secret)

    # ------------------------------------------------------------ helpers

    async def _require(self, source_id: uuid.UUID, *, lock: bool = False) -> LeadSource:
        source = await self._sources.get_one(source_id, lock=lock)
        if source is None:
            raise NotFoundError(
                copy.LEADS["source_not_found"],
                context={"lead_source_id": str(source_id)},
                details={"code": "lead_source_not_found"},
            )
        return source

    @staticmethod
    def _ensure_live(source: LeadSource) -> None:
        if source.archived_at is not None:
            raise ConflictError(
                copy.RECORDS["subject_archived"], details={"code": "subject_archived"}
            )

    @staticmethod
    def _check_marketplace(kind: str, marketplace: str | None) -> None:
        if marketplace is not None and kind != LeadSourceKind.MARKETPLACE.value:
            raise UnprocessableError(
                copy.LEADS["marketplace_kind"], details={"code": "lead_marketplace_kind"}
            )

    async def _check_name(self, name: str, *, exclude: uuid.UUID | None = None) -> None:
        if await self._sources.name_taken(name, exclude=exclude):
            raise ConflictError(
                copy.LEADS["name_taken"].format(name=name),
                details={"code": "lead_source_name_taken"},
            )

    async def _check_owner(self, user_id: uuid.UUID | None) -> None:
        if user_id is None:
            return
        if user_id not in await self._members.by_ids([user_id]):
            raise UnprocessableError(
                copy.LEADS["owner_not_member"],
                details={"code": "lead_owner_not_member", "default_owner_id": str(user_id)},
            )

    async def _log(
        self,
        action: AuditAction,
        source: LeadSource,
        *,
        summary: str,
        event: str,
        payload: dict[str, Any],
        changes: dict[str, Any] | None = None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=LEAD_SUBJECT,
            subject_id=source.id,
            summary=summary,
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=LEAD_SUBJECT,
            subject_id=source.id,
            payload=payload,
        )
