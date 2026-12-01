# Rotating secrets

All secrets reach processes as environment variables from the secret manager (Secrets Manager in a
cell, ADR 0069; `.env` locally). Nothing secret is in the image, the repo or logs (log redaction,
ADR 0066). Rotate on a schedule (90 days for database passwords, yearly for KEKs), when a person
with access leaves, and at once on suspected exposure.

General procedure: add the new value next to the old one where the system supports two, roll the
services (ECS deployment / `docker compose --profile app up -d`), verify, then remove the old one.

| Secret | Setting | How to rotate |
|---|---|---|
| App DB role | `POSTGRES_DSN` (`eximflow_app`) | `ALTER ROLE eximflow_app PASSWORD '<new>'` as the owner/master, update the secret, roll api + workers + beat. Brief auth failures for connections opened in between: roll right after. For zero downtime, create `eximflow_app2` with the same grants and swap. |
| Owner DB role | `POSTGRES_MIGRATE_DSN` | Same; only the migrate task uses it. |
| Redis AUTH | `REDIS_URL`, `CELERY_BROKER_URL` | ElastiCache supports two AUTH tokens during rotation (`ROTATE` strategy) `TODO(verify)`. |
| S3 | `S3_ACCESS_KEY`/`S3_SECRET_KEY` | In a cell use the task role (no static keys); locally RustFS defaults. |
| LLM keys | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_API_KEY`, `JEV_API_KEY` | Create a new key in the provider console, update, roll, revoke the old key. The router skips a provider without a key, so a mistake degrades instead of failing. |
| Langfuse | `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` | New key pair in the Langfuse project, roll, delete old. |
| Composio | `COMPOSIO_API_KEY`, `COMPOSIO_WEBHOOK_SECRET` | API key: new key, roll, revoke. Webhook secret: re-create the webhook subscription (it returns a new secret), update, roll; deliveries signed with the old secret fail verification until rolled, and Composio retries them. |
| Clerk | `AUTH_WEBHOOK_SECRET` (Svix) | Svix supports rolling the signing secret with a grace period: roll in the Clerk dashboard, update, roll services. |
| Terminal49 / DCSA | `TERMINAL49_API_KEY`, `TERMINAL49_WEBHOOK_SECRET`, `DCSA_TNT_*` | New key; webhook secret by re-creating the webhook. |
| **Field encryption KEK** | `FIELD_ENCRYPTION_KEYS` | See below. |

## Field encryption keys (bank details, ADR 0067)

`FIELD_ENCRYPTION_KEYS` is a comma-separated keyring `kid:base64(32 bytes)`; the **first** key
wraps new data keys, every listed key can unwrap.

1. Generate a key with a new, never-used id:
   ```bash
   python -c "import os,base64;print('k2:'+base64.b64encode(os.urandom(32)).decode())"
   ```
2. Put it **first**, keep the old one: `FIELD_ENCRYPTION_KEYS=k2:<new>,k1:<old>`. Roll api and
   workers. New values are now wrapped with `k2`; old values still read with `k1`.
3. Re-wrap everything under `k2` (per tenant, idempotent, app role):
   ```bash
   uv run python scripts/reencrypt_fields.py
   ```
4. Check no value still uses the old key (inside each tenant scope):
   ```sql
   SELECT count(*) FROM document_fields WHERE value_text LIKE 'enc:v1:k1:%';
   ```
5. Only then remove `k1` from the keyring and roll. Keep a sealed backup of retired keys for as
   long as backups (35 days) may contain values wrapped with them.

Never reuse a key id. Losing every key listed makes bank details unreadable (they fail closed).
The same script encrypts values stored before field encryption was introduced.
