"""KYC files of parties with their expiry, status and reminders (PTY-03i, PTY-13; ADR 0131).

Status is computed on the day (expired / expiring within 30 days / valid), never stored; a party's
KYC status is the worst of its live files. Files with an expiry date get reminder timers 60, 30, 7
and 0 days before it at 09:00 in the workspace's time zone, like registrations (ADR 0078 §4).
"""

from __future__ import annotations

import builtins
import uuid
from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.masters_constants import (
    KYC_EXPIRING_KINDS,
    KYC_EXPIRING_WITHIN_DAYS,
    KYC_EXPIRY_TIMER,
    KYC_REMINDER_DAYS,
    KycDocumentKind,
    KycStatus,
    PartyKycStatus,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.party import Party
from app.models.party_kyc import PartyKycDocument
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import PartyRepository
from app.repositories.party_kyc import PartyKycRepository
from app.repositories.reliability import TimerRepository
from app.schemas.pagination import Page
from app.schemas.party_kyc import (
    KycDocumentCreate,
    KycDocumentRead,
    KycDocumentUpdate,
    PartyKycRead,
)
from app.services.company_service import reminder_due
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "party"
KYC_SUBJECT = "party_kyc_document"
_RANK = {
    PartyKycStatus.NONE: 0,
    PartyKycStatus.VALID: 1,
    PartyKycStatus.EXPIRING: 2,
    PartyKycStatus.EXPIRED: 3,
}


def kyc_status(expires_on: date | None, today: date) -> tuple[KycStatus, int | None]:
    if expires_on is None:
        return KycStatus.VALID, None
    days = (expires_on - today).days
    if days < 0:
        return KycStatus.EXPIRED, days
    if days <= KYC_EXPIRING_WITHIN_DAYS:
        return KycStatus.EXPIRING, days
    return KycStatus.VALID, days


def party_kyc_status(statuses: builtins.list[KycStatus]) -> PartyKycStatus:
    """The worst state of the live files; `none` without files."""
    worst = PartyKycStatus.NONE
    for status in statuses:
        candidate = PartyKycStatus(status.value)
        if _RANK[candidate] > _RANK[worst]:
            worst = candidate
    return worst


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def kyc_reminder_key(document_id: uuid.UUID, expires_on: date, offset: int) -> str:
    return f"{KYC_EXPIRY_TIMER}:{document_id}:{expires_on.isoformat()}:{offset}"


class PartyKycService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        documents: PartyKycRepository,
        parties: PartyRepository,
        tenants: TenantRepository,
        timers: TimerRepository,
        audit: AuditRepository,
        events: EventRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._documents = documents
        self._parties = parties
        self._tenants = tenants
        self._timers = timers
        self._audit = audit
        self._events = events
        self._permissions = permissions

    async def for_party(
        self, party_id: uuid.UUID, *, include_archived: bool = False
    ) -> PartyKycRead:
        ensure_can_see_archived(self._permissions, include_archived)
        party = await self._party(party_id)
        rows = await self._documents.for_party(party.id, include_archived=include_archived)
        today = clock.now().date()
        items = [self._read(r, today, party.legal_name) for r in rows]
        status = party_kyc_status([i.status for i in items if i.archived_at is None])
        return PartyKycRead(
            party_id=party.id,
            kyc_status=status,
            kyc_status_label=copy.KYC_STATUS_LABELS[status.value],
            items=items,
        )

    async def list(
        self,
        *,
        status: KycStatus | None = None,
        party_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[KycDocumentRead]:
        """Files across parties, soonest expiry first: `expiring` (within 30 days, expired
        included) or `expired` for the compliance view."""
        today = clock.now().date()
        horizon = today + timedelta(days=KYC_EXPIRING_WITHIN_DAYS)
        before = valid_after = None
        if status is KycStatus.EXPIRING:
            before = horizon
        elif status is KycStatus.EXPIRED:
            before = today - timedelta(days=1)
        elif status is KycStatus.VALID:
            valid_after = horizon
        rows, next_cursor = await self._documents.expiring(
            before=before, party_id=party_id, cursor=cursor, limit=limit, valid_after=valid_after
        )
        names = await self._documents.party_names(list({r.party_id for r in rows}))
        items = [self._read(r, today, names.get(r.party_id)) for r in rows]
        return Page(items=items, next_cursor=next_cursor)

    async def get(self, party_id: uuid.UUID, document_id: uuid.UUID) -> KycDocumentRead:
        party = await self._party(party_id)
        row = await self._require(party.id, document_id)
        return self._read(row, clock.now().date(), party.legal_name)

    async def create(self, party_id: uuid.UUID, data: KycDocumentCreate) -> KycDocumentRead:
        party = await self._party(party_id, write=True)
        self._check_expiry(data.kind, data.expires_on)
        await self._check_document(data.document_id)
        row = await self._documents.add(
            PartyKycDocument(
                tenant_id=self._ctx.tenant_id,
                party_id=party.id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **data.model_dump() | {"kind": data.kind.value},
            )
        )
        await self._schedule(row)
        label = copy.KYC_KIND_LABELS[row.kind]
        await self._log(
            party,
            row,
            copy.KYC["added"].format(kind=label),
            "party_kyc.added",
            {
                f"kyc.{row.id}.{k}": {"from": None, "to": jsonable(getattr(row, k))}
                for k in ("kind", "number", "issued_on", "expires_on", "document_id")
                if getattr(row, k) is not None
            },
        )
        return self._read(row, clock.now().date(), party.legal_name)

    async def update(
        self,
        party_id: uuid.UUID,
        document_id: uuid.UUID,
        data: KycDocumentUpdate,
        *,
        expected_version: int,
    ) -> KycDocumentRead:
        party = await self._party(party_id, write=True)
        row = await self._require(party.id, document_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        changes = data.model_dump(exclude_unset=True)
        issued_on = changes.get("issued_on", row.issued_on)
        expires_on = changes.get("expires_on", row.expires_on)
        if issued_on and expires_on and expires_on < issued_on:
            raise UnprocessableError(copy.KYC["dates"], details={"code": "kyc_dates"})
        self._check_expiry(KycDocumentKind(row.kind), expires_on)
        if "document_id" in changes:
            await self._check_document(changes["document_id"])
        dates_changed = expires_on != row.expires_on
        diff: dict[str, Any] = {}
        for field, value in changes.items():
            if getattr(row, field) != value:
                diff[f"kyc.{row.id}.{field}"] = {
                    "from": jsonable(getattr(row, field)),
                    "to": jsonable(value),
                }
                setattr(row, field, value)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._documents.flush()
        await self._documents.refresh(row)
        if dates_changed:
            await self._timers.cancel_for_subject(KYC_SUBJECT, row.id)
            await self._schedule(row)
        if diff:
            await self._log(
                party,
                row,
                copy.KYC["updated"].format(kind=copy.KYC_KIND_LABELS[row.kind]),
                "party_kyc.updated",
                diff,
            )
        return self._read(row, clock.now().date(), party.legal_name)

    async def archive(
        self, party_id: uuid.UUID, document_id: uuid.UUID, *, expected_version: int
    ) -> None:
        party = await self._party(party_id, write=True)
        row = await self._require(party.id, document_id, lock=True)
        ensure_not_archived(row.archived_at)
        ensure_version(expected_version, row.version)
        row.archived_at = clock.now()
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._documents.flush()
        await self._timers.cancel_for_subject(KYC_SUBJECT, row.id)
        await self._log(
            party,
            row,
            copy.KYC["archived"].format(kind=copy.KYC_KIND_LABELS[row.kind]),
            "party_kyc.archived",
            {f"kyc.{row.id}.archived_at": {"from": None, "to": jsonable(row.archived_at)}},
        )

    # ---------------------------------------------------------------- helpers

    async def _schedule(self, row: PartyKycDocument) -> None:
        """Reminder timers before the expiry date; one right away when it is already past the
        last reminder (expired, or expiring today)."""
        if row.expires_on is None or row.archived_at is not None:
            return
        tenant = await self._tenants.get(self._ctx.tenant_id)
        zone = _zone(tenant.timezone if tenant is not None else None)
        now = clock.now()
        scheduled = 0
        for offset in KYC_REMINDER_DAYS:
            due = reminder_due(row.expires_on, offset, zone)
            if due <= now:
                continue
            await self._timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=KYC_EXPIRY_TIMER,
                subject_type=KYC_SUBJECT,
                subject_id=row.id,
                due_at=due,
                payload={"offset": offset, "expires_on": row.expires_on.isoformat()},
                dedupe_key=kyc_reminder_key(row.id, row.expires_on, offset),
                rearm=True,
            )
            scheduled += 1
        if scheduled == 0:
            await self._timers.schedule(
                tenant_id=self._ctx.tenant_id,
                kind=KYC_EXPIRY_TIMER,
                subject_type=KYC_SUBJECT,
                subject_id=row.id,
                due_at=now,
                payload={"offset": 0, "expires_on": row.expires_on.isoformat()},
                dedupe_key=kyc_reminder_key(row.id, row.expires_on, 0),
                rearm=True,
            )

    @staticmethod
    def _check_expiry(kind: KycDocumentKind, expires_on: date | None) -> None:
        if kind in KYC_EXPIRING_KINDS and expires_on is None:
            raise UnprocessableError(
                copy.KYC["expiry_required"].format(kind=copy.KYC_KIND_LABELS[kind.value].lower()),
                details={"code": "kyc_expiry_required"},
            )

    async def _check_document(self, document_id: uuid.UUID | None) -> None:
        if document_id is not None and not await self._documents.document_exists(document_id):
            raise UnprocessableError(
                copy.KYC["document_not_found"], details={"code": "kyc_document_not_found"}
            )

    async def _party(self, party_id: uuid.UUID, *, write: bool = False) -> Party:
        party = await self._parties.get(party_id)
        if party is None:
            raise NotFoundError("Party not found.", context={"party_id": str(party_id)})
        if write:
            if party.merged_into_id is not None:
                raise ConflictError(
                    copy.PARTY_MERGE["merged"],
                    details={"code": "party_merged", "merged_into_id": str(party.merged_into_id)},
                )
            ensure_not_archived(party.archived_at)
        return party

    async def _require(
        self, party_id: uuid.UUID, document_id: uuid.UUID, *, lock: bool = False
    ) -> PartyKycDocument:
        row = await self._documents.get_for_party(party_id, document_id, lock=lock)
        if row is None:
            raise NotFoundError(copy.KYC["not_found"], context={"id": str(document_id)})
        return row

    @staticmethod
    def _read(row: PartyKycDocument, today: date, party_name: str | None) -> KycDocumentRead:
        status, days = kyc_status(row.expires_on, today)
        read = KycDocumentRead.model_validate(row)
        read.party_name = party_name
        read.kind_label = copy.KYC_KIND_LABELS.get(row.kind, row.kind)
        read.status = status
        read.status_label = copy.KYC_STATUS_LABELS[status.value]
        read.days_to_expiry = days
        return read

    async def _log(
        self,
        party: Party,
        row: PartyKycDocument,
        summary: str,
        event: str,
        changes: dict[str, Any],
    ) -> None:
        # On the party's history, like its contacts (ADR 0075 §6).
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=party.id,
            summary=summary[:500],
            changes=changes or None,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=party.id,
            payload={"kyc_document_id": str(row.id), "kind": row.kind},
        )
