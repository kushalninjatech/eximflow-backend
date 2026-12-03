# 0260 · Production configuration policy: refuse unsafe configuration at startup; AI starts in shadow

- Status: accepted
- Date: 2026-12-03
- Implements: #18 (E03); owner decision of 2026-12-02 (every agentic AI job is built from day one,
  and reaches customers only after its shadow accuracy passes its gate)
- Extends: ADR 0066 (production hardening), ADR 0067/0069 (field encryption, cells), ADR 0080
  (AI switches)
- Amends: ADR 0212 Consequences ("`AI_DEFAULT_MODE` defaults to `on` in code; design-partner cells
  set `shadow`"): the code default stays `on`, but outside development and test an unset value now
  means `shadow`

## Context

Every provider factory (`app/clients/*/factory.py`) refuses its `fake`/`memory` value outside
development and test, but only when it is first used, and some are never used during startup. Many
defaults are local ones (`AUTH_PROVIDER=fake`, `MESSAGING_PROVIDER=fake`, `MAILER_PROVIDER=fake`,
`FIELD_ENCRYPTION_PROVIDER=fake`, RustFS and Postgres passwords from `docker-compose.yml`). A
misconfigured cell would start, serve requests and fail later, one setting at a time; and with
`AI_DEFAULT_MODE` defaulting to `on`, a cell that forgot to set it would run every AI job live.

## Decision

### 1. One startup check, every problem at once

`app/core/production_checks.py` (pure: reads `Settings`, imports no adapter):

- `production_problems(settings) -> list[ConfigProblem]` (`setting`, `problem`): `[]` for
  development and test.
- `ensure_production_config(settings)` raises `ConfigError("Unsafe configuration: <n> problems:
  …")` listing every problem, one line each (`  - SETTING: what is wrong`), and logs it as
  `unsafe_configuration`.

It runs before the process does any work:

- the API: in `create_app()` (`app/main.py`), before its older single-setting checks (the
  field-encryption keys, ADR 0067, and strict CORS, ADR 0066) can fail first with one message;
  and again first thing in the FastAPI lifespan, for any app served without that path. The
  lifespan call passes `log_warnings=False`, so each startup warning is logged once;
- workers and beat: on Celery's `worker_init` and `beat_init` signals (`app/workers/celery_app.py`),
  after `configure_logging()`, because workers send email and call models too. Celery's signal
  dispatch logs and swallows an `Exception` raised by a receiver, so the hook turns the
  `ConfigError` into `SystemExit` with the same message, which does stop the process.

Messages name the environment variable and the problem, never a secret value (provider names and
CORS origins are not secrets and are quoted).

### 2. The rules (`APP_ENV` = `staging` or `production`)

| Setting | Refused when |
|---|---|
| `AUTH_PROVIDER` | not `clerk` or `oidc` |
| `AUTH_ISSUER`, `AUTH_JWKS_URL` | unset or blank |
| `AUTH_AUTHORIZED_PARTIES` | empty |
| `AUTH_WEBHOOK_SECRET` | unset when `AUTH_PROVIDER=clerk` |
| `MESSAGING_PROVIDER` | `fake` |
| `MAILER_PROVIDER` | not `none` or a real adapter (none exists yet; SES arrives with E12) |
| `FIELD_ENCRYPTION_PROVIDER` | `fake`; with `local`, `FIELD_ENCRYPTION_KEYS` unset |
| `VECTOR_PROVIDER`, `STORAGE_PROVIDER`, `STREAM_PROVIDER`, `RATE_LIMITER`, `WEBHOOK_TRANSPORT` | `fake` or `memory` |
| `LLM_PROVIDER_MODE`, `EMBEDDING_PROVIDER`, `SPEECH_PROVIDER_MODE`, `OCR_PROVIDER` | `fake` |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | the local default `rustfsadmin` (empty is fine: the task role) |
| `POSTGRES_DSN`, `POSTGRES_MIGRATE_DSN` | password is the local `eximflow_app` or `eximflow_owner` |
| `CORS_ORIGINS` | any origin that is not an exact `https://` origin (ADR 0066's rule, reused from `cors_origins(strict=True)`: no wildcard, plain http, `localhost` over http or path) |
| `HSTS` | explicitly `false` |
| `AI_BUDGET_STORE`, `LOCK_STORE` | `memory` |
| `DOCUMENT_RENDERER`, `COMPOSIO_PROVIDER`, `TRACKING_PROVIDER` | `fake` |
| `PDF_RENDERER` | `html` (the HTML-only renderer makes no PDF) |
| `SCREENING_LISTS` | contains `fake` (the synthetic list) |

The last four rows go beyond the #18 ticket's contract (added at review): every other value the
factories accept only in development and test.

Logged at WARNING, never refused:

- `VIRUS_SCANNER=none` (`virus_scanner_off`): uploads are stored unscanned until the E12 scanner
  adapter exists; that ticket turns this into a rule.
- `AI_DEFAULT_MODE=on` (`ai_default_mode_on`, with `features`: every AI feature the deployment
  switches allow), see §3.

The E12 adapter tickets extend the accepted values (`MAILER_PROVIDER=ses`,
`FIELD_ENCRYPTION_PROVIDER=aws_kms`, `VIRUS_SCANNER=clamav`). `Settings.allows_fakes` and the
factories are unchanged: the factories still refuse fakes on use, this check refuses them first.

### 3. AI starts in shadow outside development and test

A `model_validator(mode="before")` on `Settings` sees which values came from the environment,
`.env` or arguments. When `APP_ENV` is `staging` or `production` and `AI_DEFAULT_MODE` was not given,
the effective value is `shadow`: AI jobs run on real events and are measured (ADR 0212), nothing
they produce reaches customers. Development and test keep `on` (the existing suites rely on it).

An explicit value is kept. To switch a gated job on deliberately, set `AI_DEFAULT_MODE=on` in the
cell's environment (and narrow it with the per-feature `AI_<FEATURE>_ENABLED` switches and the
workspace switches); the process then logs one `ai_default_mode_on` warning listing the features
that are on, so the choice is visible in every startup log.

## Consequences

- A cell's environment must set every rule above, including `POSTGRES_MIGRATE_DSN` for processes
  that never migrate (the default carries the local owner password).
- `.env.example` sets `AI_DEFAULT_MODE=on` for local development; a cell environment derived from it
  must drop that line (or the startup log carries the warning).
- `create_app()` runs the check before its two older import-time checks (field-encryption keys,
  ADR 0067; strict CORS, ADR 0066), so the API, workers and beat all list every problem at once.
- New providers with a `fake`/`memory` value add a rule here in the same change.
