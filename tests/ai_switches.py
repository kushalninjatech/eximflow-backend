"""Test doubles for the AI feature switches (ADR 0080)."""

from __future__ import annotations

from collections.abc import Iterable

from app.core.ai_features import AIFeature, DeploymentSwitches, decide, disabled_error
from app.core.tenancy import TenantContext


def deployment(off: Iterable[AIFeature] = (), *, ai: bool = True) -> DeploymentSwitches:
    """Deployment switches with `off` turned off (everything else on, drafting included)."""
    blocked = set(off)
    return DeploymentSwitches(ai_enabled=ai, features={f: f not in blocked for f in AIFeature})


class StubFeatures:
    """Stands in for `AIFeatureService` (request scope) and `AIFeatureGate` (workers): the
    features in `off` are turned off for the workspace."""

    def __init__(self, off: Iterable[AIFeature] = ()) -> None:
        self.off = set(off)
        self.asked: list[AIFeature] = []

    def _decision(self, feature: AIFeature):  # type: ignore[no-untyped-def]
        workspace = {f.value: f not in self.off for f in AIFeature}
        return decide(feature, deployment(), workspace)

    async def enabled(self, *args: object) -> bool:
        feature = args[-1]
        assert isinstance(feature, AIFeature)
        self.asked.append(feature)
        return feature not in self.off

    async def require(self, *args: object) -> None:
        feature = args[-1]
        assert isinstance(feature, AIFeature)
        self.asked.append(feature)
        if feature in self.off:
            raise disabled_error(self._decision(feature))

    async def decision(self, *args: object):  # type: ignore[no-untyped-def]
        feature = args[-1]
        assert isinstance(feature, AIFeature)
        return self._decision(feature)

    async def feature_decision(self, ctx: TenantContext, feature: AIFeature):  # type: ignore[no-untyped-def]
        self.asked.append(feature)
        return self._decision(feature)
