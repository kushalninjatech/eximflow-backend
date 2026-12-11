"""The company behind the workspace: brand images and registrations (SET-02/03, ONB-01;
ADR 0078).

Registration numbers are validated by the country pack of the issuing country (hard rule 9);
expiring registrations get reminder timers whose handler raises a task and a notification event.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.clients.scanning.base import VirusScanner
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.access_constants import (
    REGISTRATION_EXPIRY_TIMER,
    REGISTRATION_REMINDER_DAYS,
    RegistrationStatus,
)
from app.core.constants import AuditAction, TimerStatus
from app.core.copy import company_primary as _company_primary  # noqa: F401  (#949 copy keys)
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.images import ImageRules
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.company import CompanyRegistration
from app.models.tenant import Tenant
from app.packs.base import RegistrationType
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import CompanyRegistrationRepository
from app.repositories.entity import (
    LegalEntityRepository,
    LocationRepository,
    current_entity_id,
)
from app.repositories.identity import TenantRepository
from app.repositories.reliability import TimerRepository
from app.schemas.company import (
    BrandImageRead,
    BrandRead,
    RegistrationCreate,
    RegistrationRead,
    RegistrationTypeRead,
    RegistrationTypes,
    RegistrationUpdate,
)
from app.schemas.pagination import Page
from app.services.brand_images import SIGNED_URL_TTL, load_image, store_image
from app.services.entity_support import resolve_entity
from app.services.record_support import ensure_can_see_archived

SUBJECT = "company_registration"
EXPIRING_WITHIN_DAYS = 30
# Reminders fire at this local hour in the workspace's time zone.
REMINDER_HOUR = 9


@dataclass(frozen=True)
class BrandSettings:
    logo_max_bytes: int = 512 * 1024
    letterhead_max_bytes: int = 2 * 1024 * 1024


def registration_status(
    valid_from: date | None, valid_to: date | None, today: date
) -> tuple[RegistrationStatus, int | None]:
    days = (valid_to - today).days if valid_to is not None else None
    if valid_from is not None and valid_from > today:
        return RegistrationStatus.NOT_YET_VALID, days
    if days is not None and days < 0:
        return RegistrationStatus.EXPIRED, days
    if days is not None and days <= EXPIRING_WITHIN_DAYS:
        return RegistrationStatus.EXPIRING, days
    return RegistrationStatus.ACTIVE, days


def registration_read(reg: CompanyRegistration, warning: str | None = None) -> RegistrationRead:
    """A registration as the API shows it: type name from its pack, status on today's date."""
    status, days = registration_status(reg.valid_from, reg.valid_to, clock.now().date())
    read = RegistrationRead.model_validate(reg)
    rtype = get_pack(reg.country).registration_type(reg.type_code)
    read.type_name = rtype.name if rtype is not None else reg.type_code
    read.status = status
    read.days_to_expiry = days
    read.warning = warning
    return read


def reminder_key(registration_id: uuid.UUID, valid_to: date, offset: int) -> str:
    return f"{REGISTRATION_EXPIRY_TIMER}:{registration_id}:{valid_to.isoformat()}:{offset}"


def reminder_due(valid_to: date, offset: int, zone: ZoneInfo) -> datetime:
    local = datetime.combine(valid_to - timedelta(days=offset), time(REMINDER_HOUR), tzinfo=zone)
    return local.astimezone(UTC)


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


