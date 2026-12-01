# 0070 · Self-hosted Langfuse: local compose profile and one per cell

- Status: proposed (the owner must approve; this adds infrastructure, including ClickHouse)
- Date: 2026-12-01
- Implements: BUILD_PROMPT §14 (Langfuse traces for every graph run), §12 (data residency), §16 M12
- Builds on: ADR 0003 (cells), 0004 (ports and fakes), 0069 (AWS deployment per cell)

## Context

The app already traces LLM calls through the `LLMTracer` port (`app/clients/llmtrace/`). Its Langfuse adapter uses the langfuse Python SDK 5.x and is configured only through settings:

| Setting | Meaning | Default |
|---|---|---|
| `LLM_TRACING` | `none` or `langfuse` | `none` |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | project API keys | unset |
| `LANGFUSE_BASE_URL` | Langfuse server URL | unset |
| `LANGFUSE_CAPTURE_CONTENT` | send prompt and response bodies | **`false`** |

Trace ids are derived from `ai_runs.id` (`Langfuse.create_trace_id(seed=run_id)`), so each `ai_runs` row links straight to its trace. CLAUDE.md fixes "Langfuse (self-hosted) for LLM tracing", but no Langfuse server exists yet, locally or in a cell, so tracing is `none` everywhere.

### What Langfuse needs today

Checked on 2026-12-01 against https://langfuse.com/self-hosting, `docker-compose.yml` on langfuse/langfuse `main`, and the configuration, headless-initialization and authentication pages. The current major is **v4**: GitHub release v4.90.0 is from 2026-11-30, and the docs are labelled "Version: v4". v4 keeps the architecture introduced in v3:

| Component | Role | Image (verified on Docker Hub) |
|---|---|---|
| Langfuse Web | UI and public API, including the ingestion endpoint the SDK calls | `langfuse/langfuse:4.82.0` |
| Langfuse Worker | asynchronous ingestion: queue → ClickHouse | `langfuse/langfuse-worker:4.82.0` |
| PostgreSQL | transactional data (users, projects, API keys, prompts) | `postgres:17.12-alpine` (Langfuse's compose defaults to 17) |
| ClickHouse | traces, observations, scores (OLAP) | `clickhouse/clickhouse-server:26.3.62.3` (the exact pin in Langfuse's compose) |
| Redis / Valkey | queue (BullMQ) and cache. Needs `maxmemory-policy noeviction`. | `redis:7.4.12-alpine` (same as our stack) |
| S3 / blob storage | raw ingestion events (required) and media uploads | our RustFS locally (ADR 0007); S3 in cells |
| AI Gateway (beta, optional) | LLM features inside Langfuse | not used |

We pin 4.82.0 (released 2026-11-17) rather than the two-day-old 4.90.0. Langfuse's own compose pulls from `docker.langfuse.com/langfuse/...`; the same images are on Docker Hub, and we use Docker Hub for consistency. `TODO(verify)` whether Langfuse intends `docker.langfuse.com` to become the only registry.

Required configuration on both web and worker:
- `DATABASE_URL`
- `CLICKHOUSE_URL` (HTTP, 8123), `CLICKHOUSE_MIGRATION_URL` (native TCP, 9000), `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`
- `CLICKHOUSE_CLUSTER_ENABLED=false`. It defaults to `true`, and the docs say to set it to false for single-container setups.
- `REDIS_HOST` / `REDIS_PORT` / `REDIS_AUTH` (or `REDIS_CONNECTION_STRING`)
- `LANGFUSE_S3_EVENT_UPLOAD_*` (bucket, region, endpoint, keys, path style) and `LANGFUSE_S3_MEDIA_UPLOAD_*`
- `NEXTAUTH_URL` (public URL of web)
- `NEXTAUTH_SECRET` and `SALT`: `openssl rand -base64 32`
- `ENCRYPTION_KEY`: 64 hex chars, `openssl rand -hex 32`

Headless initialization (`LANGFUSE_INIT_ORG_ID`, `LANGFUSE_INIT_PROJECT_ID`, `LANGFUSE_INIT_PROJECT_PUBLIC_KEY`, `LANGFUSE_INIT_PROJECT_SECRET_KEY`, `LANGFUSE_INIT_USER_EMAIL`, `LANGFUSE_INIT_USER_PASSWORD`, plus optional names) creates the org, project, keys and first user at startup if they do not exist. That gives the local app fixed keys with no clicking. `AUTH_DISABLE_SIGNUP=true` closes public sign-up.

Langfuse is open source (MIT core). Some add-on features need a licence key ("Some add-on features require a license key"). Nothing below depends on them. `TODO(verify)` whether project-level data retention and SSO-only enforcement are licensed features.

## Decision (proposed)

### 1. Content stays off

`LANGFUSE_CAPTURE_CONTENT=false` stays the default in every environment. Prompts and responses contain customer documents and messages (CLAUDE.md rule 10). With capture off, Langfuse receives only metadata, which is enough to see quality, latency and cost per prompt version (BUILD_PROMPT §14):
- model, provider, token usage, cost
- latency, status and error
- `run_id`, prompt id and version

Turning capture on is a per-environment decision for synthetic-data environments (evals, local), never for a production cell, unless a later ADR adds redaction.

### 2. Local: a `langfuse` compose profile

The snippet below would be added to `docker-compose.yml` **once this ADR is approved**. It is not added now. Profiles keep it out of `make up`; it starts with `docker compose --profile langfuse up -d`.

It avoids every port our stack already uses:
- Postgres 55432, Redis 56379, Qdrant 6333/6334, RustFS 9000/9001, API 8000
- the web app's usual 3000

It also avoids Langfuse's own defaults (3000, 5432, 6379, 8123, 9000). Only the Langfuse UI is published on all interfaces. Debug ports are bound to 127.0.0.1, and ClickHouse's native port is not published at all, because it would clash with RustFS on 9000.

Blob storage reuses our RustFS with a separate `langfuse` bucket, created by a one-shot `aws` CLI container. That adds no MinIO, which ADR 0007 already ruled out.

```yaml
# --- add at top level of docker-compose.yml (after approval of ADR 0070) ---
x-langfuse-env: &langfuse-env
  DATABASE_URL: postgresql://langfuse:langfuse@langfuse-postgres:5432/langfuse
  SALT: ${LANGFUSE_SALT:-local-only-salt-change-me}
  ENCRYPTION_KEY: ${LANGFUSE_ENCRYPTION_KEY:-0000000000000000000000000000000000000000000000000000000000000000}
  NEXTAUTH_URL: http://localhost:53000
  TELEMETRY_ENABLED: "false"
  LANGFUSE_ENABLE_EXPERIMENTAL_FEATURES: "false"
  CLICKHOUSE_URL: http://langfuse-clickhouse:8123
  CLICKHOUSE_MIGRATION_URL: clickhouse://langfuse-clickhouse:9000
  CLICKHOUSE_USER: clickhouse
  CLICKHOUSE_PASSWORD: clickhouse
  CLICKHOUSE_CLUSTER_ENABLED: "false"
  REDIS_HOST: langfuse-redis
  REDIS_PORT: "6379"
  REDIS_AUTH: langfuse-local
  LANGFUSE_S3_EVENT_UPLOAD_BUCKET: langfuse
  LANGFUSE_S3_EVENT_UPLOAD_REGION: us-east-1
  LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT: http://rustfs:9000
  LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID: rustfsadmin
  LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY: rustfsadmin
  LANGFUSE_S3_EVENT_UPLOAD_FORCE_PATH_STYLE: "true"
  LANGFUSE_S3_EVENT_UPLOAD_PREFIX: events/
  LANGFUSE_S3_MEDIA_UPLOAD_BUCKET: langfuse
  LANGFUSE_S3_MEDIA_UPLOAD_REGION: us-east-1
  LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT: http://localhost:9000   # browser-facing (RustFS published port)
  LANGFUSE_S3_MEDIA_UPLOAD_ACCESS_KEY_ID: rustfsadmin
  LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY: rustfsadmin
  LANGFUSE_S3_MEDIA_UPLOAD_FORCE_PATH_STYLE: "true"
  LANGFUSE_S3_MEDIA_UPLOAD_PREFIX: media/

# --- add under services: ---
  langfuse-postgres:
    image: postgres:17.12-alpine
    profiles: ["langfuse"]
    environment:
      POSTGRES_USER: langfuse
      POSTGRES_PASSWORD: langfuse
      POSTGRES_DB: langfuse
      TZ: UTC
      PGTZ: UTC
    ports: ["127.0.0.1:55433:5432"]
    volumes:
      - langfuse_pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U langfuse -d langfuse"]
      interval: 3s
      timeout: 3s
      retries: 10

  langfuse-redis:
    image: redis:7.4.12-alpine
    profiles: ["langfuse"]
    command: ["redis-server", "--requirepass", "langfuse-local", "--maxmemory-policy", "noeviction"]
    ports: ["127.0.0.1:56380:6379"]
    volumes:
      - langfuse_redis:/data
    healthcheck:
      test: ["CMD", "redis-cli", "-a", "langfuse-local", "ping"]
      interval: 3s
      timeout: 10s
      retries: 10

  langfuse-clickhouse:
    image: clickhouse/clickhouse-server:26.3.62.3
    profiles: ["langfuse"]
    user: "101:101"
    environment:
      CLICKHOUSE_DB: default
      CLICKHOUSE_USER: clickhouse
      CLICKHOUSE_PASSWORD: clickhouse
    # 9000 (native) is NOT published: it would clash with RustFS. HTTP on 58123 for debugging only.
    ports: ["127.0.0.1:58123:8123"]
    volumes:
      - langfuse_clickhouse_data:/var/lib/clickhouse
      - langfuse_clickhouse_logs:/var/log/clickhouse-server
    healthcheck:
      test: ["CMD-SHELL", "wget --no-verbose --tries=1 --spider http://localhost:8123/ping || exit 1"]
      interval: 5s
      timeout: 5s
      retries: 10
      start_period: 1s

  # One-shot: create the `langfuse` bucket in our RustFS (idempotent).
  langfuse-bucket:
    image: amazon/aws-cli:2.42.2
    profiles: ["langfuse"]
    depends_on: [rustfs]
    environment:
      AWS_ACCESS_KEY_ID: rustfsadmin
      AWS_SECRET_ACCESS_KEY: rustfsadmin
      AWS_DEFAULT_REGION: us-east-1
    entrypoint: ["/bin/sh", "-c"]
    command:
      - >-
        for i in 1 2 3 4 5 6 7 8 9 10; do
        aws --endpoint-url http://rustfs:9000 s3api head-bucket --bucket langfuse 2>/dev/null && exit 0;
        aws --endpoint-url http://rustfs:9000 s3 mb s3://langfuse && exit 0;
        sleep 2; done; exit 1
    restart: "no"

  langfuse-worker:
    image: langfuse/langfuse-worker:4.82.0
    profiles: ["langfuse"]
    depends_on:
      langfuse-postgres: { condition: service_healthy }
      langfuse-redis: { condition: service_healthy }
      langfuse-clickhouse: { condition: service_healthy }
      langfuse-bucket: { condition: service_completed_successfully }
    environment:
      <<: *langfuse-env
    ports: ["127.0.0.1:53030:3030"]

  langfuse-web:
    image: langfuse/langfuse:4.82.0
    profiles: ["langfuse"]
    depends_on:
      langfuse-postgres: { condition: service_healthy }
      langfuse-redis: { condition: service_healthy }
      langfuse-clickhouse: { condition: service_healthy }
      langfuse-bucket: { condition: service_completed_successfully }
    environment:
      <<: *langfuse-env
      NEXTAUTH_SECRET: ${LANGFUSE_NEXTAUTH_SECRET:-local-only-nextauth-secret-change-me}
      LANGFUSE_S3_MEDIA_UPLOAD_INTERNAL_ENDPOINT: http://rustfs:9000
      AUTH_DISABLE_SIGNUP: "true"
      # Headless init: fixed local org/project/keys/user so the app can trace with no clicks.
      LANGFUSE_INIT_ORG_ID: eximflow-local
      LANGFUSE_INIT_ORG_NAME: EximFlow (local)
      LANGFUSE_INIT_PROJECT_ID: eximflow-local
      LANGFUSE_INIT_PROJECT_NAME: eximflow-backend
      LANGFUSE_INIT_PROJECT_PUBLIC_KEY: pk-lf-local-eximflow
      LANGFUSE_INIT_PROJECT_SECRET_KEY: sk-lf-local-eximflow
      LANGFUSE_INIT_USER_EMAIL: dev@eximflow.local
      LANGFUSE_INIT_USER_NAME: Local developer
      LANGFUSE_INIT_USER_PASSWORD: ${LANGFUSE_INIT_USER_PASSWORD:-local-dev-password}
    ports: ["53000:3000"]

# --- add under volumes: ---
  langfuse_pgdata:
  langfuse_redis:
  langfuse_clickhouse_data:
  langfuse_clickhouse_logs:
```

Notes on the snippet:
- The secrets are local-only placeholders, like the rest of `docker-compose.yml`. Never reuse them anywhere shared.
- The compose header comment ("Langfuse v4 … added with the first LLM milestone") is updated when the snippet lands.
- `LANGFUSE_S3_MEDIA_UPLOAD_INTERNAL_ENDPOINT` is in Langfuse's compose. `TODO(verify)` that it is honoured by 4.82.0 and not only by later 4.x releases.
- `TODO(verify)` that `amazon/aws-cli` works against RustFS for `head-bucket` / `mb` (the app's boto3 already does the equivalent through `ensure_bucket()`).

The runbook `docs/runbooks/langfuse-self-host.md` explains how to start it and point the app at it.

### 3. Per cell on ECS

Each cell (ADR 0069) gets its own Langfuse. Trace metadata stays in the tenant's region, and no cross-cell aggregation happens (ADR 0003).

| Component | Proposal | Alternative |
|---|---|---|
| langfuse-web | ECS Fargate service, 2 tasks, behind the cell ALB with a host rule `langfuse.<cell>.eximflow.online`. It is reachable only from staff networks (WAF IP set) or through SSO (`AUTH_CUSTOM_*` OIDC or Google, with `AUTH_DISABLE_SIGNUP=true`). | Internal ALB plus VPN |
| langfuse-worker | ECS Fargate service, 1 to 3 tasks | |
| Postgres | its own database and role on a **separate small RDS** instance (`db.t4g.small`, single-AZ, 7-day PITR). Langfuse load and upgrades never touch the system of record. | A `langfuse` database on the cell RDS (cheaper, shares the blast radius) |
| Redis | its own small ElastiCache node (`noeviction`, TLS, AUTH) | db 2 on the cell Redis: shares memory with the Celery broker, not recommended |
| ClickHouse | **the expensive, new piece.** Self-host on one EC2 instance with gp3 EBS (block storage; the same reasoning as Qdrant in ADR 0069). | ClickHouse Cloud in-region (managed, a new paid sub-processor, `TODO(verify)` regions and price) |
| Blob | an S3 bucket `eximflow-<cell>-langfuse-<account>`: SSE-KMS with the cell CMK, a lifecycle rule expiring `events/` after 30 days (`TODO(verify)` that Langfuse does not need old raw events after ingestion), access only from the Langfuse task role | |
| Secrets | `<cell>/langfuse`: `DATABASE_URL`, `SALT`, `ENCRYPTION_KEY`, `NEXTAUTH_SECRET`, `CLICKHOUSE_PASSWORD`, `REDIS_AUTH`, SSO client secret. The app's `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` go into `<cell>/app-runtime`. | |

- The app sets `LLM_TRACING=langfuse` and `LANGFUSE_BASE_URL=https://langfuse.<cell>.eximflow.online`, or the internal ALB URL.
- Langfuse documents Docker Compose (no HA) and Kubernetes via Helm for production. ECS is not an officially documented target, so our ECS task definitions would follow the env reference above and need their own upgrade testing.
- If the owner prefers the supported path, this is the strongest trigger in ADR 0069 for revisiting EKS: Langfuse and Qdrant both ship Helm charts.
- **Rough cost per cell** (`TODO(verify)` with the AWS Pricing Calculator):
  - Fargate web and worker: about $60–90/month
  - small RDS: about $25–35/month
  - small ElastiCache: about $15–25/month
  - ClickHouse EC2 (for example r7g.large + 100 GB gp3): about $90–110/month
  - S3 and logs: about $5–15/month
  - total: **about $200–275/month per cell**, on top of ADR 0069

### 4. Alternatives considered

- **Langfuse Cloud (hosted).** No infrastructure, but trace metadata leaves the cell's region and Langfuse becomes a sub-processor. It is also paid per usage. Rejected for production by CLAUDE.md ("self-hosted"). It would be acceptable for development with synthetic data only.
- **Traces only in OpenTelemetry (no Langfuse).** Cheaper, but BUILD_PROMPT §14 asks for per-prompt-version quality views linked to outcomes, which Langfuse provides out of the box.
- **Share the app's Postgres and Redis locally.** It would save two containers, but mixes Langfuse migrations into our database and Langfuse's BullMQ into our broker. Separate containers keep `make up` and the app's data untouched.

## Consequences

- Nothing changes until approval. `LLM_TRACING=none` remains the default, and the compose file is untouched.
- After approval:
  1. Add the snippet to `docker-compose.yml`.
  2. Add a `make langfuse` target (`docker compose --profile langfuse up -d`).
  3. Document the local keys in `.env.example` (commented out).
  4. Add the per-cell Terraform (a `langfuse` module reusing `ecs_service`, `database`, `cache` and `storage`).
- Running Langfuse locally adds about 2–3 GB of RAM (ClickHouse is the bulk). It is opt-in through the profile.
- Upgrades follow Langfuse's semver releases. Pin exact tags, read the changelog, and run their migrations by starting the new web and worker images (`TODO(verify)` the documented upgrade procedure for v4 minor releases).

## Open questions for the owner

1. Approve ClickHouse as new infrastructure, self-hosted per cell, or ClickHouse Cloud as a sub-processor?
2. Separate RDS and ElastiCache for Langfuse per cell (recommended), or share the cell's?
3. Who gets access to Langfuse (engineering only?), through which SSO, and for how long are traces retained?
4. Is capturing content ever allowed in a production cell, for example with redaction, or only with synthetic data?
