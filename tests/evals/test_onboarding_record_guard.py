"""The onboarding recorder only spends money on an explicit opt-in (#691): hermetic, no model."""

from __future__ import annotations

import os

import pytest

from app.clients.llm.openai import OpenAIProvider
from app.core.config import Settings
from evals.suites.onboarding import test_onboarding_record as record
from evals.suites.onboarding.test_onboarding_record import recording_key


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"OPENAI_API_KEY": "sk-test-not-a-key"},
        {"LLM_PROVIDER_MODE": "fake", "OPENAI_API_KEY": "sk-test-not-a-key"},
        {"LLM_PROVIDER_MODE": "LIVE ", "OPENAI_API_KEY": "sk-test-not-a-key"},
        {"LLM_PROVIDER_MODE": "live"},
        {"LLM_PROVIDER_MODE": "live", "OPENAI_API_KEY": "   "},
    ],
)
def test_recorder_refuses_without_explicit_opt_in(env: dict[str, str]) -> None:
    assert recording_key(env) is None


def test_recorder_accepts_the_explicit_opt_in() -> None:
    env = {"LLM_PROVIDER_MODE": "live", "OPENAI_API_KEY": " sk-test-not-a-key "}
    assert recording_key(env) == "sk-test-not-a-key"


def test_settings_default_is_not_the_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    # Settings defaults to "live"; the recorder must not take that (or .env) as consent.
    monkeypatch.delenv("LLM_PROVIDER_MODE", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-key")
    assert Settings.model_fields["llm_provider_mode"].default == "live"
    assert recording_key(os.environ) is None


async def test_record_skips_before_building_a_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_PROVIDER_MODE", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-key")

    def _no_client(*_: object, **__: object) -> None:
        raise AssertionError("an SDK client was built without the opt-in")

    monkeypatch.setattr(OpenAIProvider, "from_api_key", _no_client)
    with pytest.raises(pytest.skip.Exception, match="LLM_PROVIDER_MODE=live"):
        await record._record("onboarding_read")
