"""Test doubles for the AI feature switches (ADR 0080)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from app.core.ai_features import AIFeature, DeploymentSwitches, decide, disabled_error
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.ai_feature import AIFeatureSetting


async def turn_off(sessions: SessionMaker, tenant_id: uuid.UUID, *features: AIFeature) -> None:
    """Integration tests: turn these features off for one workspace (as `PUT /ai/features/{key}`
    would), for tests that drive services and timers without the API client."""
    ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, sessions) as s:
        s.add_all(
            AIFeatureSetting(tenant_id=tenant_id, feature=f.value, enabled=False) for f in features
        )


def deployment(off: Iterable[AIFeature] = (), *, ai: bool = True) -> DeploymentSwitches:
    """Deployment switches with `off` turned off (everything else on, drafting included)."""
    blocked = set(off)
    return DeploymentSwitches(ai_enabled=ai, features={f: f not in blocked for f in AIFeature})


class StubFeatures:
    """Stands in for `AIFeatureService` (request scope) and `AIFeatureGate` (workers): the
    features in `off` are turned off for the workspace."""

    def __init__(self, off: Iterable[AIFeature] = (), *, paused: Iterable[AIFeature] = ()) -> None:
        self.off = set(off)
        # Paused by a used-up allowance (ADR 0214): reason `allowance_exhausted`.
        self.paused = set(paused)
        self.asked: list[AIFeature] = []

    def _decision(self, feature: AIFeature):  # type: ignore[no-untyped-def]
        workspace = {f.value: f not in self.off for f in AIFeature}
        return decide(feature, deployment(), workspace, {f.value for f in self.paused})

    def _stopped(self, feature: AIFeature) -> bool:
        return feature in self.off or feature in self.paused

    async def enabled(self, *args: object) -> bool:
        feature = args[-1]
        assert isinstance(feature, AIFeature)
        self.asked.append(feature)
        return not self._stopped(feature)

    async def require(self, *args: object) -> None:
        feature = args[-1]
        assert isinstance(feature, AIFeature)
        self.asked.append(feature)
        if self._stopped(feature):
            raise disabled_error(self._decision(feature))

    async def decision(self, *args: object):  # type: ignore[no-untyped-def]
        feature = args[-1]
        assert isinstance(feature, AIFeature)
        return self._decision(feature)

    async def feature_decision(self, ctx: TenantContext, feature: AIFeature):  # type: ignore[no-untyped-def]
        self.asked.append(feature)
        return self._decision(feature)
