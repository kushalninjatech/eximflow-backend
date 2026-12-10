"""Operator emails (#712): an instant notice for each new sign-up and the Monday platform digest.

Both go to every active platform operator at their own address, as `operator.email` outbox items
in the platform workspace's outbox (ADR 0076: only the dispatcher calls the mailer). That kind is
used rather than `notification.email` because the notification sender's send-time check requires
the recipient to be an active member of the outbox's workspace, which operators are not;
`OperatorEmailSender` sends to the payload's address and only from the platform workspace (ADR
0705). Plain text; counts, names the workspaces gave themselves and amounts only, never customer
content (#708's rule). Idempotent by key, so a retry or a resumed sign-up sends nothing twice.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, timedelta
from decimal import Decimal

from app.core import clock, copy
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.logging import get_logger
from app.core.platform_ops_constants import (
    OPERATOR_EMAIL_KIND,
    PLATFORM_TENANT_ID,
    PlatformHold,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.repositories.identity import TenantRepository, UserRepository
from app.repositories.operator_mail import OperatorMailRepository
from app.repositories.platform_ops import PlatformOpsRepository
from app.repositories.reliability import OutboxRepository
from app.services.ops_insights_service import OpsInsightsService

log = get_logger("operator_mail")

ZERO = Decimal(0)
TOP_N = 10
MAX_LISTED = 20
MAX_ROWS = 5000
# A notice for a workspace older than this is not a new sign-up (a late replay of its request).
FRESH_FOR = timedelta(days=1)
SUBJECT = "operator_mail"


@dataclass(frozen=True)
class DigestData:
    week_start: date
    week_end: date
    workspaces: int
    signups: int
    active_7d: int
    credits_used: Decimal
    cost_usd: Decimal
    top_by_credits: list[tuple[str, Decimal]]
    stalled: list[str]
    near_zero: list[str]
    exhausted: list[str]
    inactive: list[str]
    open_requests: int


def _number(value: Decimal, places: int, *, keep_zeros: bool = False) -> str:
    text = f"{value.quantize(Decimal(1).scaleb(-places)):,f}"
    if keep_zeros or "." not in text:
        return text
    return text.rstrip("0").rstrip(".")


def _line(value: str) -> str:
    """One line, so a name can never add header or body lines."""
    return " ".join(value.split())


def _section(title: str, names: Sequence[str]) -> str:
    out = [f"{title} ({len(names)})"]
    if not names:
        out.append(copy.OPERATOR_MAIL["digest_none"])
    out += [f"- {_line(n)}" for n in names[:MAX_LISTED]]
    if len(names) > MAX_LISTED:
        out.append(copy.OPERATOR_MAIL["digest_more"].format(count=len(names) - MAX_LISTED))
    return "\n".join(out) + "\n"


def digest_text(data: DigestData) -> tuple[str, str]:
    """(subject, body) of the weekly digest. Pure."""
    m = copy.OPERATOR_MAIL
    credits = _number(data.credits_used, 2)
    cost = _number(data.cost_usd, 2, keep_zeros=True)
    subject = m["digest_subject"].format(signups=data.signups, credits=credits, cost=cost)
    parts = [
        m["digest_head"].format(
            start=f"{data.week_start:%d %b %Y}", end=f"{data.week_end:%d %b %Y}"
        )
    ]
    empty = (
        data.workspaces == 0
        and data.signups == 0
        and data.active_7d == 0
        and data.credits_used == 0
        and data.cost_usd == 0
        and data.open_requests == 0
        and not (
            data.top_by_credits or data.stalled or data.near_zero or data.exhausted or data.inactive
        )
    )
    if empty:
        parts.append(m["digest_empty"])
        parts.append(m["digest_footer"])
        return subject, "\n".join(parts)
    parts.append(
        m["digest_totals"].format(
            workspaces=f"{data.workspaces:,}",
            signups=f"{data.signups:,}",
            active=f"{data.active_7d:,}",
            credits=credits,
            cost=cost,
            requests=f"{data.open_requests:,}",
        )
    )
    top = [f"{_line(name)}: {_number(used, 2)} credits" for name, used in data.top_by_credits]
    parts.append(_section(m["digest_top"], top))
    parts.append(_section(m["digest_stalled"], data.stalled))
    parts.append(_section(m["digest_near_zero"], data.near_zero))
    parts.append(_section(m["digest_exhausted"], data.exhausted))
    parts.append(_section(m["digest_inactive"], data.inactive))
    parts.append(m["digest_footer"])
    return subject, "\n".join(parts)


def _platform_ctx() -> TenantContext:
    return TenantContext(tenant_id=PLATFORM_TENANT_ID, actor_type=ActorType.SYSTEM)


class OperatorMailService:
    def __init__(self, sessions: SessionMaker, settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings

    async def recipients(self) -> list[tuple[uuid.UUID, str]]:
        """(user id, email) of every active operator, both roles."""
        async with system_session(self._sessions) as s:
            rows = await PlatformOpsRepository(s).list_operators()
        return [(user.id, user.email) for _op, user in rows if user.email]

    async def _enqueue(
        self,
        mails: Sequence[tuple[str, dict[str, str]]],
        *,
        subject_id: uuid.UUID | None = None,
    ) -> int:
        """Enqueue (idempotency key, payload) items in the platform outbox; how many were new."""
        if not mails:
            return 0
        keys = [k for k, _p in mails]
        now = clock.now()
        async with tenant_session(_platform_ctx(), self._sessions) as s:
            found = await OperatorMailRepository(s).existing_keys(keys)
            repo = OutboxRepository(s)
            new = 0
            for key, payload in mails:
                if key in found:
                    continue
                await repo.enqueue(
                    tenant_id=PLATFORM_TENANT_ID,
                    kind=OPERATOR_EMAIL_KIND,
                    payload=payload,
                    idempotency_key=key,
                    now=now,
                    subject_type=SUBJECT if subject_id else None,
                    subject_id=subject_id,
                )
                new += 1
        return new

    async def notify_signup(self, tenant_id: uuid.UUID) -> int:
        """The new-sign-up notice for each active operator; items newly enqueued."""
        m = copy.OPERATOR_MAIL
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get(tenant_id)
            if tenant is None or tenant.is_platform:
                return 0
            creator = (
                await UserRepository(s).get(tenant.created_by_user_id)
                if tenant.created_by_user_id
                else None
            )
        if clock.now() - tenant.created_at > FRESH_FOR:
            return 0
        operators = await self.recipients()
        if not operators:
            log.info("operator_signup_notice_no_operators", tenant_id=str(tenant_id))
            return 0
        hold = getattr(tenant, "platform_hold", None)
        status = (
            m["status_pending"]
            if hold == PlatformHold.PENDING_APPROVAL.value
            else m["status_active"]
        )
        domain = creator.email.rpartition("@")[2] if creator and "@" in creator.email else "unknown"
        name = _line(tenant.name)
        created = tenant.created_at.astimezone(UTC)
        body = m["signup_body"].format(
            name=name,
            country=tenant.country,
            currency=tenant.base_currency,
            trade=", ".join(tenant.trade_roles),
            created=f"{created:%d %b %Y, %H:%M} UTC",
            status=status,
            domain=domain,
        )
        subject = m["signup_subject"].format(name=name, country=tenant.country)
        payload = {
            "subject": subject,
            "body_text": body,
            "summary": m["signup_summary"].format(name=name),
        }
        return await self._enqueue(
            [
                (f"signup:{tenant_id}:{user_id}", {"to": email, **payload})
                for user_id, email in operators
            ],
            subject_id=tenant_id,
        )

    async def digest_data(self, *, today: date) -> DigestData:
        """The last 7 complete UTC days before `today`, from the daily snapshots."""
        start, end = today - timedelta(days=7), today - timedelta(days=1)
        listing = await OpsInsightsService(self._sessions).list(
            start=start, end=end, limit=MAX_ROWS
        )
        rows = listing.items
        ranked = sorted(
            (r for r in rows if r.credits_used_range > ZERO),
            key=lambda r: (-r.credits_used_range, r.name),
        )

        def named(alert: str) -> list[str]:
            return sorted(r.name for r in rows if alert in r.alerts)

        return DigestData(
            week_start=start,
            week_end=end,
            workspaces=listing.totals.workspaces,
            signups=sum(w.count for w in listing.totals.signups_by_week),
            active_7d=listing.totals.active_7d,
            credits_used=listing.totals.credits_used_range,
            cost_usd=listing.totals.cost_usd_range,
            top_by_credits=[(r.name, r.credits_used_range) for r in ranked[:TOP_N]],
            stalled=named("stalled_onboarding"),
            near_zero=named("near_zero"),
            exhausted=named("exhausted"),
            inactive=named("inactive_7d"),
            open_requests=sum(r.open_credit_requests for r in rows),
        )

    async def send_weekly_digest(self, *, today: date) -> int:
        """One digest per active operator per ISO week; items newly enqueued."""
        if not self._settings.ops_digest_enabled:
            return 0
        operators = await self.recipients()
        if not operators:
            log.info("operator_digest_no_operators")
            return 0
        data = await self.digest_data(today=today)
        subject, body = digest_text(data)
        iso = today.isocalendar()
        week = f"{iso.year}-W{iso.week:02d}"
        summary = copy.OPERATOR_MAIL["digest_summary"].format(week=week)
        return await self._enqueue(
            [
                (
                    f"ops-digest:{week}:{user_id}",
                    {"to": email, "subject": subject, "body_text": body, "summary": summary},
                )
                for user_id, email in operators
            ]
        )


__all__ = ["DigestData", "OperatorMailService", "digest_text"]
