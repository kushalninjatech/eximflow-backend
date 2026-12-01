"""AI feature switches (ADR 0080): effective state per workspace, the switches screen, and the
gate every AI path checks before it calls a model or proposes anything.

- `AIFeatureService` works in the request's tenant transaction (endpoints, `require_ai`).
- `AIFeatureGate` opens its own short transaction (workers, the model router's backstop).
- `feature_enabled` reads the switches inside a caller's unit of work (timer handlers).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager

from app.core import clock, copy
from app.core.ai_features import (
    MASTER_KEY,
    SETTING_KEYS,
    AIFeature,
    DeploymentSwitches,
    FeatureDecision,
    FeatureReason,
    decide,
    disabled_error,
    master_decision,
)
from app.core.config import get_settings
from app.core.constants import AuditAction
from app.core.exceptions import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.models.ai_feature import AIFeatureSetting
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_feature import AIFeatureSettingRepository, ai_feature_settings
from app.schemas.ai_feature import AIFeatureRead, AIFeaturesRead

log = get_logger("ai_features")

SUBJECT = "ai_feature"

type SettingsScope = Callable[
    [TenantContext], AbstractAsyncContextManager[AIFeatureSettingRepository]
]


def deployment_switches() -> DeploymentSwitches:
    return get_settings().ai_switches


async def feature_enabled(
    repo: AIFeatureSettingRepository,
    feature: AIFeature,
    deployment: DeploymentSwitches | None = None,
) -> bool:
    """For code already inside a tenant transaction (timer handlers, ingest). The deployment
    check comes first, so a feature off everywhere costs no query."""
    switches = deployment or deployment_switches()
    if not switches.allows(feature):
        return False
    stored = await repo.switches()
    return decide(feature, switches, stored, await repo.paused_features(clock.now())).enabled


class AIFeatureService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: AIFeatureSettingRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        deployment: DeploymentSwitches | None = None,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._audit = audit
        self._events = events
        self._deployment = deployment or deployment_switches()
        self._cache: dict[str, bool] | None = None
        self._paused: frozenset[str] | None = None

    async def _switches(self) -> Mapping[str, bool]:
        if self._cache is None:
            self._cache = await self._repo.switches()
        return self._cache

    async def _paused_features(self) -> frozenset[str]:
        """Features a used-up `pause` allowance stops this month (ADR 0214)."""
        if self._paused is None:
            self._paused = await self._repo.paused_features(clock.now())
        return self._paused

    async def decision(self, feature: AIFeature) -> FeatureDecision:
        if not self._deployment.allows(feature):
            return decide(feature, self._deployment, {})
        return decide(
            feature, self._deployment, await self._switches(), await self._paused_features()
        )

    async def enabled(self, feature: AIFeature) -> bool:
        return (await self.decision(feature)).enabled

    async def require(self, feature: AIFeature) -> None:
        """Raise `AIFeatureDisabledError` (409, `ai_feature_disabled`) when the feature is off."""
        decision = await self.decision(feature)
        if not decision.enabled:
            raise disabled_error(decision)

    async def overview(self) -> AIFeaturesRead:
        rows = {r.feature: r for r in await self._repo.list(limit=len(SETTING_KEYS))}
        switches = {k: r.enabled for k, r in rows.items()}
        master = master_decision(self._deployment, switches)
        paused = await self._paused_features() if self._deployment.ai_enabled else frozenset()
        features = []
        for feature in AIFeature:
            d = decide(feature, self._deployment, switches, paused)
            row = rows.get(feature.value)
            features.append(
                AIFeatureRead(
                    key=feature,
                    name=copy.AI_FEATURE_NAMES[feature.value],
                    description=copy.AI_FEATURE_DESCRIPTIONS[feature.value],
                    enabled=d.enabled,
                    reason=d.reason,
                    reason_label=copy.AI_FEATURE_REASONS[d.reason.value],
                    deployment_enabled=d.deployment_enabled,
                    workspace_enabled=d.workspace_enabled,
                    can_enable=d.deployment_enabled,
                    manual=copy.AI_FEATURE_MANUAL[feature.value],
                    updated_at=row.updated_at if row else None,
                    updated_by=row.updated_by if row else None,
                )
            )
        return AIFeaturesRead(
            enabled=master is FeatureReason.ON,
            reason=master,
            reason_label=copy.AI_FEATURE_REASONS[master.value],
            deployment_enabled=self._deployment.ai_enabled,
            workspace_enabled=switches.get(MASTER_KEY, True),
            features=features,
        )

    async def set(self, key: str, enabled: bool) -> AIFeaturesRead:
        """Turn the workspace's switch for `key` (a feature, or `all`) on or off. Turning off
        always works; turning on works only within what the deployment allows."""
        if key not in SETTING_KEYS:
            raise NotFoundError(
                copy.AI_FEATURE_ERRORS["unknown"].format(key=key[:40]),
                details={"code": "ai_feature_unknown"},
            )
        name = copy.AI_FEATURE_NAMES[key]
        if enabled:
            allowed = (
                self._deployment.ai_enabled
                if key == MASTER_KEY
                else self._deployment.allows(AIFeature(key))
            )
            if not allowed:
                reason = (
                    FeatureReason.AI_OFF_FOR_DEPLOYMENT
                    if not self._deployment.ai_enabled
                    else FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT
                )
                raise ConflictError(
                    copy.AI_FEATURE_ERRORS["unavailable"].format(
                        name=name, reason=copy.AI_FEATURE_REASONS[reason.value]
                    ),
                    details={"code": "ai_feature_unavailable", "feature": key, "reason": reason},
                )
        row = await self._repo.for_key(key, lock=True)
        before = row.enabled if row is not None else True
        if row is None:
            row = await self._repo.add(
                AIFeatureSetting(
                    tenant_id=self._ctx.tenant_id,
                    feature=key,
                    enabled=enabled,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                )
            )
        elif row.enabled != enabled:
            row.enabled = enabled
            row.updated_by = self._ctx.actor_id
            await self._repo.flush()
        if before != enabled:
            line = copy.AI_FEATURE_ERRORS["turned_on" if enabled else "turned_off"].format(
                name=name
            )
            await self._audit.record(
                self._ctx,
                action=AuditAction.UPDATE.value,
                subject_type=SUBJECT,
                subject_id=row.id,
                summary=line,
                changes={"enabled": {"from": before, "to": enabled}},
            )
            await self._events.append(
                self._ctx,
                type="ai_feature.changed",
                subject_type=SUBJECT,
                subject_id=row.id,
                payload={"feature": key, "enabled": enabled, "line": line},
            )
            log.info("ai_feature_changed", feature=key, enabled=enabled)
        self._cache = None
        self._paused = None
        await self._repo.refresh(row)
        return await self.overview()


class AIFeatureGate:
    """The switches for code outside a request: workers and the model router. Each check opens
    one short tenant transaction (no check at all when the deployment has the feature off)."""

    def __init__(
        self, scope: SettingsScope, *, deployment: DeploymentSwitches | None = None
    ) -> None:
        self._scope = scope
        self._deployment = deployment

    @classmethod
    def on(cls, sessions: SessionMaker) -> AIFeatureGate:
        def scope(ctx: TenantContext) -> AbstractAsyncContextManager[AIFeatureSettingRepository]:
            return ai_feature_settings(ctx, sessions)

        return cls(scope)

    def _switches(self) -> DeploymentSwitches:
        return self._deployment or deployment_switches()

    async def decision(self, ctx: TenantContext, feature: AIFeature) -> FeatureDecision:
        switches = self._switches()
        if not switches.allows(feature):
            return decide(feature, switches, {})
        async with self._scope(ctx) as repo:
            stored = await repo.switches()
            return decide(feature, switches, stored, await repo.paused_features(clock.now()))

    async def enabled(self, ctx: TenantContext, feature: AIFeature) -> bool:
        return (await self.decision(ctx, feature)).enabled

    async def require(self, ctx: TenantContext, feature: AIFeature) -> None:
        decision = await self.decision(ctx, feature)
        if not decision.enabled:
            raise disabled_error(decision)
