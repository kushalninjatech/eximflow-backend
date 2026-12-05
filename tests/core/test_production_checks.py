"""Production configuration policy (ADR 0260, #18): a staging/production process refuses to start
on fakes, local defaults or missing auth settings, naming every problem and no secret value."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from structlog.testing import capture_logs

from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError
from app.core.production_checks import (
    ensure_production_config,
    production_problems,
)
from tests.core.production_config import (
    LOCAL_APP_DSN,
    LOCAL_OWNER_DSN,
    SECRETS,
    valid,
)

# One case per rule: (overrides on a valid config, the one setting reported).
RULES: list[tuple[str, dict[str, Any], str]] = [
    ("auth_fake", {"auth_provider": "fake"}, "AUTH_PROVIDER"),
    ("auth_unknown", {"auth_provider": "saml"}, "AUTH_PROVIDER"),
    ("auth_issuer_unset", {"auth_issuer": None}, "AUTH_ISSUER"),
    ("auth_issuer_blank", {"auth_issuer": "  "}, "AUTH_ISSUER"),
    ("auth_jwks_unset", {"auth_jwks_url": None}, "AUTH_JWKS_URL"),
    ("auth_jwks_blank", {"auth_jwks_url": ""}, "AUTH_JWKS_URL"),
    ("auth_parties_empty", {"auth_authorized_parties": []}, "AUTH_AUTHORIZED_PARTIES"),
    ("auth_parties_blank", {"auth_authorized_parties": [" "]}, "AUTH_AUTHORIZED_PARTIES"),
    ("clerk_webhook_secret", {"auth_webhook_secret": None}, "AUTH_WEBHOOK_SECRET"),
    ("clerk_webhook_blank", {"auth_webhook_secret": ""}, "AUTH_WEBHOOK_SECRET"),
    ("messaging_fake", {"messaging_provider": "fake"}, "MESSAGING_PROVIDER"),
    ("mailer_fake", {"mailer_provider": "fake"}, "MAILER_PROVIDER"),
    ("mailer_unknown", {"mailer_provider": "smtp"}, "MAILER_PROVIDER"),
    ("ses_no_region", {"mailer_provider": "ses", "mailer_ses_region": None}, "MAILER_SES_REGION"),
    ("ses_blank_region", {"mailer_provider": "ses", "mailer_ses_region": " "}, "MAILER_SES_REGION"),
    ("kek_fake", {"field_encryption_provider": "fake"}, "FIELD_ENCRYPTION_PROVIDER"),
    ("kek_local_no_keys", {"field_encryption_keys": None}, "FIELD_ENCRYPTION_KEYS"),
    ("kek_local_blank_keys", {"field_encryption_keys": ""}, "FIELD_ENCRYPTION_KEYS"),
    ("vectors_fake", {"vector_provider": "fake"}, "VECTOR_PROVIDER"),
    ("storage_fake", {"storage_provider": "fake"}, "STORAGE_PROVIDER"),
    ("stream_memory", {"stream_provider": "memory"}, "STREAM_PROVIDER"),
    ("rate_limiter_memory", {"rate_limiter": "memory"}, "RATE_LIMITER"),
    ("webhook_transport_fake", {"webhook_transport": "fake"}, "WEBHOOK_TRANSPORT"),
    ("llm_fake", {"llm_provider_mode": "fake"}, "LLM_PROVIDER_MODE"),
    ("embeddings_fake", {"embedding_provider": "fake"}, "EMBEDDING_PROVIDER"),
    ("speech_fake", {"speech_provider_mode": "fake"}, "SPEECH_PROVIDER_MODE"),
    ("ocr_fake", {"ocr_provider": "fake"}, "OCR_PROVIDER"),
    ("s3_access_local", {"s3_access_key": "rustfsadmin"}, "S3_ACCESS_KEY"),
    ("s3_secret_local", {"s3_secret_key": "rustfsadmin"}, "S3_SECRET_KEY"),
    ("db_app_local", {"postgres_dsn": LOCAL_APP_DSN}, "POSTGRES_DSN"),
    ("db_owner_local", {"postgres_migrate_dsn": LOCAL_OWNER_DSN}, "POSTGRES_MIGRATE_DSN"),
    (
        "db_app_owner_password",
        {"postgres_dsn": "postgresql+asyncpg://app:eximflow_owner@db.internal/eximflow"},
        "POSTGRES_DSN",
    ),
    (
        "cors_localhost",
        {"cors_origins": ["https://app.example.test", "http://localhost:3000"]},
        "CORS_ORIGINS",
    ),
    ("cors_localhost_upper", {"cors_origins": ["HTTP://LOCALHOST"]}, "CORS_ORIGINS"),
    # ADR 0066: only exact https:// origins, not just "no localhost".
    ("cors_plain_http", {"cors_origins": ["http://app.example.test"]}, "CORS_ORIGINS"),
    ("cors_wildcard", {"cors_origins": ["*"]}, "CORS_ORIGINS"),
    ("cors_with_path", {"cors_origins": ["https://app.example.test/app"]}, "CORS_ORIGINS"),
    ("cors_https_wildcard", {"cors_origins": ["https://*.example.test"]}, "CORS_ORIGINS"),
    ("hsts_off", {"hsts": False}, "HSTS"),
    # Beyond the #18 contract, approved in review (ADR 0260 §2).
    ("ai_budget_memory", {"ai_budget_store": "memory"}, "AI_BUDGET_STORE"),
    ("lock_store_memory", {"lock_store": "memory"}, "LOCK_STORE"),
    ("document_renderer_fake", {"document_renderer": "fake"}, "DOCUMENT_RENDERER"),
    ("composio_fake", {"composio_provider": "fake"}, "COMPOSIO_PROVIDER"),
    ("tracking_fake", {"tracking_provider": "fake"}, "TRACKING_PROVIDER"),
    ("pdf_renderer_html", {"pdf_renderer": "html"}, "PDF_RENDERER"),
    ("screening_list_fake", {"screening_lists": "us_csl, FAKE ,uk_sl"}, "SCREENING_LISTS"),
]


@pytest.mark.parametrize("app_env", [AppEnv.STAGING, AppEnv.PRODUCTION])
@pytest.mark.parametrize(
    ("overrides", "setting"), [(o, s) for _, o, s in RULES], ids=[i for i, _, _ in RULES]
)
def test_each_rule_reports_its_setting(
    overrides: dict[str, Any], setting: str, app_env: AppEnv
) -> None:
    problems = production_problems(valid(app_env, **overrides))
    assert [p.setting for p in problems] == [setting]
    with pytest.raises(ConfigError, match=f"1 problems:\n  - {setting}: "):
        ensure_production_config(valid(app_env, **overrides))


def test_ac1_every_problem_listed_no_secrets() -> None:
    settings = valid(
        auth_provider="fake",
        auth_issuer=None,
        auth_jwks_url=None,
        auth_authorized_parties=[],
        messaging_provider="fake",
        mailer_provider="fake",
        field_encryption_provider="fake",
        vector_provider="fake",
        storage_provider="fake",
        stream_provider="memory",
        rate_limiter="memory",
        webhook_transport="fake",
        llm_provider_mode="fake",
        embedding_provider="fake",
        speech_provider_mode="fake",
        ocr_provider="fake",
        s3_access_key="rustfsadmin",
        s3_secret_key="rustfsadmin",
        postgres_dsn=LOCAL_APP_DSN,
        postgres_migrate_dsn=LOCAL_OWNER_DSN,
        cors_origins=["http://localhost:3000"],
        hsts=False,
        ai_budget_store="memory",
        lock_store="memory",
        document_renderer="fake",
        composio_provider="fake",
        tracking_provider="fake",
        pdf_renderer="html",
        screening_lists="fake",
    )
    expected = {
        "AUTH_PROVIDER",
        "AUTH_ISSUER",
        "AUTH_JWKS_URL",
        "AUTH_AUTHORIZED_PARTIES",
        "MESSAGING_PROVIDER",
        "MAILER_PROVIDER",
        "FIELD_ENCRYPTION_PROVIDER",
        "VECTOR_PROVIDER",
        "STORAGE_PROVIDER",
        "STREAM_PROVIDER",
        "RATE_LIMITER",
        "WEBHOOK_TRANSPORT",
        "LLM_PROVIDER_MODE",
        "EMBEDDING_PROVIDER",
        "SPEECH_PROVIDER_MODE",
        "OCR_PROVIDER",
        "S3_ACCESS_KEY",
        "S3_SECRET_KEY",
        "POSTGRES_DSN",
        "POSTGRES_MIGRATE_DSN",
        "CORS_ORIGINS",
        "HSTS",
        "AI_BUDGET_STORE",
        "LOCK_STORE",
        "DOCUMENT_RENDERER",
        "COMPOSIO_PROVIDER",
        "TRACKING_PROVIDER",
        "PDF_RENDERER",
        "SCREENING_LISTS",
    }
    with pytest.raises(ConfigError) as caught:
        ensure_production_config(settings)
    message = str(caught.value)
    assert message.startswith(f"Unsafe configuration: {len(expected)} problems:\n")
    for setting in expected:
        assert f"  - {setting}: " in message
    assert {p["setting"] for p in caught.value.details["problems"]} == expected  # type: ignore[index]
    for secret in [
        *SECRETS.values(),
        "rustfsadmin",
        "eximflow_app:eximflow_app",
        "eximflow_owner@",
    ]:
        assert secret not in message


async def test_ac1_lifespan_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.main as main

    monkeypatch.setattr(
        main, "get_settings", lambda: valid(auth_provider="fake", mailer_provider="fake")
    )
    started = False
    with pytest.raises(ConfigError, match="2 problems") as caught:
        async with main.lifespan(FastAPI()):
            started = True
    assert not started
    assert "AUTH_PROVIDER" in str(caught.value)
    assert "MAILER_PROVIDER" in str(caught.value)


def test_example_from_the_ticket() -> None:
    settings = valid(auth_provider="fake", mailer_provider="fake", field_encryption_provider="fake")
    with pytest.raises(ConfigError) as caught:
        ensure_production_config(settings)
    assert str(caught.value) == (
        "Unsafe configuration: 3 problems:\n"
        "  - AUTH_PROVIDER: 'fake' is development/test only (use clerk or oidc)\n"
        "  - MAILER_PROVIDER: 'fake' is development/test only\n"
        "  - FIELD_ENCRYPTION_PROVIDER: 'fake' is development/test only"
    )


def test_ac1_problems_are_logged_by_name_only() -> None:
    with capture_logs() as logs, pytest.raises(ConfigError):
        ensure_production_config(valid(s3_secret_key="rustfsadmin"))
    [event] = [e for e in logs if e["event"] == "unsafe_configuration"]
    assert event["log_level"] == "error"
    [line] = event["problems"]
    assert line.startswith("S3_SECRET_KEY: is the local development default")
    assert "rustfsadmin" not in str(logs)


@pytest.mark.parametrize("app_env", [AppEnv.DEVELOPMENT, AppEnv.TEST])
def test_ac2_dev_and_test_have_no_problems(app_env: AppEnv) -> None:
    # The local defaults (every fake, rustfsadmin, local DSNs, localhost CORS) and worse.
    local = Settings(_env_file=None, app_env=app_env)  # type: ignore[call-arg]
    worst = valid(
        app_env,
        auth_provider="fake",
        auth_issuer=None,
        mailer_provider="fake",
        field_encryption_provider="fake",
        llm_provider_mode="fake",
        hsts=False,
        cors_origins=["http://localhost:3000"],
        ai_default_mode="on",
    )
    for settings in (local, worst):
        assert production_problems(settings) == []
        with capture_logs() as logs:
            ensure_production_config(settings)
        assert logs == []


def test_ac2_the_test_suite_runs_in_test() -> None:
    from app.core.config import get_settings

    assert get_settings().app_env is AppEnv.TEST
    assert production_problems(get_settings()) == []


@pytest.mark.parametrize("app_env", [AppEnv.STAGING, AppEnv.PRODUCTION])
def test_ac5_valid_production_config_passes(app_env: AppEnv) -> None:
    settings = valid(app_env)
    assert production_problems(settings) == []
    ensure_production_config(settings)


def test_ses_with_a_region_passes() -> None:
    settings = valid(mailer_provider="ses", mailer_ses_region="eu-west-1")
    assert production_problems(settings) == []


def test_ac5_oidc_needs_no_webhook_secret() -> None:
    assert production_problems(valid(auth_provider="oidc", auth_webhook_secret=None)) == []


def test_ac5_task_role_and_explicit_hsts_pass() -> None:
    settings = valid(s3_access_key="AKIASYNTHETIC", s3_secret_key="synthetic", hsts=True)
    assert production_problems(settings) == []


async def test_ac5_lifespan_starts_with_a_valid_config(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.main as main

    async def no_collections(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(main, "get_settings", lambda: valid())
    monkeypatch.setattr(main, "ensure_vector_collections", no_collections)
    started = False
    async with main.lifespan(FastAPI()):
        started = True
    assert started


def test_virus_scanner_none_is_a_warning_not_a_problem() -> None:
    settings = valid(virus_scanner="none")
    assert production_problems(settings) == []
    with capture_logs() as logs:
        ensure_production_config(settings)
    assert [e["event"] for e in logs] == ["virus_scanner_off"]
    assert logs[0]["log_level"] == "warning"


def test_ac6_worker_init_runs_check(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers import celery_app

    bad = valid(auth_provider="fake", messaging_provider="fake")
    monkeypatch.setattr(celery_app, "get_settings", lambda: bad)
    with pytest.raises(SystemExit) as caught:
        celery_app.ensure_production_config_or_exit()
    assert isinstance(caught.value.code, str)
    assert caught.value.code.startswith("Unsafe configuration: 2 problems:")
    assert "AUTH_PROVIDER" in caught.value.code
    assert "MESSAGING_PROVIDER" in caught.value.code
    assert isinstance(caught.value.__cause__, ConfigError)

    monkeypatch.setattr(celery_app, "get_settings", lambda: valid())
    celery_app.ensure_production_config_or_exit()  # a valid cell starts


@pytest.mark.parametrize("signal_name", ["worker_init", "beat_init"])
def test_ac6_worker_and_beat_signals_stop_the_process(
    signal_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Celery swallows an `Exception` from a signal receiver; the hook must still stop the
    process when the worker or beat starts."""
    from celery import signals

    from app.workers import celery_app

    monkeypatch.setattr(celery_app, "get_settings", lambda: valid(hsts=False))
    with pytest.raises(SystemExit, match="HSTS"):
        getattr(signals, signal_name).send(sender=None)

    monkeypatch.setattr(celery_app, "get_settings", lambda: valid())
    responses = getattr(signals, signal_name).send(sender=None)
    assert (celery_app.ensure_production_config_or_exit, None) in responses


