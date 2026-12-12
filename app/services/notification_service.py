"""My notifications and my notification preferences (SH-05, SH-07), and the daily digest.

The digest is a `notification.digest` timer per member, due at the member's chosen local hour (the
member's time zone, else the workspace's). When it fires it emails a summary of the member's unread
notifications from the last day through the outbox, then schedules the next one. A timer left over
from an earlier setting (digest turned off, hour changed) does nothing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.config import get_settings
from app.core.constants import AuditAction
from app.core.exceptions import NotFoundError
from app.core.http import ensure_version
from app.core.localization import copy_language, english
from app.core.record_constants import (
    DIGEST_EMAIL_SUBJECT,
    NOTIFICATION_EMAIL_KIND,
    NotificationKind,
    RecordTimer,
)
from app.core.tenancy import TenantContext
from app.models.notification import NotificationPreference
from app.repositories.activity import AuditRepository
from app.repositories.identity import TenantRepository
from app.repositories.notification import NotificationPreferenceRepository, NotificationRepository
from app.repositories.records import MemberDirectory
from app.repositories.reliability import OutboxRepository, TimerRepository
from app.schemas.notification import (
    KindPreferenceRead,
    NotificationPage,
    NotificationPreferencesRead,
    NotificationPreferencesWrite,
    NotificationRead,
    ReadAllResult,
)
from app.services.notification_prefs import channels_for, push_enabled

PREFERENCES_SUBJECT = "notification_preferences"
DIGEST_SUBJECT = DIGEST_EMAIL_SUBJECT
DIGEST_MAX_ITEMS = 50


def _zone(name: str | None) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def next_digest_at(now: datetime, hour: int, zone: ZoneInfo) -> datetime:
    """The next moment it is `hour`:00 in `zone`, strictly after `now` (UTC result)."""
    local = now.astimezone(zone)
    candidate = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if candidate <= local:
        candidate = (candidate + timedelta(days=1)).replace(hour=hour)
    return candidate.astimezone(UTC)


class NotificationService:
    def __init__(
        self,
        ctx: TenantContext,
        user_id: uuid.UUID,
        notifications: NotificationRepository,
        preferences: NotificationPreferenceRepository,
        members: MemberDirectory,
        tenants: TenantRepository,
        timers: TimerRepository,
        outbox: OutboxRepository,
        audit: AuditRepository,
    ) -> None:
        self._ctx = ctx
        self._user = user_id
        self._n = notifications
        self._prefs = preferences
        self._members = members
        self._tenants = tenants
        self._timers = timers
        self._outbox = outbox
        self._audit = audit

    # ---------------------------------------------------------------- my notifications

    async def list(
        self, *, unread: bool | None, cursor: str | None, limit: int | None
    ) -> NotificationPage:
        rows, next_cursor = await self._n.for_recipient(
            self._user, unread=unread, cursor=cursor, limit=limit
        )
        return NotificationPage(
            items=[NotificationRead.model_validate(r) for r in rows],
            next_cursor=next_cursor,
            unread_count=await self._n.unread_count(self._user),
        )

    async def mark_read(self, notification_id: uuid.UUID) -> NotificationRead:
        row = await self._n.get_for(notification_id, self._user)
        if row is None:
            raise NotFoundError(copy.NOTIFICATIONS["not_found"])
        if row.read_at is None:
            row.read_at = clock.now()
            await self._n.flush()
        return NotificationRead.model_validate(row)

    async def mark_all_read(self) -> ReadAllResult:
        return ReadAllResult(marked=await self._n.mark_all_read(self._user, now=clock.now()))

    # ---------------------------------------------------------------- preferences

    async def preferences(self) -> NotificationPreferencesRead:
        return self._read(await self._prefs.for_user(self._user))

    async def put_preferences(
        self, data: NotificationPreferencesWrite, *, expected_version: int | None
    ) -> NotificationPreferencesRead:
        row = await self._prefs.for_user(self._user, lock=True)
        channels = {k.value: v.model_dump(exclude_none=True) for k, v in data.channels.items()}
        if row is None:
            if expected_version is not None:
                ensure_version(expected_version, 0)
            before: dict[str, object] = {}
            row = await self._prefs.add(
                NotificationPreference(
                    tenant_id=self._ctx.tenant_id,
                    user_id=self._user,
                    channels=channels,
                    daily_digest=data.daily_digest,
                    digest_hour=data.digest_hour,
                )
            )
        else:
            if expected_version is not None:
                ensure_version(expected_version, row.version)
            before = {
                "channels": row.channels,
                "daily_digest": row.daily_digest,
                "digest_hour": row.digest_hour,
            }
            row.channels = channels
            row.daily_digest = data.daily_digest
            row.digest_hour = data.digest_hour
            row.version += 1
            await self._prefs.flush()
        after = {
            "channels": channels,
            "daily_digest": data.daily_digest,
            "digest_hour": data.digest_hour,
        }
        changes = {
            k: {"from": before.get(k), "to": v} for k, v in after.items() if before.get(k) != v
        }
        if changes:
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE,
                subject_type=PREFERENCES_SUBJECT,
                subject_id=row.id,
                summary=english(copy.NOTIFICATIONS, "preferences_updated"),  # shared log: English
                changes=changes,
            )
        if row.daily_digest:
            await self._schedule_digest(row)
        return self._read(row)

    def _read(self, row: NotificationPreference | None) -> NotificationPreferencesRead:
        kinds = []
        for kind in NotificationKind:
            in_app, email = channels_for(row, kind)
            kinds.append(
                KindPreferenceRead(
                    kind=kind,
                    label=copy.NOTIFICATION_KIND_LABELS[kind.value],
                    in_app=in_app,
                    email=email,
                    push=push_enabled(row, kind),
                )
            )
        return NotificationPreferencesRead(
            kinds=kinds,
            daily_digest=row.daily_digest if row else False,
            digest_hour=row.digest_hour if row else 8,
            email_available=get_settings().mailer_provider != "none",
            push_available=get_settings().web_push_enabled,
            version=row.version if row else 0,
        )

    # ---------------------------------------------------------------- digest

    async def _zone_for(self, user_id: uuid.UUID) -> ZoneInfo:
        member = (await self._members.by_ids([user_id])).get(user_id)
        zone = _zone(member.timezone if member else None)
        if zone is None:
            tenant = await self._tenants.get(self._ctx.tenant_id)
            zone = _zone(tenant.timezone if tenant else None)
        return zone or ZoneInfo("UTC")

    async def _schedule_digest(self, pref: NotificationPreference) -> None:
        due = next_digest_at(clock.now(), pref.digest_hour, await self._zone_for(pref.user_id))
        await self._timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=RecordTimer.NOTIFICATION_DIGEST.value,
            subject_type=DIGEST_SUBJECT,
            subject_id=pref.user_id,
            due_at=due,
            payload={"digest_hour": pref.digest_hour},
            dedupe_key=f"{RecordTimer.NOTIFICATION_DIGEST.value}:{pref.user_id}:{int(due.timestamp())}",
        )

    async def send_digest(
        self, user_id: uuid.UUID, *, due_at: datetime, digest_hour: int | None
    ) -> int:
        """The digest timer fired: email the summary (if anything is unread) and plan the next
        one. Returns how many notifications the email listed."""
        pref = await self._prefs.for_user(user_id)
        if pref is None or not pref.daily_digest or pref.digest_hour != digest_hour:
            return 0
        member = (await self._members.by_ids([user_id])).get(user_id)
        if member is None:
            return 0
        await self._schedule_digest(pref)
        if get_settings().mailer_provider == "none":
            return 0
        rows = await self._n.unread_since(
            user_id, since=due_at - timedelta(days=1), limit=DIGEST_MAX_ITEMS
        )
        if not rows:
            return 0
        # --- #338 languages: in the member's own language (ADR 0419).
        with copy_language(member.language):
            subject = copy.NOTIFICATIONS["digest_subject"].format(count=len(rows))
            lines = [copy.NOTIFICATIONS["digest_intro"], ""]
            lines += [copy.NOTIFICATIONS["digest_line"].format(title=r.title) for r in rows]
            lines += ["", copy.NOTIFICATIONS["email_footer"]]
        await self._outbox.enqueue(
            tenant_id=self._ctx.tenant_id,
            kind=NOTIFICATION_EMAIL_KIND,
            payload={
                "to": member.email,
                "subject": subject,
                "body_text": "\n".join(lines),
                "summary": subject,
            },
            idempotency_key=f"digest:{user_id}:{int(due_at.timestamp())}",
            now=clock.now(),
            subject_type=DIGEST_SUBJECT,
            subject_id=user_id,
        )
        return len(rows)