class CompanyService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        tenants: TenantRepository,
        registrations: CompanyRegistrationRepository,
        timers: TimerRepository,
        audit: AuditRepository,
        events: EventRepository,
        storage: ObjectStorage,
        scanner: VirusScanner,
        settings: BrandSettings | None = None,
        permissions: frozenset[Permission] = frozenset(),
        entities: LegalEntityRepository | None = None,
        locations: LocationRepository | None = None,
    ) -> None:
        self._ctx = ctx
        self._entities = entities
        self._locations = locations
        self._tenants = tenants
        self._registrations = registrations
        self._timers = timers
        self._audit = audit
        self._events = events
        self._storage = storage
        self._scanner = scanner
        self._settings = settings or BrandSettings()
        self._permissions = permissions

    # ================================================================ brand images

    async def brand(self) -> BrandRead:
        tenant = await self._tenant()
        return BrandRead(
            logo=await self._image_read("logo", tenant.logo_key),
            letterhead=await self._image_read("letterhead", tenant.letterhead_key),
        )

    async def put_logo(self, data: bytes) -> BrandImageRead:
        rules = ImageRules(max_bytes=self._settings.logo_max_bytes, min_side=16, max_side=4000)
        return await self._put_brand("logo", data, rules)

    async def put_letterhead(self, data: bytes) -> BrandImageRead:
        rules = ImageRules(
            max_bytes=self._settings.letterhead_max_bytes, min_side=100, max_side=6000
        )
        return await self._put_brand("letterhead", data, rules)

    async def _put_brand(self, kind: str, data: bytes, rules: ImageRules) -> BrandImageRead:
        tenant = await self._tenant()
        stored = await store_image(
            self._ctx, self._storage, self._scanner, data, rules=rules, prefix=f"brand/{kind}"
        )
        attr = f"{kind}_key"
        previous = getattr(tenant, attr)
        setattr(tenant, attr, stored.key)
        await self._tenants.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type="tenant",
            subject_id=tenant.id,
            summary=copy.COMPANY[f"{kind}_updated"],
            changes={kind: {"from": previous is not None, "to": True}},
        )
        await self._events.append(
            self._ctx,
            type=f"workspace.{kind}_updated",
            subject_type="tenant",
            subject_id=tenant.id,
            payload={"width": stored.info.width, "height": stored.info.height},
        )
        return BrandImageRead(
            kind=kind,
            mime_type=stored.info.mime_type,
            width=stored.info.width,
            height=stored.info.height,
            url=await self._storage.signed_url(self._ctx, stored.key, SIGNED_URL_TTL),
        )

    async def _image_read(self, kind: str, key: str | None) -> BrandImageRead | None:
        loaded = await load_image(self._ctx, self._storage, key)
        if loaded is None or key is None:
            return None
        _, info = loaded
        return BrandImageRead(
            kind=kind,
            mime_type=info.mime_type,
            width=info.width,
            height=info.height,
            url=await self._storage.signed_url(self._ctx, key, SIGNED_URL_TTL),
        )

    # ================================================================ registrations

    async def registration_types(self, country: str | None) -> RegistrationTypes:
        code = country or (await self._tenant()).country
        pack = get_pack(code)
        return RegistrationTypes(
            country=code,
            pack=pack.code,
            types=[
                RegistrationTypeRead(
                    code=t.code,
                    name=t.name,
                    hint=t.hint,
                    expires=t.expires,
                    multiple=t.multiple,
                    on_trade_documents=t.on_trade_documents,
                )
                for t in pack.registration_types()
            ],
        )

    async def list_registrations(
        self,
        *,
        type_code: str | None = None,
        country: str | None = None,
        expiring_within_days: int | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
        entity_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> Page[RegistrationRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        before = (
            clock.now().date() + timedelta(days=expiring_within_days)
            if expiring_within_days is not None
            else None
        )
        rows, next_cursor = await self._registrations.search(
            type_code=type_code.upper() if type_code else None,
            country=country,
            expiring_before=before,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
            entity_id=entity_id,
            location_id=location_id,
        )
        return Page(items=[self._read(r) for r in rows], next_cursor=next_cursor)

    async def get_registration(self, registration_id: uuid.UUID) -> RegistrationRead:
        return self._read(await self._require(registration_id))

    async def create_registration(self, data: RegistrationCreate) -> RegistrationRead:
        tenant = await self._tenant()
        entity_id, location_country = await self._owner_of(data.entity_id, data.location_id)
        country = data.country or location_country or tenant.country
        rtype = self._type(country, data.type_code)
        number, warning = self._validate(country, rtype, data.number)
        if rtype.expires and data.valid_to is None:
            raise UnprocessableError(
                copy.COMPANY["registration_expiry_required"].format(name=rtype.name),
                details={"code": "registration_expiry_required"},
            )
        await self._check_document(data.document_id)
        await self._check_unique(
            country,
            rtype,
            number,
            exclude=None,
            entity_id=entity_id,
            location_id=data.location_id,
        )
        if data.is_primary:
            self._require_gstin_for_primary(rtype)
            await self._unmark_primary(
                entity_id=entity_id or current_entity_id(), country=country, rtype=rtype
            )
        reg = await self._registrations.add(
            CompanyRegistration(
                tenant_id=self._ctx.tenant_id,
                entity_id=entity_id,
                location_id=data.location_id,
                country=country,
                type_code=rtype.code,
                number=number,
                issuer=data.issuer,
                scope=data.scope,
                valid_from=data.valid_from,
                valid_to=data.valid_to,
                document_id=data.document_id,
                print_on_documents=(
                    data.print_on_documents
                    if data.print_on_documents is not None
                    else rtype.on_trade_documents
                ),
                is_primary=data.is_primary,
                notes=data.notes,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._schedule_reminders(reg, tenant)
        summary = copy.COMPANY["registration_added"].format(name=rtype.name, number=number)
        await self._log(AuditAction.CREATE, reg, summary, "registration.created", None)
        return self._read(reg, warning)

    async def update_registration(
        self, registration_id: uuid.UUID, data: RegistrationUpdate, *, expected_version: int
    ) -> RegistrationRead:
        reg = await self._require(registration_id, lock=True)
        ensure_version(expected_version, reg.version)
        rtype = self._type(reg.country, reg.type_code)
        before = self._read(reg).model_dump(mode="json")
        changes = data.model_dump(exclude_unset=True)
        warning = None
        if "number" in changes:
            changes["number"], warning = self._validate(reg.country, rtype, changes["number"])
            if changes["number"] != reg.number:
                await self._check_unique(
                    reg.country,
                    rtype,
                    changes["number"],
                    exclude=reg.id,
                    entity_id=reg.entity_id,
                    location_id=reg.location_id,
                )
        if "document_id" in changes:
            await self._check_document(changes["document_id"])
        valid_from = changes.get("valid_from", reg.valid_from)
        valid_to = changes.get("valid_to", reg.valid_to)
        if valid_from and valid_to and valid_to < valid_from:
            raise UnprocessableError(
                copy.COMPANY["registration_dates"], details={"code": "registration_dates"}
            )
        if rtype.expires and valid_to is None:
            raise UnprocessableError(
                copy.COMPANY["registration_expiry_required"].format(name=rtype.name),
                details={"code": "registration_expiry_required"},
            )
        dates_changed = valid_to != reg.valid_to
        if changes.get("is_primary") is None:
            changes.pop("is_primary", None)
        elif changes["is_primary"]:
            self._require_gstin_for_primary(rtype)
            if not reg.is_primary:
                await self._unmark_primary(
                    entity_id=reg.entity_id, country=reg.country, rtype=rtype, except_id=reg.id
                )
        for field, value in changes.items():
            setattr(reg, field, value)
        reg.version += 1
        reg.updated_by = self._ctx.actor_id
        await self._registrations.flush()
        await self._registrations.refresh(reg)
        if dates_changed:
            await self._timers.cancel_for_subject(SUBJECT, reg.id)
            await self._schedule_reminders(reg, await self._tenant())
        read = self._read(reg, warning)
        diff = changes_between(before, read.model_dump(mode="json"), fields=changes)
        if diff:
            summary = copy.COMPANY["registration_updated"].format(
                name=rtype.name, number=reg.number
            )
            await self._log(AuditAction.UPDATE, reg, summary, "registration.updated", diff)
        return read

    async def archive_registration(
        self, registration_id: uuid.UUID, *, expected_version: int
    ) -> None:
        reg = await self._require(registration_id, lock=True)
        ensure_version(expected_version, reg.version)
        reg.archived_at = clock.now()
        reg.version += 1
        reg.updated_by = self._ctx.actor_id
        await self._registrations.flush()
        await self._timers.cancel_for_subject(SUBJECT, reg.id)
        name = self._type_name(reg.country, reg.type_code)
        summary = copy.COMPANY["registration_archived"].format(name=name, number=reg.number)
        await self._log(AuditAction.DELETE, reg, summary, "registration.archived", None)

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def _require_gstin_for_primary(rtype: RegistrationType) -> None:
        if rtype.code != "GSTIN":
            raise UnprocessableError(
                copy.COMPANY["primary_only_for_gstin"],
                details={"code": "primary_only_for_gstin"},
            )

    async def _unmark_primary(
        self,
        *,
        entity_id: Any,
        country: str,
        rtype: RegistrationType,
        except_id: uuid.UUID | None = None,
    ) -> None:
        """Unmark the other primary registrations of the type and audit each one."""
        lost = await self._registrations.clear_primary(
            entity_id=entity_id,
            country=country,
            type_code=rtype.code,
            except_id=except_id,
            updated_by=self._ctx.actor_id,
        )
        for other in lost:
            summary = copy.COMPANY["registration_unmarked_primary"].format(
                name=rtype.name, number=other.number
            )
            await self._log(
                AuditAction.UPDATE,
                other,
                summary,
                "registration.updated",
                {"is_primary": {"from": True, "to": False}},
            )

    def _type(self, country: str, type_code: str) -> RegistrationType:
        pack = get_pack(country)
        rtype = pack.registration_type(type_code)
        if rtype is None:
            result = pack.validate_registration(type_code, "x")
            raise UnprocessableError(
                result.message or type_code,
                details={
                    "code": "registration_type_unknown",
                    "allowed": [t.code for t in pack.registration_types()],
                },
            )
        return rtype

    def _type_name(self, country: str, type_code: str) -> str:
        rtype = get_pack(country).registration_type(type_code)
        return rtype.name if rtype is not None else type_code

    @staticmethod
    def _validate(country: str, rtype: RegistrationType, raw: str) -> tuple[str, str | None]:
        result = rtype.validate(raw)
        if not result.ok or result.value is None:
            raise UnprocessableError(
                copy.COMPANY["registration_invalid"].format(message=result.message or rtype.name),
                details={
                    "code": "registration_invalid",
                    "validation": result.code.value if result.code else None,
                    "country": country,
                    "type_code": rtype.code,
                },
            )
        warning = result.warnings[0].message if result.warnings else None
        return result.value, warning

    async def _owner_of(
        self, entity_id: uuid.UUID | None, location_id: uuid.UUID | None
    ) -> tuple[uuid.UUID | None, str | None]:
        """The entity a new registration belongs to and the country of its location: a
        location's registration belongs to the location's entity (ADR 0130 §6)."""
        if location_id is not None and self._locations is not None:
            location = await self._locations.get_live(location_id)
            if location is None or (entity_id is not None and location.entity_id != entity_id):
                raise UnprocessableError(
                    copy.LOCATIONS["invalid"], details={"code": "location_invalid"}
                )
            return location.entity_id, location.country
        if self._entities is None:
            return entity_id, None
        return await resolve_entity(self._entities, entity_id), None

    async def _check_unique(
        self,
        country: str,
        rtype: RegistrationType,
        number: str,
        *,
        exclude: uuid.UUID | None,
        entity_id: uuid.UUID | None = None,
        location_id: uuid.UUID | None = None,
    ) -> None:
        live = await self._registrations.live_of_type(country, rtype.code, exclude=exclude)
        if any(r.number == number for r in live):
            raise ConflictError(
                copy.COMPANY["registration_duplicate"].format(name=rtype.name),
                details={"code": "registration_duplicate"},
            )
        # Single-instance types (an IEC, a TRN) are single per entity and location.
        if entity_id is not None:
            live = await self._registrations.live_of_type(
                country, rtype.code, exclude=exclude, entity_id=entity_id, location_id=location_id
            )
        if live and not rtype.multiple and exclude is None:
            raise ConflictError(
                copy.COMPANY["registration_single"].format(name=rtype.name),
                details={"code": "registration_single", "existing_id": str(live[0].id)},
            )

    async def _check_document(self, document_id: uuid.UUID | None) -> None:
        if document_id is not None and not await self._registrations.document_exists(document_id):
            raise UnprocessableError(
                copy.COMPANY["registration_document_not_found"],
                details={"code": "registration_document_not_found"},
            )

    async def _schedule_reminders(self, reg: CompanyRegistration, tenant: Tenant) -> None:
        if reg.valid_to is None or reg.archived_at is not None:
            return
        zone = _zone(tenant.timezone)
        now = clock.now()
        scheduled = 0
        for offset in REGISTRATION_REMINDER_DAYS:
            due = reminder_due(reg.valid_to, offset, zone)
            if due <= now:
                continue
            payload = {"offset": offset, "valid_to": reg.valid_to.isoformat()}
            timer = await self._timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=REGISTRATION_EXPIRY_TIMER,
                subject_type=SUBJECT,
                subject_id=reg.id,
                due_at=due,
                payload=payload,
                dedupe_key=reminder_key(reg.id, reg.valid_to, offset),
            )
            if timer.status == TimerStatus.CANCELLED.value:
                # The expiry date went back to one whose reminders were cancelled: re-arm them
                # (a future reminder never fired, so no task exists for it yet).
                timer.status = TimerStatus.PENDING.value
                timer.due_at = due
                timer.payload = payload
                timer.attempts = 0
                timer.last_error = None
                await self._timers.flush()
            scheduled += 1
        if scheduled == 0:
            # Already past its last reminder (expired, or expiring today): remind now.
            await self._timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=REGISTRATION_EXPIRY_TIMER,
                subject_type=SUBJECT,
                subject_id=reg.id,
                due_at=now,
                payload={"offset": 0, "valid_to": reg.valid_to.isoformat()},
                dedupe_key=reminder_key(reg.id, reg.valid_to, 0),
            )

    async def _require(
        self, registration_id: uuid.UUID, *, lock: bool = False
    ) -> CompanyRegistration:
        reg = await self._registrations.get_live(registration_id, lock=lock)
        if reg is None:
            raise NotFoundError(
                copy.COMPANY["registration_not_found"],
                context={"registration_id": str(registration_id)},
            )
        return reg

    async def _tenant(self) -> Tenant:
        tenant = await self._tenants.get(self._ctx.tenant_id)
        if tenant is None:
            raise NotFoundError("Workspace not found.")
        return tenant

    def _read(self, reg: CompanyRegistration, warning: str | None = None) -> RegistrationRead:
        return registration_read(reg, warning)

    async def _log(
        self,
        action: AuditAction,
        reg: CompanyRegistration,
        summary: str,
        event: str,
        changes: dict[str, Any] | None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=reg.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=reg.id,
            payload={
                "type_code": reg.type_code,
                "country": reg.country,
                "valid_to": reg.valid_to.isoformat() if reg.valid_to else None,
            },
        )
