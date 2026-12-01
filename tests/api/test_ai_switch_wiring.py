"""Dependencies that swap an AI step for its manual twin while the feature is off (ADR 0080):
recovery options get the template wording, imports get no suggested mapping, document drafting
gets no AI assist. Each asks the workspace's switch for its own feature only."""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.ai.readers.compose_assist import ComposeAssistReader
from app.ai.router.router import ModelRouter
from app.api.deps import get_column_mapper, get_compose_assist, get_recovery_writer
from app.core.ai_features import AIFeature
from app.core.integration_constants import ImportKind
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.services.ai_feature_service import AIFeatureService
from app.services.import_service import MappingSuggestions, NoColumnMapper, ReaderColumnMapper
from app.services.recovery_wording import ReaderRecoveryWriter, TemplateRecoveryWriter
from tests.ai_switches import StubFeatures

# The switch is read before the router or the sessions are touched; stand-ins prove that.
ROUTER = cast(ModelRouter, object())
SESSIONS = cast(SessionMaker, object())


def features(*off: AIFeature) -> tuple[StubFeatures, AIFeatureService]:
    stub = StubFeatures(off=off)
    return stub, cast(AIFeatureService, stub)


async def test_recovery_wording_is_the_template_while_live_tracking_is_off() -> None:
    stub, service = features(AIFeature.LIVE_TRACKING)
    writer = await get_recovery_writer(router=ROUTER, features=service)
    assert isinstance(writer, TemplateRecoveryWriter)
    assert stub.asked == [AIFeature.LIVE_TRACKING]


async def test_recovery_wording_uses_the_reader_while_live_tracking_is_on() -> None:
    _, service = features(AIFeature.COLLECTIONS)  # another feature off changes nothing
    writer = await get_recovery_writer(router=ROUTER, features=service)
    assert isinstance(writer, ReaderRecoveryWriter)


async def test_imports_suggest_no_mapping_while_import_mapping_is_off() -> None:
    stub, service = features(AIFeature.IMPORT_MAPPING)
    mapper = await get_column_mapper(sessions=SESSIONS, features=service)
    assert isinstance(mapper, NoColumnMapper)
    assert stub.asked == [AIFeature.IMPORT_MAPPING]
    suggestions = await mapper.suggest(
        cast(TenantContext, object()), ImportKind.PARTIES, [(0, "Name", ["Acme"])], ref="r"
    )
    assert suggestions == MappingSuggestions((), None, None, None)  # a person maps every column


async def test_drafting_has_no_ai_assist_while_document_drafting_is_off() -> None:
    stub, service = features(AIFeature.DOCUMENT_DRAFTING)
    assert await get_compose_assist(sessions=SESSIONS, features=service) is None
    assert stub.asked == [AIFeature.DOCUMENT_DRAFTING]


@pytest.mark.parametrize(
    ("dependency", "on_type"),
    [(get_column_mapper, ReaderColumnMapper), (get_compose_assist, ComposeAssistReader)],
)
async def test_ai_steps_are_built_while_their_feature_is_on(
    dependency: Any, on_type: type, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import deps

    monkeypatch.setattr(deps, "build_model_router", lambda recorder: ROUTER)
    _, service = features()
    assert isinstance(await dependency(sessions=SESSIONS, features=service), on_type)