def test_ac6_dev_worker_starts_unchanged() -> None:
    from celery import signals

    from app.workers import celery_app

    responses = signals.worker_init.send(sender=None)  # the test settings: nothing to refuse
    assert (celery_app.ensure_production_config_or_exit, None) in responses


def test_unparseable_dsn_and_cell_s3_keys_pass() -> None:
    # A DSN that is not a URL is not reported (the engine refuses it when it connects).
    assert production_problems(valid(postgres_dsn="not a url")) == []
    assert production_problems(valid(s3_access_key=SecretStr("x"))) == []


def test_cors_exact_https_origins_pass() -> None:
    settings = valid(cors_origins=["https://app.example.test", "https://app.example.test:8443/"])
    assert production_problems(settings) == []


def _quiet_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """`create_app` without re-configuring logging (that would drop `capture_logs`), tracing or
    metrics for the whole test session."""
    import app.main as main

    for name in ("configure_logging", "configure_tracing", "configure_metrics"):
        monkeypatch.setattr(main, name, lambda *_: None)


def test_create_app_lists_every_problem_before_single_setting_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Field encryption keys and strict CORS used to fail first with one message each; the API now
    refuses with the full list (approved deviation from "one call in the lifespan")."""
    import app.main as main

    bad = valid(field_encryption_provider="fake", cors_origins=["*"], mailer_provider="fake")
    _quiet_startup(monkeypatch)
    monkeypatch.setattr(main, "get_settings", lambda: bad)
    with pytest.raises(ConfigError) as caught:
        main.create_app()
    message = str(caught.value)
    assert message.startswith("Unsafe configuration: 3 problems:")
    for setting in ("FIELD_ENCRYPTION_PROVIDER", "CORS_ORIGINS", "MAILER_PROVIDER"):
        assert f"  - {setting}: " in message


async def test_create_app_and_lifespan_log_the_ai_warning_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.main as main

    async def no_collections(*_: Any, **__: Any) -> None:
        return None

    cell = valid(ai_default_mode="on", virus_scanner="none")
    _quiet_startup(monkeypatch)
    monkeypatch.setattr(main, "get_settings", lambda: cell)
    monkeypatch.setattr(main, "get_key_encryption_keys", lambda: None)
    monkeypatch.setattr(main, "ensure_vector_collections", no_collections)

    with capture_logs() as logs:
        app = main.create_app()
        async with main.lifespan(app):
            pass
    events = [e["event"] for e in logs]
    assert events.count("ai_default_mode_on") == 1
    assert events.count("virus_scanner_off") == 1


def test_lifespan_check_still_refuses_without_warnings() -> None:
    with capture_logs() as logs, pytest.raises(ConfigError, match="HSTS"):
        ensure_production_config(valid(hsts=False, ai_default_mode="on"), log_warnings=False)
    assert [e["event"] for e in logs] == ["unsafe_configuration"]
