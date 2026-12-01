"""Sign-up screening against the dated list of restricted jurisdictions (ADR 0120).

- A **new workspace** (provisioning, the auth provider's organization webhook) in a jurisdiction
  the list says to refuse is not created: the refusal is logged in `signup_screenings` (global:
  there is no tenant) and the caller gets 403 `jurisdiction_restricted`. Tokens of a refused
  organization get 403 `workspace_refused` (`AuthService`).
- A **company profile** change that would put a workspace there (country, registered address) is
  refused the same way, and the workspace is flagged for review: the attempt is itself a signal.
- A workspace that matches a **review** entry, or an existing workspace that matches any entry, is
  flagged `review` (with a log row and an audit entry in the workspace). It keeps working; nothing
  is deleted or suspended automatically. A person reviews it (`docs/runbooks/sanctions-review.md`).
- The **daily re-screen** applies list changes to existing workspaces; it never clears a flag, and
  never re-flags a jurisdiction a person cleared (`cleared`, set during the review).

Every write here commits in its own short transaction, so a refusal is recorded even though the
request that caused it fails.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.core import clock, copy
from app.core.constants import ActorType, AuditAction
from app.core.exceptions import JurisdictionRestrictedError
from app.core.logging import get_logger
from app.core.setup_constants import (
    ScreeningAction,
    ScreeningDecision,
    ScreeningSource,
    ScreeningStatus,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.screening import SignupScreening
from app.packs._global.sanctions import LIST_VERSION, SanctionedJurisdiction, screen_jurisdiction
from app.repositories.activity import AuditRepository
from app.repositories.identity import TenantRepository
from app.repositories.screening import SignupScreeningRepository

log = get_logger("screening")


def screen_location(
    country: str | None, address: Mapping[str, Any] | None = None
) -> SanctionedJurisdiction | None:
    """The listed jurisdiction a workspace falls in, from its country and registered address
    (the address's own country, region and city). A refusal wins over a review."""
    address = address or {}
    region = _text(address.get("region"))
    city = _text(address.get("city"))
    address_country = _text(address.get("country")) or country
    hits = [
        hit
        for hit in (
            screen_jurisdiction(country, region=region, city=city)
            if address_country == country
            else screen_jurisdiction(country),
            screen_jurisdiction(address_country, region=region, city=city),
        )
        if hit is not None
    ]
    if not hits:
        return None
    hits.sort(key=lambda e: (e.action is not ScreeningAction.REFUSE, e.is_region))
    return hits[0]


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def restricted_error(entry: SanctionedJurisdiction) -> JurisdictionRestrictedError:
    return JurisdictionRestrictedError(
        copy.SETUP["jurisdiction_restricted"].format(jurisdiction=entry.name),
        jurisdiction=entry.code,
        list_version=LIST_VERSION.isoformat(),
    )


@dataclass
class RescreenReport:
    screened: int = 0
    flagged: list[uuid.UUID] = field(default_factory=list)


class ScreeningService:
    def __init__(self, sessions: SessionMaker) -> None:
        self._sessions = sessions

    # ---------------------------------------------------------------- new workspaces

    async def check_new_workspace(
        self,
        *,
        country: str | None,
        source: ScreeningSource,
        name: str | None,
        external_org_id: str | None,
    ) -> SanctionedJurisdiction | None:
        """Refuse (log + raise 403) a new workspace in a refused jurisdiction; return a review
        entry for the caller to flag once the workspace exists, else None."""
        entry = screen_location(country)
        if entry is None:
            return None
        if entry.action is ScreeningAction.REFUSE:
            if external_org_id and await self.refusal_for_org(external_org_id) is not None:
                raise restricted_error(entry)  # already logged (webhook retries, later events)
            await self._log(
                entry,
                decision=ScreeningDecision.REFUSED,
                source=source,
                country=country,
                region=None,
                external_org_id=external_org_id,
                workspace_id=None,
                workspace_name=name,
            )
            log.warning(
                "signup_refused",
                jurisdiction=entry.code,
                source=source.value,
                external_org_id=external_org_id,
            )
            raise restricted_error(entry)
        return entry

    async def refusal_for_org(self, external_org_id: str) -> SignupScreening | None:
        async with system_session(self._sessions) as s:
            return await SignupScreeningRepository(s).refused_org(external_org_id)

    # ---------------------------------------------------------------- existing workspaces

    async def check_profile_change(
        self,
        tenant_id: uuid.UUID,
        *,
        country: str | None,
        address: Mapping[str, Any] | None,
        actor_id: uuid.UUID | None,
    ) -> None:
        """Before a company profile change: refuse (flag + 403) a refused jurisdiction; flag a
        review match and let the change through."""
        entry = screen_location(country, address)
        if entry is None:
            return
        region = _text((address or {}).get("region")) or _text((address or {}).get("city"))
        await self.flag(
            tenant_id,
            entry,
            source=ScreeningSource.PROFILE,
            country=country,
            region=region,
            actor_id=actor_id,
        )
        if entry.action is ScreeningAction.REFUSE:
            raise restricted_error(entry)

    async def flag(
        self,
        tenant_id: uuid.UUID,
        entry: SanctionedJurisdiction,
        *,
        source: ScreeningSource,
        country: str | None,
        region: str | None,
        actor_id: uuid.UUID | None = None,
    ) -> bool:
        """Mark the workspace for review (idempotent per jurisdiction). True when newly flagged."""
        now = clock.now()
        async with system_session(self._sessions) as s:
            tenant = await TenantRepository(s).get_for_update(tenant_id)
            if tenant is None:
                return False
            # Already flagged, or a person cleared this very jurisdiction: nothing new.
            already = tenant.screening_status in (
                ScreeningStatus.REVIEW,
                ScreeningStatus.CLEARED,
            ) and (tenant.screening_jurisdiction == entry.code)
            if already:
                return False
            previous = tenant.screening_status
            previous_jurisdiction = tenant.screening_jurisdiction
            tenant.screening_status = ScreeningStatus.REVIEW.value
            tenant.screening_jurisdiction = entry.code
            tenant.screened_at = now
            tenant.screening_list_version = LIST_VERSION
            name = tenant.name
            await SignupScreeningRepository(s).add(
                _row(
                    entry,
                    decision=ScreeningDecision.REVIEW,
                    source=source,
                    country=country,
                    region=region,
                    external_org_id=tenant.external_org_id,
                    workspace_id=tenant.id,
                    workspace_name=name,
                )
            )
        ctx = TenantContext(
            tenant_id=tenant_id,
            actor_type=ActorType.HUMAN if actor_id else ActorType.SYSTEM,
            actor_id=actor_id,
        )
        async with tenant_session(ctx, self._sessions) as s:
            await AuditRepository(s).record(
                ctx,
                action=AuditAction.UPDATE,
                subject_type="tenant",
                subject_id=tenant_id,
                summary=copy.SETUP["jurisdiction_review"].format(jurisdiction=entry.name),
                changes={
                    "screening_status": {"from": previous, "to": "review"},
                    "screening_jurisdiction": {"from": previous_jurisdiction, "to": entry.code},
                },
            )
        log.warning(
            "workspace_flagged_for_review",
            tenant_id=str(tenant_id),
            jurisdiction=entry.code,
            source=source.value,
        )
        return True

    async def flag_new_workspace(
        self, tenant_id: uuid.UUID, entry: SanctionedJurisdiction, *, source: ScreeningSource
    ) -> None:
        await self.flag(tenant_id, entry, source=source, country=entry.country, region=None)

    async def rescreen_all(self) -> RescreenReport:
        """Daily: apply the current list to every workspace. Flags, never clears."""
        report = RescreenReport()
        async with system_session(self._sessions) as s:
            tenants = [
                (t.id, t.country, dict(t.registered_address or {}), t.screening_status)
                for t in await SignupScreeningRepository(s).live_tenants()
            ]
        for tenant_id, country, address, status in tenants:
            report.screened += 1
            entry = screen_location(country, address)
            if entry is None or status == ScreeningStatus.REVIEW:
                continue  # `flag` also skips a jurisdiction a person cleared
            region = _text(address.get("region")) or _text(address.get("city"))
            if await self.flag(
                tenant_id, entry, source=ScreeningSource.RESCREEN, country=country, region=region
            ):
                report.flagged.append(tenant_id)
        return report

    # ---------------------------------------------------------------- log

    async def _log(
        self,
        entry: SanctionedJurisdiction,
        *,
        decision: ScreeningDecision,
        source: ScreeningSource,
        country: str | None,
        region: str | None,
        external_org_id: str | None,
        workspace_id: uuid.UUID | None,
        workspace_name: str | None,
    ) -> None:
        async with system_session(self._sessions) as s:
            await SignupScreeningRepository(s).add(
                _row(
                    entry,
                    decision=decision,
                    source=source,
                    country=country,
                    region=region,
                    external_org_id=external_org_id,
                    workspace_id=workspace_id,
                    workspace_name=workspace_name,
                )
            )


def _row(
    entry: SanctionedJurisdiction,
    *,
    decision: ScreeningDecision,
    source: ScreeningSource,
    country: str | None,
    region: str | None,
    external_org_id: str | None,
    workspace_id: uuid.UUID | None,
    workspace_name: str | None,
) -> SignupScreening:
    return SignupScreening(
        decision=decision.value,
        source=source.value,
        action=entry.action.value,
        jurisdiction=entry.code,
        list_version=LIST_VERSION,
        country=(country or entry.country)[:2].upper(),
        region=region[:120] if region else None,
        external_org_id=external_org_id,
        workspace_id=workspace_id,
        workspace_name=workspace_name[:200] if workspace_name else None,
    )
