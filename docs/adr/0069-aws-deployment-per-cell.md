# 0069 · AWS deployment: one cell per region on ECS Fargate

- Status: proposed (the owner must approve; this adds paid AWS infrastructure)
- Date: 2026-12-01
- Implements: BUILD_PROMPT §16 M12 (deployment), §12 (security), §14 (observability and operations)
- Builds on: ADR 0003 (regional cells), 0005 (Qdrant), 0006 (database roles), 0007 (S3 API locally), 0028 (SSE), 0067 (field-level encryption of bank details)

## Context

M12 asks for a production deployment on AWS: ECS Fargate or EKS (decided here), RDS Postgres, ElastiCache, Qdrant managed or self-hosted, S3, an ALB, and workers that autoscale on queue depth. ADR 0003 already fixes the shape: production is a set of **regional cells**, each a full stack, plus a thin global control plane that holds no business data.

The codebase is one image with four process roles (`docker/entrypoint.sh api|worker|beat|migrate`, non-root uid 10001). Celery has five queues (`default`, `ingest`, `ai_fast`, `ai_heavy`, `integrations`) and exactly one RedBeat scheduler. All configuration comes from environment variables (`app/core/config.py`).

Nothing in this ADR has been applied to an AWS account. Items not checked against current AWS documentation or pricing are marked `TODO(verify)`. The Terraform in `deploy/terraform/` is a skeleton of this design. `terraform validate` has not been run on it yet, because no Terraform binary was available when it was written.

## Decision

### 1. Cells and the control plane

| Cell | Region | When | Who lives there |
|---|---|---|---|
| `in-1` | ap-south-1 (Mumbai) | first | India-pack tenants and the default for South Asia (BUILD_PROMPT §12: India region by default) |
| `eu-1` | eu-central-1 (Frankfurt) | second | EU/UK tenants (GDPR residency) |
| `us-1` | us-east-1 (N. Virginia) | third | Americas |

