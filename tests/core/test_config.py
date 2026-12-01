"""Settings: a blank optional secret (`KEY=` as `.env.example` ships it) means "not configured"."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.constants import AppEnv

OPTIONAL_SECRETS = sorted(
    name for name, field in Settings.model_fields.items() if field.annotation == SecretStr | None
)


def test_the_optional_secrets_are_found() -> None:
    assert {"composio_api_key", "anthropic_api_key", "s3_access_key"} <= set(OPTIONAL_SECRETS)


@pytest.mark.parametrize("name", OPTIONAL_SECRETS)
@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_secret_from_the_environment_is_unset(
    name: str, blank: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(name.upper(), blank)
    assert getattr(Settings(_env_file=None), name) is None  # type: ignore[call-arg]


def test_a_blank_secret_in_the_env_file_is_unset(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("COMPOSIO_API_KEY=\nANTHROPIC_API_KEY=\nS3_ACCESS_KEY=\n", encoding="utf-8")
    settings = Settings(_env_file=env)  # type: ignore[call-arg]
    assert settings.composio_api_key is None
    assert settings.anthropic_api_key is None
    assert settings.s3_access_key is None


def test_a_set_secret_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPOSIO_API_KEY", "ak_test")
    key = Settings(_env_file=None).composio_api_key  # type: ignore[call-arg]
    assert key is not None
    assert key.get_secret_value() == "ak_test"


def test_an_unset_secret_keeps_its_default() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.composio_api_key is None
    assert settings.s3_access_key == SecretStr("rustfsadmin")


def test_a_blank_composio_key_falls_back_to_the_local_fake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.clients.composio import factory
    from app.clients.composio.fake import FakeComposioClient

    blank = Settings(  # type: ignore[call-arg]
        _env_file=None, app_env=AppEnv.TEST, composio_provider="composio", composio_api_key=""
    )
    monkeypatch.setattr(factory, "get_settings", lambda: blank)
    factory.get_composio.cache_clear()
    try:
        assert isinstance(factory.get_composio(), FakeComposioClient)
    finally:
        factory.get_composio.cache_clear()
