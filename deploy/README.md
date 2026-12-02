# deploy/

Infrastructure for running EximFlow on AWS as regional **cells** (ADR 0003). The design, the trade-offs and the cost estimate are in **ADR 0069** (`docs/adr/0069-aws-deployment-per-cell.md`).

> **Status: skeleton, not applied.** ADR 0069 is *proposed*. Do not run `terraform apply` until the owner approves it, because it creates paid infrastructure. `terraform validate` has not been run yet: no Terraform binary was available when this was written. Run it first (see "Checks").

```
deploy/terraform/
  modules/
    network/      VPC, public/private subnets over 3 AZs, NAT, S3 gateway + interface endpoints
    secrets/      per-cell KMS CMK (also the KEK for ADR 0067) + Secrets Manager secret shells
    database/     RDS PostgreSQL 16 Multi-AZ, PITR 35 days, parameter group, deletion protection
    cache/        ElastiCache Redis 7, TLS + AUTH, maxmemory-policy noeviction (Celery broker)
    storage/      S3 documents bucket: versioning, SSE-KMS, public access block, lifecycle, TLS-only
    qdrant/       managed (Qdrant Cloud, nothing created) or self_hosted (EC2 + EBS)
    alb/          public ALB, ACM TLS, idle timeout >= 330 s (SSE), optional WAF
    ecs_service/  one process type on Fargate: task def, IAM roles, logs, service, autoscaling
  cells/
    ap-south-1/   cell in-1: wires the modules (api, 3 worker groups, beat, migrate)
```

One root per cell. `eu-central-1` (`eu-1`) and `us-east-1` (`us-1`) will be copies of `ap-south-1` with their own tfvars and backend.

## What runs in a cell

| Service | Image command | Count | Scales on |
|---|---|---|---|
| api | `api` (uvicorn :8000) | 2 to 10 | CPU, ALB requests per target |
| worker-general | `worker`, `CELERY_QUEUES=default,ingest,integrations` | 1 to 6 | `EximFlow/Celery BacklogPerTask` |
| worker-ai-fast | `worker`, `CELERY_QUEUES=ai_fast` | 1 to 8 | same metric, own target |
| worker-ai-heavy | `worker`, `CELERY_QUEUES=ai_heavy` | 0/1 to 4 | same metric, own target |
| beat | `beat` (RedBeat) | exactly 1 | never |
| migrate | `migrate` (alembic upgrade head as `eximflow_owner`) | one-off | n/a |

All of them run the same image, `eximflow-backend:<tag>` (root `Dockerfile`, `docker/entrypoint.sh <role>`, uid 10001).

## Prerequisites (once per account and region)

1. An AWS account for the cell. AWS Organizations with one account per cell is recommended (ADR 0069, open question 1). Use SSO for people and GitHub OIDC for CI. No IAM user keys.
2. **Terraform state:** an S3 bucket `eximflow-tfstate-<account>-<region>` (versioned, SSE-KMS, Block Public Access, access only for the deploy role) and, for Terraform < 1.10, a DynamoDB lock table. The state contains the generated DB and Redis passwords, so treat it as a secret. Copy `cells/ap-south-1/backend.tf.example` to `backend.tf`.
3. An ACM certificate in the cell's region for the API hostname (for example `api.in-1.eximflow.online`).
4. `terraform >= 1.6`. The AWS provider is pinned `~> 5.0`. `TODO(verify)`: v6 is current, so bump and re-validate before the first apply.

## First build of a cell

```bash
cd deploy/terraform/cells/ap-south-1
cp terraform.tfvars.example terraform.tfvars   # git-ignored; fill in certificate, Clerk issuer, Qdrant URL
cp backend.tf.example backend.tf
terraform init
terraform plan -out cell.plan                  # review: no surprises, no public resources besides the ALB
# only after ADR 0069 is approved:
terraform apply cell.plan
```

The first apply creates the ECR repository too. The services cannot start until an image with `image_tag` exists in it: push one with the release workflow (below) first, or apply in two steps (network, secrets and ECR, then everything).

### Bootstrap the database roles (once per cell)

RDS creates only the master user (its password is managed by RDS in Secrets Manager). Create the ADR 0006 roles once, as the master user, with the passwords Terraform generated into `<cell>/db-owner` and `<cell>/db-app`. Run it from a one-off task or an SSM session inside the VPC. `TODO`: add a `bootstrap-roles` one-off task definition built on a pinned `postgres:16` client image.