- Each cell is a separate Terraform root (`deploy/terraform/cells/<region>/`) built from the same modules. It has its own VPC, KMS key, RDS, ElastiCache, Qdrant, S3 bucket, ALB, ECS cluster and log groups. Cells share nothing at runtime. A cell outage affects only its own tenants.
- `CELL_ID` and `REGION` are set on every task. They appear on every log line, trace and metric (ADR 0003).
- **Global control plane** (later, separate ADR and Terraform root): the tenant directory (tenant to home cell), auth configuration (Clerk), billing, and DNS routing (`api.<cell>.eximflow.online`, with the web app resolving the tenant's cell at sign-in). It holds no business data. Until a second cell exists, the "directory" is the fact that there is one cell.
- One AWS account per cell, under AWS Organizations, is recommended so that IAM blast radius and billing are per cell. `TODO(verify)` with the owner (open question 1).

### 2. Compute: ECS Fargate now, revisit EKS later

| | ECS on Fargate | EKS (managed node groups or Karpenter) |
|---|---|---|
| Control-plane cost | none | about $73/month per cluster, so per cell (`TODO(verify)`) |
| Ops surface | task definitions and services; AWS patches the hosts | Kubernetes version upgrades (roughly every 14 months to stay in standard support), add-ons (CNI, CoreDNS, kube-proxy), ingress controller, autoscaler, node AMIs |
| Fit for our processes | api, 3 worker groups, beat and migrate map directly onto services and one-off tasks | same, as Deployments and Jobs |
| Queue-depth autoscaling | custom CloudWatch metric plus target tracking (section 8) | KEDA's Redis-list scaler does it natively |
| GPUs, OCR sidecars, large local disks | no GPUs on Fargate; ephemeral disk up to 200 GiB | any instance type, GPUs, DaemonSets |
| Stateful OSS (Qdrant, Langfuse's ClickHouse) | awkward: no persistent block volume on Fargate (section 5) | Helm charts exist for both; StatefulSets with EBS |
| Team skill needed | low | Kubernetes operations |
| Portability to other clouds | low | high |

**Recommendation:** use **ECS on Fargate** for the first cells. We run fewer than ten services per cell, none needs a GPU, and the smallest ops surface matters more than portability right now.

**Revisit EKS** when any of these becomes true:
- more than about 15 services per cell
- GPU or heavy OCR/vision sidecars are needed (for example, self-hosted OCR or embedding models)
- we self-host several stateful OSS systems that ship Helm charts (Qdrant, Langfuse with ClickHouse, ADR 0070)
- a customer needs on-premises or another cloud

The process shape (one image, role argument, env config) works on both, so moving later costs Terraform, not code.

### 3. Services per cell

| ECS service | Command | Queues (`CELERY_QUEUES`) | Size (start) | Count | Scaling |
|---|---|---|---|---|---|
| `api` | `api` | n/a | 1 vCPU / 2 GB | 2 (one per AZ) | 2 to 10 on CPU 60 % and ALB requests per target |
| `worker-general` | `worker` | `default,ingest,integrations` | 1 vCPU / 2 GB, 40 GiB scratch | 1 | 1 to 6 on queue backlog per task |
| `worker-ai-fast` | `worker` | `ai_fast` | 1 vCPU / 2 GB | 1 | 1 to 8 on queue backlog per task |
| `worker-ai-heavy` | `worker` | `ai_heavy` | 2 vCPU / 4 GB | 1 (0 allowed) | 0/1 to 4 on its own backlog, separate target (BUILD_PROMPT §3.1) |
| `beat` | `beat` | n/a | 0.25 vCPU / 0.5 GB | **exactly 1** | none. Deploys use min 0 % / max 100 %, so the old task stops before the new one starts. The RedBeat Redis lock is the second guard. |
| `migrate` | `migrate` | n/a | 0.5 vCPU / 1 GB | one-off task | none. Task definition only. |

The api and worker services get `POSTGRES_DSN` (`eximflow_app`). Only the migrate task gets `POSTGRES_MIGRATE_DSN` (`eximflow_owner`).

Workers and graceful stop: Celery runs `task_acks_late=True` with `visibility_timeout=3600` (`app/workers/celery_app.py`). On scale-in or deploy, ECS sends SIGTERM and Celery stops taking new tasks and finishes its current one. Fargate kills the task after `stopTimeout`, which is at most 120 s. A task still running at that point is redelivered once its visibility timeout expires, so every task must be idempotent (already a rule: the outbox). For `ai_heavy` runs longer than 2 minutes, use ECS task scale-in protection while a task is executing (`TODO(verify)` the agent endpoint), or lower the visibility timeout for that queue.

### 4. Postgres: RDS for PostgreSQL 16

- **Multi-AZ** instance (one standby; Multi-AZ DB *cluster* with readable standbys is a later option). Start on `db.t4g.medium`, then move to `m7g`/`r7g` after the M12 load test.
- **Backups:** automated backups with **PITR, 35-day retention** (the RDS maximum), daily automated snapshots in the backup window, `copy_tags_to_snapshot`, a final snapshot on delete, and `deletion_protection = true`. Monthly manual snapshots are copied to a second region for disaster recovery (`TODO(verify)` the residency implications for the India cell; open question 4). The restore drill (M12 acceptance) restores PITR to a new instance and runs the app's readiness check against it.
- **Encryption:** storage, Performance Insights and the master secret use the cell CMK. TLS is enforced with the parameter `rds.force_ssl = 1`. The app DSN uses `?ssl=require`, and `verify-full` with the RDS CA bundle baked into the image is the target (`TODO(verify)` asyncpg's URL parameters).
- **Parameter group** (`postgres16`): `rds.force_ssl=1`; `log_min_duration_statement=500` (ms, statement text only, no bind values); `log_lock_waits=1`; `idle_in_transaction_session_timeout=60000` (a crashed worker must not hold `ShipmentCoordinator` row locks); `track_io_timing=1`; `shared_preload_libraries=pg_stat_statements`. Never `log_statement=all|mod`, because statements carry customer data.
- **Roles (ADR 0006):** RDS creates a master user whose password RDS generates and rotates in Secrets Manager. A one-time **bootstrap** runs a cell version of `infra/postgres/init.sql` as the master user. It creates `eximflow_owner` (LOGIN, owns the schema, runs migrations), `eximflow_app` (LOGIN, NOBYPASSRLS, owns nothing) and `eximflow_scheduler` (NOLOGIN, BYPASSRLS, owns only the due-work SECURITY DEFINER functions). The owner and app passwords are generated by Terraform and stored in Secrets Manager (`<cell>/db-owner`, `<cell>/db-app`) as both fields and ready-made DSNs. The scheduler role has no password because it cannot log in. `TODO(verify)`: whether the RDS master user (`rds_superuser`, not a true superuser) may create a `BYPASSRLS` role on RDS PostgreSQL 16. If it may not, the due-work functions need another design before the first cell.
- **Connection pooling:** start without a pooler. Size the pools as `DB_POOL_SIZE + DB_MAX_OVERFLOW` (20) × tasks, and keep the total below `max_connections` with headroom. Add a pooler when the task count makes that tight:
  - **RDS Proxy** is managed and IAM-integrated, and is billed per vCPU of the database. It pins a session when it sees `SET` outside a transaction, but our `SET LOCAL` / `set_config(..., true)` inside a transaction is fine (`TODO(verify)` pinning behaviour with asyncpg's prepared statements).
  - **PgBouncer** in transaction mode, run as an ECS service, is cheaper but has to be operated.
  - With either, set `DB_TRANSACTION_POOLER=true`, which turns off asyncpg's prepared-statement cache (already supported in config). ADR 0006's `SET LOCAL` per transaction is pooler-safe by design.

### 5. Redis: ElastiCache for Redis 7

- One replication group per cell with cluster mode disabled, a primary and one replica in another AZ, automatic failover, encryption at rest (CMK) and in transit (TLS, `rediss://`), and an AUTH token generated by Terraform and stored in `<cell>/redis`.
- Logical databases, as locally: **db 0** (`REDIS_URL`) holds the cache, locks, rate limits, AI budgets, SSE fan-out (ADR 0028) and the RedBeat lock. **db 1** (`CELERY_BROKER_URL`) is the Celery broker.
- **`maxmemory-policy noeviction`** for the whole node. A broker on Redis must never have queued messages evicted, and RedBeat's lock must not vanish. Consequences:
  - every key the app writes to db 0 must carry a TTL
  - alarms on `DatabaseMemoryUsagePercentage` > 70 % and on `Evictions` > 0 (which should be impossible)
  - if the cache ever wants LRU eviction, it moves to its own replication group with `allkeys-lru`, and the broker keeps `noeviction`
- ElastiCache now also offers Valkey at a lower price. Switching engines is a stack change (CLAUDE.md "do not swap without an ADR"), so it is listed as open question 6 rather than decided here.
- `TODO(verify)` that the `ssl_cert_reqs=required` URL parameter is accepted by both redis-py and Celery's Redis transport.

### 6. Qdrant

Qdrant is never the source of truth (ADR 0005). Every vector can be rebuilt from Postgres by re-embedding, so a lost Qdrant costs time and embedding spend, not data. BUILD_PROMPT §14: "Qdrant snapshots (rebuildable from Postgres)".

- **Recommended: Qdrant Cloud, managed, in the cell's AWS region.** Qdrant runs the HA, upgrades and snapshots. The API key goes in the `app-runtime` secret as `QDRANT_API_KEY`, and the cluster's allowlist holds the cell's NAT IPs. `TODO(verify)`: that ap-south-1, eu-central-1 and us-east-1 are offered, and whether private connectivity (PrivateLink or Hybrid Cloud) is available, so vector traffic does not cross the internet. Vectors carry `tenant_id` and derived embeddings, not raw documents, but they are still customer-derived data. Qdrant Cloud is a sub-processor (BUILD_PROMPT §12).
- **Fallback: self-hosted** in the cell VPC. Qdrant requires block storage and lists NFS as unsupported, so **EFS is out**. Fargate's attachable EBS volumes live and die with one task, so a replaced task would start empty. The smallest correct shape is one EC2 instance (Graviton, memory-optimised) with a gp3 EBS volume encrypted with the CMK, reached over SSM rather than SSH, and Qdrant snapshots shipped to S3. An ECS service on an EC2 capacity provider is equivalent. Moving to EKS (section 2) would make a 3-node StatefulSet the natural choice.
- Either way, the runbook includes "rebuild a collection from Postgres" and the restore drill exercises it once.

### 7. Object storage: S3

One bucket per cell: `eximflow-<cell>-documents-<account id>`.
- Versioning is on, and noncurrent versions expire after 90 days.
- Default encryption is SSE-KMS with the cell CMK, plus an S3 Bucket Key to cut KMS requests.
- Block Public Access is fully on, ACLs are off (`BucketOwnerEnforced`), and the bucket policy denies non-TLS requests.
- Lifecycle: abort incomplete multipart uploads after 7 days, and move current objects to Standard-IA after 90 days.
- CORS is limited to the web app origin for signed URLs.
- Object keys start with `tenant_id` (ADR 0003), so per-tenant export and delete are prefix operations. Statutory retention for some documents (BUILD_PROMPT §12) may later need S3 Object Lock on a separate bucket (open question 5).
- **Required app change:** `app/clients/storage/s3.py` always passes `S3_ACCESS_KEY` / `S3_SECRET_KEY` (defaults `rustfsadmin`). In a cell, the S3 client must use the ECS task role through boto3's default credential chain. Make the keys optional (`None` means the default chain) before the first deploy. `S3_ENDPOINT_URL` is set to the regional endpoint so the local default (`http://localhost:9000`) never leaks into a cell.

### 8. Load balancer, TLS, autoscaling

**ALB**
- The ALB is public, in the public subnets. TLS terminates on it with an ACM certificate and policy `ELBSecurityPolicy-TLS13-1-2-2021-06` (`TODO(verify)` that this is still the newest recommended policy). Port 80 only redirects. `drop_invalid_header_fields` is on, and so is deletion protection.
- **Idle timeout is 330 s, at least**: SSE connections last up to `SSE_MAX_CONNECTION_S = 300` with a heartbeat every 15 s, and the ALB must never be the one that closes them. The Terraform variable rejects values below 330.
- The target-group health check is `/api/v1/healthz` (liveness). The deploy pipeline checks `/api/v1/readyz` (dependencies) after a rollout. If an ALB check used readiness, one dependency blip would mark every task unhealthy and ECS would replace them all at once.
- Deregistration delay is 60 s. SSE clients reconnect with `Last-Event-ID`.
- **WAF:** optional and off by default. When enabled, use the AWS managed rule groups (common, known bad inputs, IP reputation) plus a rate rule on `/api/v1/webhooks/*`.

**Autoscaling**
- **api:** target tracking on `ECSServiceAverageCPUUtilization` at 60 % and on `ALBRequestCountPerTarget` (start at 300, `TODO(verify)` after the M12 load test). Minimum 2 tasks.
- **workers, per queue group:** target tracking on a custom metric `EximFlow/Celery BacklogPerTask` with dimensions `Cell` and `QueueGroup`. Its value is (sum of `LLEN` over the group's queues) ÷ max(running tasks, 1). Targets: general 20, ai-fast 10, ai-heavy 2. Scale-out cooldown is 60 s and scale-in cooldown is 600 s.
  - Publisher, recommended: a small scheduled Lambda (every minute) in the cell VPC. It reads `LLEN` from Redis db 1 and `runningCount` from ECS `DescribeServices`, and writes the metric. It keeps working when the workers themselves are down.
  - Alternative: export the OTel gauge `eximflow.celery.queue_depth` (per queue) through the ADOT sidecar as CloudWatch EMF, and compute backlog per task with metric math. `TODO(verify)`: the gauge does not exist in the app yet, and target tracking on metric math needs checking in the Terraform provider version we pin.
  - `TODO(verify)`: Celery's Redis transport splits a queue into priority sub-lists (`<queue>`, `<queue>\x06\x163`, …), so the publisher must sum all of them.
- **ai_heavy** is a separate service with its own size and target, so a burst of document analysis never starves `ai_fast` (BUILD_PROMPT §3.1). It may scale to zero (`ai_heavy_min_tasks = 0`) if the owner accepts a cold start of 1 to 2 minutes on the first job.
- **beat:** fixed at exactly 1 task, never autoscaled.

### 9. Secrets and keys

- **One customer-managed KMS key per cell** with yearly automatic rotation. It encrypts RDS, ElastiCache, S3, Secrets Manager, CloudWatch Logs and ECR. It is also the **KEK for field-level envelope encryption of bank details (ADR 0067)**: the app calls `GenerateDataKey` / `Decrypt`, and the CMK never leaves KMS. The task role may use only this key. Keeping a second, separate CMK just for the KEK (smaller blast radius, separate key policy and audit) is open question 2.
- **Secrets Manager**, one secret per trust boundary:
  - `<cell>/db-app`: `POSTGRES_DSN` and credentials, written by Terraform
  - `<cell>/db-owner`: `POSTGRES_MIGRATE_DSN` and credentials, written by Terraform, injected into the migrate task only
  - `<cell>/redis`: AUTH token, `REDIS_URL` and `CELERY_BROKER_URL`, written by Terraform
  - `<cell>/app-runtime`: vendor keys and webhook secrets (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_API_KEY`, `JEV_API_KEY`, `COMPOSIO_API_KEY`, `COMPOSIO_WEBHOOK_SECRET`, `AUTH_WEBHOOK_SECRET`, `TERMINAL49_*`, `QDRANT_API_KEY`, `LANGFUSE_*`), entered by a person and never in Git or tfvars
  - the RDS master secret, managed by RDS
- ECS injects secrets as environment variables at task start, using the execution role with `GetSecretValue` on exactly those ARNs. They never appear in clear text in a task definition.
- Terraform-generated passwords are also in the Terraform state. The state bucket is private, versioned, KMS-encrypted and readable only by the deploy role. Moving to ephemeral values or write-only attributes (newer Terraform and provider) is `TODO(verify)`.

### 10. Networking

- A VPC per cell (/16) across three AZs, with /24 public subnets (ALB, NAT) and /20 private subnets (tasks, RDS, ElastiCache, Qdrant). Nothing private has a public IP.
- **NAT gateway** for outbound calls to LLM providers, Composio, Clerk and carriers. A single NAT in the first cell saves money; one per AZ comes once revenue justifies it. The NAT EIPs are the cell's stable egress IPs for vendor allowlists.
- **VPC endpoints:** an S3 gateway endpoint (free), and interface endpoints for Secrets Manager, ECR (api, dkr), CloudWatch Logs, KMS and STS. Tasks start and run without the NAT for AWS APIs. Interface endpoints are billed per AZ-hour (see the cost table), so trim to two AZs or drop KMS/STS if cost matters more.
- Security groups: the ALB reaches app tasks on 8000 only. Only the app security group may reach RDS (5432), Redis (6379) and self-hosted Qdrant (6333-6334).
- VPC Flow Logs go to CloudWatch with short retention (`TODO`, not in the skeleton).

### 11. CI/CD

1. A tag `vX.Y.Z` triggers `.github/workflows/release.yml`. It **builds the image once**, scans it with Trivy (failing on CRITICAL), and pushes `eximflow-backend:vX.Y.Z` and `:<git sha>` to ECR. It authenticates through GitHub OIDC (`AWS_RELEASE_ROLE_ARN`), so no stored AWS keys. It stays disabled until `vars.RELEASE_ENABLED == 'true'`.
2. Tags are immutable in ECR, and ECR scan-on-push runs as a second opinion. When a second cell exists, ECR cross-region replication copies the image so each cell pulls in-region.
3. **Deploy** (manual at first, an approval-gated GitHub environment later):
   - Register new task-definition revisions with the new tag.
   - **Run the `migrate` task once** (`aws ecs run-task`, wait, check the exit code 0). Migrations must be backward-compatible with the previous release (expand, then contract), because old tasks keep serving while the new ones roll.
   - Update `api`, then the worker services, then `beat`.
   - The ECS deployment circuit breaker rolls back automatically on failed health checks.
   - Check `/api/v1/readyz` through the ALB.
4. Terraform runs from CI with a plan-only role on PRs (`terraform plan`, posted for review). `apply` uses a separate, manually approved role. Nobody applies from a laptop except for break-glass.

### 12. Observability

- Each app task may run an **ADOT collector sidecar** (`aws-otel-collector`, `TODO(verify)` the image tag). The app exports OTLP/HTTP to `http://127.0.0.1:4318` (`OTEL_EXPORTER_OTLP_ENDPOINT`). The collector sends traces to X-Ray or CloudWatch Application Signals and metrics to CloudWatch (EMF) or Amazon Managed Prometheus. The OTLP endpoint is the only coupling, so a vendor (Grafana Cloud, Honeycomb, Datadog) can replace this later.
- Logs are structured JSON to stdout and go to CloudWatch Logs (`/eximflow/<cell>-<service>`, KMS-encrypted, 30-day retention, longer in S3 if needed). Log lines carry tenant and request ids and no PII bodies (BUILD_PROMPT §14).
- LLM traces go to a self-hosted Langfuse per cell (ADR 0070, proposed). `LLM_TRACING=none` until it exists.
- Dashboards and alarms (BUILD_PROMPT §14):
  - queue depth per queue, timer lag > 2 min, outbox stuck items, provider error rates, cost per tenant per day
  - RDS CPU, connections, free storage and replica lag
  - Redis memory and evictions
  - ALB 5xx and target response time
  - Alarms go to SNS, then email or chat. On-call tooling is open question 7.

### 13. Cost estimate (rough order of magnitude, first small cell)

**This is an estimate, not a quote.** Figures are approximate on-demand USD/month for ap-south-1, assuming 730 h, low traffic and no reservations. **Every line must be checked with the AWS Pricing Calculator before approval (`TODO(verify)`).** The table excludes LLM provider spend, Composio, Clerk, Terminal49, data transfer out, support plans and taxes.

| Item | Assumption | ~USD / month |
|---|---|---|
| ECS Fargate | api 2 × (1 vCPU, 2 GB); workers 2 × (1, 2) + 1 × (2, 4); beat (0.25, 0.5) | 220 – 260 |
| RDS PostgreSQL | db.t4g.medium Multi-AZ, 50 GB gp3, backups for 35 days | 110 – 150 |
| ElastiCache | 2 × cache.t4g.small | 45 – 60 |
| NAT gateway | 1 NAT + ~50 GB processed | 40 – 60 |
| VPC interface endpoints | 6 endpoints × 3 AZs | 120 – 140 (about 80 – 95 with 2 AZs) |
| ALB | 1 ALB + low LCU | 20 – 35 |
| Qdrant | Qdrant Cloud small HA cluster (`TODO(verify)` pricing), or self-hosted r7g.large + 100 GB | 60 – 150 |
| S3 + KMS + Secrets Manager + ECR | 100 GB documents, 1 CMK, 5 secrets | 10 – 25 |
| CloudWatch | ~30 GB logs, Container Insights, custom metrics, alarms | 40 – 80 |
| WAF (optional) | 1 web ACL, managed rules | 0 – 25 |
| **Total** | | **≈ 650 – 1,000** |

Levers:
- Graviton (ARM64) Fargate, about 20 % cheaper, needs an arm64 image build
- Compute Savings Plans or RDS reserved instances after 2 to 3 stable months
- Fargate Spot for `worker-general` (tasks are idempotent and redelivered)
- fewer interface endpoints
- `ai_heavy` scaling to zero

A staging cell at about half size costs roughly 40 % of this.

## Consequences

- Infrastructure is code in `deploy/terraform/` (modules plus one root per cell). The ap-south-1 root is a skeleton until the owner approves this ADR and an account exists. The current Terraform AWS provider major is v6, and the skeleton pins `~> 5.0`: `TODO(verify)` and bump before first apply.
- Required app changes before the first deploy:
  - S3 client uses the default credential chain when no static keys are set (section 7)
  - the queue-depth publisher (section 8)
  - an Alembic-safe "expand/contract" migration discipline
  - a `bootstrap-roles` runbook/script for RDS (section 4)
  - the KEK setting for ADR 0067
- Data residency is per cell by construction. Sub-processors (LLM providers, Composio, Clerk, Qdrant Cloud, Terminal49) still receive data from each cell and must be documented per region (BUILD_PROMPT §12).
- ECS Fargate limits are accepted for now: 120 s stop timeout, no GPUs, no persistent volumes.

## Open questions for the owner

1. **Accounts:** one AWS account per cell under AWS Organizations (recommended), or one account with one VPC per cell?
2. **Keys:** one CMK per cell for everything (as proposed), or a separate CMK for the bank-details KEK (ADR 0067)?
3. **Qdrant:** approve Qdrant Cloud as a sub-processor in each region, or self-host from the start?
4. **Disaster recovery:** may India-cell snapshots be copied to another region (for example ap-south-2 Hyderabad, which stays in India)? What RPO/RTO do we promise?
5. **Retention:** which statutory document retention periods apply per country pack, and do they need S3 Object Lock?
6. **Valkey vs Redis** on ElastiCache: switch engines for cost (needs its own ADR), or stay on Redis 7?
7. **Budget and alerts:** monthly budget per cell (AWS Budgets alarm), and where alerts go (email, Slack, PagerDuty)?
8. **Domain layout:** `api.<cell>.eximflow.online` per cell plus a global `api.eximflow.online` that redirects by tenant, or cell-specific URLs embedded in the web app after sign-in?
9. **Staging:** a full staging cell in ap-south-1 (about 40 % of the cost), or staging on a smaller footprint?
