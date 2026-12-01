# 0066 · Production hardening baseline: containers, HTTP guards, rate limits, log redaction

- Status: accepted
- Date: 2026-12-01
- Implements: BUILD_PROMPT §12, §14, §16 M12; OWASP ASVS 4.0.3 L2 as the checklist (`docs/security/ASVS-L2.md`)

## Decision

1. **One image, four roles.** Multi-stage `Dockerfile` (uv, `--locked --no-dev`), slim Debian
   runtime with Pango/HarfBuzz for WeasyPrint and optional Tesseract (`WITH_TESSERACT=1`), non-root
   uid 10001, code owned by root (read-only for the process), `tini` as PID 1.
   `docker/entrypoint.sh api|worker|beat|migrate`; workers take `CELERY_QUEUES` so queue groups scale
   separately (`ai_heavy` alone). `docker compose --profile app` runs migrate → api, worker,
   worker-ai-heavy, beat against the local stack. Images default to `APP_ENV=production`, so fakes
   are refused unless the environment says otherwise.
2. **HTTP guards (pure ASGI, problem+json):**
   - security headers on every response (`nosniff`, `DENY` framing, `no-referrer`, COOP/CORP,
     a deny-all CSP except the dev docs, HSTS in production, `Cache-Control: no-store` unless the
     endpoint chose a policy);
   - body size limits before parsing: 1 MB JSON by default, upload routes their file limit + 1 MB,
     webhooks 5 MB; enforced from `Content-Length` and while streaming;
   - strict content types: bodies must be JSON (`application/json`, `application/*+json`); forms
     only on upload routes; signed webhooks exempt (signature covers the raw body);
   - CORS: explicit methods/headers; outside development/test every origin must be an exact
     `https://` origin (boot fails otherwise).
3. **Rate limits** on the existing `RateLimiter` port (Redis fixed windows): refused bearer tokens
   per client IP (429 after 30/min), webhooks per provider and IP (600/min, fail open), owner-level
   actions per user (member changes, integrations, workspace export/delete: 30/h, fail closed).
4. **Logs:** redaction is recursive (nested dicts/lists) and scrubs secrets inside strings
   (bearer tokens, JWTs, DSN passwords, signed-URL parameters, IBANs); the same filter is on stdlib
   handlers (uvicorn, httpx, Celery). A test scans every log call in `app/` for content-like keys.
5. **Supply chain:** `pip-audit` (dev) in CI against `uv.lock`, gitleaks secret scan in CI, ruff `S`
   (flake8-bandit) rules stay on for `app/` (Bandit equivalent), Trivy scan of the image in the
   release workflow.

## Consequences

- New `File()` endpoints must be added to the upload routes (a test fails otherwise).
- `HTTP_RATE_LIMITS=false` is for the hermetic test suite only.
