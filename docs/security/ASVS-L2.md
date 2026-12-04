# OWASP ASVS 4.0.3 Level 2: EximFlow backend

Checklist for M12 (BUILD_PROMPT §12, ADR 0066). Scope: this repository (REST + SSE API, workers,
data stores through ports). Out of scope here: the Next.js app (separate repo: browser-side V3/V5
controls, CSP for pages), Clerk's hosted sign-in (V2 credential storage, MFA) and AWS account
controls (ADR 0069, proposed).

Status: **Met** (code + test), **Partial** (met with a stated limit), **Gap** (open, with owner
action), **N/A** (doesn't apply, with the reason). Last reviewed 2026-12-01.

## Summary

| Chapter | Met | Partial | Gap | N/A |
|---|---|---|---|---|
| V1 Architecture | 9 | 2 | 1 | 0 |
| V2 Authentication | 3 | 1 | 0 | most (Clerk) |
| V3 Session management | 3 | 0 | 0 | cookies (none) |
| V4 Access control | 6 | 0 | 0 | 0 |
| V5 Validation, sanitization, encoding | 10 | 1 | 0 | 2 |
| V6 Stored cryptography | 5 | 1 | 1 | 0 |
| V7 Errors and logging | 6 | 1 | 0 | 0 |
| V8 Data protection | 6 | 1 | 1 | 0 |
| V9 Communications | 2 | 1 | 0 | 0 |
| V10 Malicious code | 3 | 1 | 0 | 0 |
| V11 Business logic | 4 | 0 | 0 | 0 |
| V12 Files and resources | 6 | 1 | 0 | 1 |
| V13 API and web service | 6 | 0 | 0 | 1 |
| V14 Configuration | 8 | 1 | 1 | 0 |

## V1 Architecture, design and threat modelling

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 1.1.2 | Threat modelling per design change | Partial | ADRs record threats per module (0016 quarantined readers, 0036 intake screen, 0059 Purser taint, 0067 encryption). No single threat model document: **gap, owner to schedule** a STRIDE pass per cell (ADR 0069). |
| 1.2.1 | Least privilege for components | Met | DB roles: app (no BYPASSRLS, owns nothing), owner (migrations), scheduler (NOLOGIN, owns only count functions) — ADR 0006, `infra/postgres/init.sql`, `tests/integration/test_rls*.py`. Container runs as uid 10001, code read-only (`Dockerfile`). |
| 1.4.1 | Access control enforced at a trusted service layer | Met | `require(Permission.X)` on every router (`app/api/deps.py`), RLS in Postgres as the second layer (`app/db/rls.py`), `tests/integration/test_rls_all_tables.py`. |
| 1.4.4 | Single, vetted access control mechanism | Met | `app/core/permissions.py` is the only role→permission map. |
| 1.5.1 | Input and output requirements defined | Met | Pydantic schemas (`StrictModel`, `extra=forbid`) on every body; responses are `response_model`s. |
| 1.6.1 | Explicit key management policy | Met | ADR 0067 (KEK port, keyring, rotation), `docs/runbooks/rotating-secrets.md`. |
| 1.7.1 | Common logging format | Met | structlog JSON in production with `cell_id`, `tenant_id`, `request_id` (`app/core/logging.py`, `app/core/middleware.py`). |
| 1.8.1 | Sensitive data identified and classified | Met | Bank details (`canonical_fields.is_sensitive`), message bodies (stored in object storage, never logged), PII in parties/contacts. |
| 1.9.1 | Encrypted communication between components | Partial | Locally plain (compose network). Cells: TLS to RDS/ElastiCache/S3 and ALB TLS termination are in ADR 0069 (proposed). |
| 1.11.1 | Business logic flows documented | Met | BUILD_PROMPT §8 + ADRs per workflow; approvals (ADR 0026). |
| 1.12.2 | Uploaded files served safely | Met | Files are served only by short-lived signed URLs from object storage, never from the API origin, with `Content-Disposition: attachment` (`app/clients/storage/base.py`). |
| 1.14.6 | No unsupported/insecure client technologies | Met | REST + SSE only. |

## V2 Authentication

Authentication is delegated to Clerk (OIDC, ADR 0037); password storage, MFA, recovery and
credential stuffing protection on the sign-in form are Clerk's (N/A here).

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 2.2.1 | Anti-automation against credential stuffing / brute force | Met | Refused bearer tokens are counted per client IP; past `AUTH_FAILURES_PER_MINUTE` the API answers 429 with `Retry-After` (`app/api/ratelimits.py`, `tests/api/test_ratelimits.py`). |
| 2.5.x / 2.7.x | Recovery, OTP | N/A | Clerk. |
| 2.10.1 | Service authentication: no static credentials in code | Met | Every secret is a `SecretStr` setting from env/secret manager (`app/core/config.py`); gitleaks in CI (`.gitleaks.toml`). |
| 2.10.4 | Secrets not in source | Met | Secret scan job in `.github/workflows/ci.yml`; `.env` git-ignored; `make secrets`. |
| 2.10.2 | Default credentials not used in production | Partial | Local defaults (RustFS `rustfsadmin`, DB role passwords in `init.sql`) are development-only; production refuses fake providers (`allows_fakes`) but the S3 adapter still always sends static keys (ADR 0069 notes the task-role change needed before a cell). |

## V3 Session management

No server-side sessions or cookies: every request carries a short-lived Clerk JWT.

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 3.5.2 | Tokens validated server-side (signature, expiry, audience) | Met | `app/clients/auth/oidc.py`: JWKS, algorithm allow-list, `exp`/`iat`/`sub` required, audience and `azp` (authorized parties) checks, small leeway. `tests/clients/test_oidc.py`. |
| 3.5.3 | Stateless tokens use signatures and protect against algorithm attacks | Met | `ALLOWED_ALGORITHMS = ["RS256", "ES256"]` (no `none`, no HMAC key confusion), `tests/clients/test_oidc.py`. |
| 3.3.x | Logout/timeout | Met | Token lifetime set in Clerk (short); disabling a membership or user takes effect on the next request (`AuthService.resolve` reads the DB every request). Deleted/suspended workspaces are refused (`tests/integration/data_rights/test_workspace_delete.py`). |

## V4 Access control

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 4.1.1 | Enforced server-side | Met | Router dependencies + RLS. |
| 4.1.3 | Least privilege | Met | Roles owner/admin/ops/finance/viewer (`app/core/permissions.py`); admins can't move money or take the workspace's data (`workspace:data` is owner-only, ADR 0068). |
| 4.1.5 | Fail securely | Met | Missing tenant context → no rows (RLS predicate with `NULLIF`, `app/db/rls.py`); tasks without a tenant refuse to run (`app/workers/base.py`). |
| 4.2.1 | IDOR protection | Met | RLS on every tenant table; cross-tenant reads return 404 (`tests/integration/test_rls_all_tables.py`, per-module `test_*_rls.py`, `test_other_workspace_cannot_see_the_request`). Vectors: tenant filter added by the store (`app/clients/vectors/base.py`). Object keys always under `tenants/<id>/` (`tenant_key`). |
| 4.2.2 | CSRF protection | Met | Bearer tokens (not cookies); JSON-only bodies (415 otherwise) and explicit CORS origins (`app/core/http_security.py`, `tests/core/test_http_security.py`). |
| 4.3.1 | Admin interfaces protected | Met | No separate admin UI; owner-level operations need `members:manage`/`workspace:data` and are rate-limited per user. |

## V5 Validation, sanitization and encoding

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 5.1.1 | HTTP parameter pollution | Met | Typed query/path params (FastAPI), unknown body fields rejected (`StrictModel`). |
| 5.1.3 | Positive input validation | Met | Pydantic types, `CheckConstraint`s mirroring enums (ADR 0006), deterministic validators (`app/validators/`). |
| 5.1.4 | Structured data strongly typed | Met | Money `Decimal`, codes validated (ISO 6346, UN/LOCODE, IBAN/BIC, HS...). |
| 5.2.4 | No eval / dynamic code | Met | ruff `S307` (eval) enforced; document templates render in Jinja's `ImmutableSandboxedEnvironment` (`app/services/compose/rendering.py`, ADR 0052). |
| 5.2.5 | Template injection | Met | Templates render in `ImmutableSandboxedEnvironment` with `autoescape=True` and `StrictUndefined` (`app/services/compose/rendering.py`). |
| 5.2.6 | SSRF | Partial | The API never fetches user-supplied URLs; provider base URLs come from settings. Composio/tracking payload URLs are not fetched. Gap: no egress allow-list at the network level yet (ADR 0069 VPC egress via NAT; proposal to add). |
| 5.3.1 | Output encoding for the context | Met | JSON responses only; HTML drafts are produced by the renderer with autoescape and returned as files. |
| 5.3.4 | SQL injection | Met | SQLAlchemy bound parameters everywhere; raw `text()` only with bound params; ruff `S608` on `app/`; identifiers in RLS SQL validated (`app/db/rls.py::_ident`). |
| 5.3.8 | OS command injection | Met | Only Tesseract via `pytesseract` with fixed arguments; ruff `S602/S603/S605`. |
| 5.5.2 | Untrusted XML / deserialization | Met | No pickle/XML parsing of untrusted input; Celery accepts JSON only (`accept_content=["json"]`). |
| 5.x | Prompt injection (LLM-specific, beyond ASVS) | Met | Quarantined readers without tools (ADR 0016), outbound content scanner (`app/core/outbound_scanner.py`), Purser taint tracking (ADR 0059), injection eval cases. |
| 5.1.5 | URL redirects | N/A | The API issues no redirects to user-supplied locations. |
| 5.4.x | Memory safety | N/A | Python. |

## V6 Stored cryptography

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 6.1.1 | Regulated private data encrypted at rest | Met | Bank details: application-level envelope encryption, AES-256-GCM, tenant/table/column bound (ADR 0067, `app/db/field_encryption.py`, `tests/integration/documents/test_field_encryption.py`). Disk/volume encryption in cells (RDS, S3 SSE-KMS; ADR 0069). |
| 6.2.1 | Modules fail securely | Met | Decryption failures raise (`FieldDecryptionError`), never return ciphertext/plaintext guesses; tampering tests in `tests/db/test_field_encryption.py`. |
| 6.2.2 | Industry-proven algorithms | Met | `cryptography` AESGCM; HMAC-SHA256 webhooks (`app/core/webhook_signing.py`) with constant-time compare. |
| 6.2.5 | No insecure modes / reuse | Met | Random 96-bit nonces, DEK rotated every 2^20 values (`DEK_MAX_USES`). |
| 6.3.1 | Random numbers from a CSPRNG | Met | `os.urandom` / `AESGCM.generate_key`; ruff `S311` flags `random` in `app/`. |
| 6.4.1 | Key management (KMS / vault) | Partial | KEK port with a `local` keyring from the secret manager; an AWS KMS adapter is `TODO(verify)` with the first cell (ADR 0067/0069). |
| 6.1.x | Other personal data (message bodies, model inputs) encrypted at field level | Gap | Message bodies live in object storage (SSE in cells); `ai_runs`/`llm_calls` JSON may contain account numbers in plaintext (RLS + redaction only). Owner decision: extend envelope encryption to `llm_calls` inputs/outputs or stop storing them (ADR 0067 consequences). |

## V7 Error handling and logging

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 7.1.1 | No credentials or session tokens in logs | Met | Key-based + value-based redaction (bearer, JWT, DSN passwords, signed URL params, IBANs) for structlog and stdlib loggers; a test scans every log call in `app/` (`tests/core/test_logging_redaction.py`). |
| 7.1.2 | No other sensitive data in logs | Met | Bodies/text/content/quote keys redacted; message bodies never logged; audit `changes` mask sensitive fields (`app/core/diff.py`). |
| 7.1.3 | Security-relevant events logged | Met | Auth failures (`app_error` with class), rate limiting (`rate_limited`), workspace export/delete (audit + `workspace_*` logs), approvals (audit). |
| 7.1.4 | Logs have the information to investigate | Met | `request_id` (also `x-request-id` and problem `traceId`), tenant, user, cell, ISO timestamps (UTC). |
| 7.3.1 | Log injection | Met | JSON renderer escapes values. |
| 7.3.3 | Logs protected | Partial | Shipped to CloudWatch with retention (ADR 0069, proposed); locally stdout. |
| 7.4.1 | Generic error message with a reference id | Met | RFC 9457 problem+json with `traceId`; unhandled errors are "Internal server error." (`app/core/exceptions.py`, `tests/api/test_errors.py`). |

## V8 Data protection

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 8.1.1 | Sensitive data not cached by clients/proxies | Met | `Cache-Control: no-store` on every response unless an endpoint sets a policy (public reference data only) (`SecurityHeadersMiddleware`). |
| 8.2.x | Client-side storage | N/A here | Frontend repo. |
| 8.3.1 | Sensitive data in body/headers, not URLs | Met | Tokens in `Authorization`; SSE supports `Last-Event-ID` header; signed file URLs are short-lived and scrubbed from logs. |
| 8.3.2 | Users can export and delete their data | Met | `POST /workspace/exports`, `POST /workspace/deletion-request` with statutory retention (ADR 0068, `tests/integration/data_rights/`). |
| 8.3.4 | Sensitive data identified with a retention policy | Met | Statutory record retention per country pack (`RecordRetention`), export archives expire after 7 days. |
| 8.3.6 | Sensitive data overwritten/removed after use | Partial | Export archives deleted by timer; temp files are spooled and closed. Backups keep deleted data up to 35 days (documented). |
| 8.3.5 | Access to sensitive data audited | Met | Bank details masked for people without `finance:read` (ADR 0031); changes audited without values. |
| 8.1.6 | Backups protected | Gap | RDS/S3 backup encryption and access are in ADR 0069 (proposed). Restore drill exists (`scripts/restore_drill.sh`). |

## V9 Communications

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 9.1.1 | TLS for all client connectivity | Met (in cells) | TLS ends at the ALB (ADR 0069); HSTS sent in production (`SecurityHeadersMiddleware`); uvicorn trusts `X-Forwarded-*` only from `FORWARDED_ALLOW_IPS`. |
| 9.2.1 | TLS to back-end services | Partial | Provider SDKs use HTTPS; RDS/ElastiCache TLS settings are `TODO(verify)` in ADR 0069. |
| 9.2.2 | Outbound TLS verified | Met | Default certificate verification in httpx/boto3/SDKs; no `verify=False` (ruff `S501`). |

## V10 Malicious code

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 10.3.2 | Dependencies from trusted sources, pinned | Met | `uv.lock` (hashes), `uv sync --locked` in CI and the image. |
| 10.3.x | Known-vulnerable components | Met | `pip-audit` CI job (`make audit`); Trivy image scan in the release workflow. |
| 10.2.x | No backdoors/time bombs (static analysis) | Met | ruff `S` (flake8-bandit) rules on `app/` with only `S101` ignored globally (`tests/test_security_tooling.py`). |
| 10.3.1 | Auto-update / integrity of the app | Partial | Images built once per tag and pushed to ECR with immutable tags (release workflow, disabled until AWS exists). Release workflow signs each pushed image by digest with cosign keyless (GitHub OIDC); verify with docs/runbooks/verify-release-image.md. Not exercised until AWS exists. |

## V11 Business logic

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 11.1.1 | Flows in sequential order | Met | State machines (shipments ADR 0020, documents ADR 0024, approvals). |
| 11.1.2 | Business limits | Met | Approval limits per member, autonomy policies, per-recipient send limits (ADR 0026/0027), AI budgets (ADR 0013). |
| 11.1.4 | Anti-automation on high-value functions | Met | Rate limits on sign-in failures, webhooks and owner-level actions (`app/api/ratelimits.py`). |
| 11.1.6 | Race conditions | Met | Row locks + `version`/`If-Match` (`ShipmentCoordinator`, ADR 0002), idempotency keys, outbox unique keys. |

## V12 Files and resources

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 12.1.1 | No large files that could fill storage / memory | Met | Request body limits before parsing (`BodySizeLimitMiddleware`: JSON 1 MB, uploads = file limit + 1 MB, webhooks 5 MB), per-endpoint streaming caps (`read_capped`), page limits (`DOCUMENT_MAX_PAGES`), import row/column limits. A test requires every upload route to be listed. |
| 12.1.2 | Compressed files / decompression bombs | Partial | Rendering limits (pixels, pages) bound image decompression (ADR 0029); XLSX imports limited by bytes/rows/columns (openpyxl read-only). No ZIP uploads accepted. |
| 12.1.3 | Per-user quota | Met | Body limits + rate limits; AI budgets per tenant. |
| 12.2.1 | File type validated by content | Met | Magic bytes, not names or client types (`app/core/files.py`). |
| 12.3.1 | Filename metadata not used for paths | Met | Content-addressed keys (`sha256`); names sanitised for display and archives (`app/core/files.py`, `_safe_filename`). |
| 12.4.1 | Files stored outside the web root | Met | Object storage; served by signed URLs. |
| 12.4.2 | Virus scanning | Met (hook) | `VirusScanner` port (ADR 0030); real scanner adapter chosen per cell (proposal). |
| 12.6.1 | SSRF via file URLs | N/A | No URL-based uploads. |

## V13 API and web service

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 13.1.1 | Same encodings/parsers everywhere | Met | JSON only (strict content types) + multipart on upload routes. |
| 13.1.3 | No sensitive data in URLs | Met | See 8.3.1. |
| 13.1.4 | Authorization at URI and resource level | Met | Router permission + RLS per row. |
| 13.1.5 | Content-Type validated | Met | 415 for non-JSON bodies (`StrictContentTypeMiddleware`); signed webhooks exempt by design. |
| 13.2.1 | Enabled HTTP methods are valid for the resource | Met | Explicit FastAPI routes; CORS allows only GET/POST/PUT/PATCH/DELETE. |
| 13.2.3 | CSRF for cookie-based APIs | N/A | Bearer tokens. |
| 13.2.5 | Request Content-Type checked | Met | As 13.1.5. |
| 13.2.6 | Headers/CORS | Met | Exact `https://` origins outside development (boot fails otherwise), explicit allowed headers (`tests/core/test_http_security.py`). |

## V14 Configuration

| # | Control | Status | Where / evidence |
|---|---|---|---|
| 14.1.1 | Secure, repeatable, automatable builds | Met | Multi-stage `Dockerfile`, `uv sync --locked --no-dev`, release workflow. |
| 14.1.5 | Configuration integrity | Met | Settings validated at boot; fakes refused outside development/test (factories raise `ConfigError`); missing field-encryption keys stop the process. |
| 14.2.1 | Components up to date | Met | pip-audit + Trivy. |
| 14.2.2 | Unneeded features removed | Met | Slim runtime (no compilers/uv), `/docs` disabled in production, `Server` header off (`--no-server-header`). |
| 14.2.3 | Assets from CDNs have SRI | N/A here | API serves no pages (dev docs only). |
| 14.3.2 | Debug modes off in production | Met | `APP_ENV=production` default in the image; JSON logs; no debug endpoints. |
| 14.3.3 | Headers don't reveal versions | Met | No `Server` header (`--no-server-header`); health endpoints report dependency status, not component versions. |
| 14.4.x | Security headers | Met | `X-Content-Type-Options`, `X-Frame-Options: DENY`, CSP `default-src 'none'`, `Referrer-Policy`, COOP/CORP, HSTS in production (`tests/core/test_http_security.py`). |
| 14.5.3 | CORS allow-list | Met | See 13.2.6. |
| 14.2.4 | SBOM / container scanning | Partial | Trivy in the release workflow; CycloneDX SBOM (Syft) uploaded as a workflow artifact and attached to the image as a cosign attestation. Not exercised until AWS exists. |
| 14.1.x | Infrastructure as code reviewed | Gap | Terraform skeletons (`deploy/terraform/`) have not been `terraform validate`d (no binary where written); owner to run validate/plan in CI once AWS exists. |

## Open items for the owner

1. Approve ADR 0069 (AWS cells) — closes 1.9.1, 7.3.3, 8.1.6, 9.2.1 and the KMS adapter (6.4.1).
2. Decide on model input/output storage (6.1.x gap above).
3. Approve ADR 0070 (Langfuse self-host) if LLM tracing is wanted in production.
4. Threat model per cell (1.1.2) and image signing / SBOM (10.3.1, 14.2.4).
5. Network egress allow-list for workers (5.2.6).
