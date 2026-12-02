"""`POST /dev/workspaces` is unreachable outside development and test (ADR 0120 §5)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_app_settings
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError
from app.services.dev_workspace_service import DevWorkspaceService, dev_workspaces_enabled

URL = "/api/v1/dev/workspaces"


def settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("env", "provider", "enabled"),
    [
        (AppEnv.DEVELOPMENT, "fake", True),
        (AppEnv.TEST, "fake", True),
        (AppEnv.DEVELOPMENT, "clerk", False),
        (AppEnv.STAGING, "clerk", False),
        (AppEnv.PRODUCTION, "clerk", False),
    ],
)
def test_enabled_only_with_fakes_and_fake_auth(env: AppEnv, provider: str, enabled: bool) -> None:
    s = settings(app_env=AppEnv.TEST).model_copy(update={"app_env": env, "auth_provider": provider})
    assert dev_workspaces_enabled(s) is enabled


@pytest.mark.parametrize("env", [AppEnv.PRODUCTION, AppEnv.STAGING])
async def test_production_answers_404_problem(
    app: FastAPI, client: httpx.AsyncClient, env: AppEnv
) -> None:
    prod = settings(app_env=AppEnv.TEST).model_copy(
        update={"app_env": env, "auth_provider": "clerk"}
    )
    app.dependency_overrides[get_app_settings] = lambda: prod
    r = await client.post(URL, json={"seed": "demo"})
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["type"].endswith("/not-found")
    # Even a malformed body learns nothing more than "not found".
    r = await client.post(URL, json={"seed": "everything"})
    assert r.status_code == 404


def test_the_service_refuses_to_start_in_production() -> None:
    prod = settings(app_env=AppEnv.TEST).model_copy(
        update={"app_env": AppEnv.PRODUCTION, "auth_provider": "clerk"}
    )
    with pytest.raises(ConfigError):
        DevWorkspaceService(sessions=None, settings=prod)  # type: ignore[arg-type]