```sql
-- psql "host=<rds address> dbname=eximflow user=eximflow_master sslmode=require" \
--      -v owner_pw=... -v app_pw=...
CREATE ROLE eximflow_owner LOGIN PASSWORD :'owner_pw' NOSUPERUSER NOCREATEROLE NOBYPASSRLS;
CREATE ROLE eximflow_app   LOGIN PASSWORD :'app_pw'   NOSUPERUSER NOCREATEROLE NOBYPASSRLS;
-- TODO(verify): rds_superuser may create a BYPASSRLS role on RDS PostgreSQL 16.
CREATE ROLE eximflow_scheduler NOLOGIN BYPASSRLS;
GRANT eximflow_scheduler TO eximflow_owner;
-- Writes only the global sanctions-list tables (ADR 0234); the app role must SET ROLE to use it.
CREATE ROLE eximflow_screening_lists NOLOGIN NOBYPASSRLS;
GRANT eximflow_screening_lists TO eximflow_app WITH INHERIT FALSE, SET TRUE;
-- PostgreSQL 16: the master must be able to SET ROLE to the new owner to hand over the database.
GRANT eximflow_owner TO eximflow_master;
ALTER DATABASE eximflow OWNER TO eximflow_owner;
\connect eximflow
ALTER SCHEMA public OWNER TO eximflow_owner;
GRANT USAGE ON SCHEMA public TO eximflow_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
```

This mirrors `infra/postgres/init.sql`. Everything else (tables, RLS policies, grants to `eximflow_app`) comes from Alembic.

### Fill in the vendor secrets

`<cell>/app-runtime` is created empty. Put a JSON object in it whose keys are exactly `vendor_secret_keys` (env var names: `ANTHROPIC_API_KEY`, `COMPOSIO_API_KEY`, …). Do this in the console or with `aws secretsmanager put-secret-value --secret-id eximflow-in-1/app-runtime --secret-string file://...` from a secure machine, and delete the file afterwards. ECS will not start a task if a referenced key is missing. Remove a key from `vendor_secret_keys` rather than storing an empty value.

## Release and deploy

1. **Release image:** push a tag `vX.Y.Z`. `.github/workflows/release.yml` builds the image once, runs a Trivy scan (it fails on CRITICAL), and pushes `eximflow-backend:vX.Y.Z` and `:<sha>` to ECR. The workflow is **off** until the repository variable `RELEASE_ENABLED=true` and the secret `AWS_RELEASE_ROLE_ARN` (an OIDC-trusted role that may push to this ECR repository only) exist.
2. **Migrate first.** Register the new migrate revision and run it once. Migrations must be backward-compatible with the release still running (expand, then contract):

   ```bash
   terraform apply -var image_tag=vX.Y.Z -target=module.migrate
   aws ecs run-task --cluster eximflow-in-1 --launch-type FARGATE \
     --task-definition eximflow-in-1-migrate \
     --network-configuration "awsvpcConfiguration={subnets=[<private subnet ids>],securityGroups=[<app sg id>],assignPublicIp=DISABLED}"
   aws ecs wait tasks-stopped --cluster eximflow-in-1 --tasks <task arn>
   aws ecs describe-tasks --cluster eximflow-in-1 --tasks <task arn> \
     --query 'tasks[0].containers[0].exitCode'          # must be 0
   ```

   (`terraform output` prints the subnet ids, the security group and the cluster name.)
3. **Roll the services:** `terraform apply -var image_tag=vX.Y.Z`. This registers new revisions for api, the workers and beat. ECS rolls api and workers with no capacity dip, and replaces beat stop-first. The deployment circuit breaker rolls back on failed health checks.
4. **Verify:** `curl -fsS https://api.in-1.eximflow.online/api/v1/readyz`, check the dashboards, and watch the queue depth settle.

`TODO`: move steps 2 to 4 into an approval-gated GitHub environment job, and stop using `-target` once a deploy script registers task-definition revisions directly.

## Checks

Run these before any review of Terraform changes (and in CI once Terraform runs there):

```bash
terraform fmt -recursive -check deploy/terraform
for m in deploy/terraform/modules/* deploy/terraform/cells/*; do
  terraform -chdir="$m" init -backend=false -input=false && terraform -chdir="$m" validate
done
```

## Rules

- No credentials, account secrets or real tfvars in Git (`*.tfvars`, `backend.tf` and `.terraform/` stay local). Example files only.
- Every resource is encrypted with the cell's CMK. Nothing in a private subnet gets a public IP.
- `beat` never runs more than one task. `migrate` never runs as a service.
- API and workers never receive `POSTGRES_MIGRATE_DSN`. `LANGFUSE_CAPTURE_CONTENT` stays `false` in cells.
- A new paid service or infrastructure component needs an ADR and the owner's approval first (CLAUDE.md).
