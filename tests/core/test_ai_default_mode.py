"""The deployment AI mode (ADR 0260, #18): outside development and test an unset `AI_DEFAULT_MODE`
means `shadow`; an explicit value is kept, and an explicit `on` is logged with every feature it
turns on."""

from __future__ import annotations

from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.core.ai_features import AIFeature, AIMode
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.production_checks import ensure_production_config
from tests.core.production_config import valid

DEPLOYED = [AppEnv.STAGING, AppEnv.PRODUCTION]


@pytest.fixture(autouse=True)
def _no_ai_default_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_DEFAULT_MODE", raising=False)


@pytest.mark.parametrize("app_env", DEPLOYED)
def test_ac3_shadow_when_unset_in_staging_and_production(
    app_env: AppEnv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # From the environment variable...
    monkeypatch.setenv("APP_ENV", app_env.value)
    from_env = Settings(_env_file=None)  # type: ignore[call-arg]
    assert from_env.ai_default_mode == "shadow"
    assert from_env.ai_switches.default_mode == AIMode.SHADOW
    # ...from a .env file...
    monkeypatch.delenv("APP_ENV")
    env = tmp_path / ".env"
    env.write_text(f"APP_ENV={app_env.value}\nAI_ENABLED=true\n", encoding="utf-8")
    from_file = Settings(_env_file=env)  # type: ignore[call-arg]
    assert from_file.ai_switches.default_mode == AIMode.SHADOW
    # ...and as an argument.
    from_args = Settings(_env_file=None, app_env=app_env)  # type: ignore[call-arg]
    assert from_args.ai_switches.default_mode == AIMode.SHADOW
    # Shadow caps every feature: nothing reaches customers until its gate passes.
    switches = from_args.ai_switches
    assert {switches.mode_for(f) for f in AIFeature if switches.allows(f)} == {AIMode.SHADOW}


@pytest.mark.parametrize("app_env", DEPLOYED)
def test_ac3_no_warning_when_shadow_by_default(app_env: AppEnv) -> None:
    settings = valid(app_env, virus_scanner="none")
    assert settings.ai_switches.default_mode == AIMode.SHADOW
    with capture_logs() as logs:
        ensure_production_config(settings)
    assert "ai_default_mode_on" not in [e["event"] for e in logs]


@pytest.mark.parametrize("app_env", DEPLOYED)
def test_ac4_explicit_on_kept_with_warning(
    app_env: AppEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_DEFAULT_MODE", "on")
    monkeypatch.setenv("AI_PURSER_ENABLED", "false")
    settings = valid(app_env)
    assert settings.ai_default_mode == "on"
    assert settings.ai_switches.default_mode == AIMode.ON

    with capture_logs() as logs:
        ensure_production_config(settings)
    warnings = [e for e in logs if e["event"] == "ai_default_mode_on"]
    assert len(warnings) == 1
    [warning] = warnings
    assert warning["log_level"] == "warning"
    assert warning["app_env"] == app_env.value
    switches = settings.ai_switches
    expected = sorted(f.value for f in AIFeature if switches.allows(f))
    assert warning["features"] == expected
    assert "purser" not in expected  # switched off: not listed
    assert "document_drafting" not in expected  # off by default (ADR 0053)
    assert "smart_inbox" in expected


@pytest.mark.parametrize("app_env", DEPLOYED)
def test_ac4_explicit_on_in_the_env_file_is_kept(
    app_env: AppEnv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # tests/conftest.py pins APP_ENV=test in the process environment, which beats a .env file.
    monkeypatch.delenv("APP_ENV")
    env = tmp_path / ".env"
    env.write_text(f"APP_ENV={app_env.value}\nAI_DEFAULT_MODE=on\n", encoding="utf-8")
    settings = Settings(_env_file=env)  # type: ignore[call-arg]
    assert settings.app_env is app_env
    assert settings.ai_switches.default_mode == AIMode.ON
    # The same file without the line: shadow. The value really came from the file.
    env.write_text(f"APP_ENV={app_env.value}\n", encoding="utf-8")
    unset = Settings(_env_file=env)  # type: ignore[call-arg]
    assert unset.app_env is app_env
    assert unset.ai_switches.default_mode == AIMode.SHADOW


@pytest.mark.parametrize("mode", [AIMode.OFF, AIMode.SHADOW, AIMode.ON])
def test_explicit_values_are_kept_in_production(
    mode: AIMode, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_DEFAULT_MODE", mode.value)
    monkeypatch.setenv("APP_ENV", "production")
    assert Settings(_env_file=None).ai_switches.default_mode == mode  # type: ignore[call-arg]
    as_arg = Settings(_env_file=None, ai_default_mode=mode.value)  # type: ignore[call-arg]
    assert as_arg.ai_switches.default_mode == mode


@pytest.mark.parametrize("app_env", [AppEnv.DEVELOPMENT, AppEnv.TEST])
def test_dev_default_stays_on(app_env: AppEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", app_env.value)
    assert Settings(_env_file=None).ai_switches.default_mode == AIMode.ON  # type: ignore[call-arg]
    as_arg = Settings(_env_file=None, app_env=app_env)  # type: ignore[call-arg]
    assert as_arg.ai_switches.default_mode == AIMode.ON


def test_dev_default_stays_on_without_app_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.app_env is AppEnv.DEVELOPMENT
    assert settings.ai_switches.default_mode == AIMode.ON
