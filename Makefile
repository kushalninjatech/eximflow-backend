# WeasyPrint loads Pango at runtime. macOS strips DYLD_* from system binaries (make, sh), so an
# exported variable never reaches Python; recipes that may render PDFs set it themselves.
ifeq ($(shell uname -s),Darwin)
PANGO := DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib:/usr/local/lib
endif

up:  ## local stack: postgres, redis, qdrant, rustfs (S3)
	docker compose up -d

migrate:
	uv run alembic upgrade head

run:
	$(PANGO) uv run uvicorn app.main:app --reload

worker:
	$(PANGO) uv run celery -A app.workers.celery_app worker -Q default,ingest,ai_fast,ai_heavy,integrations -l info

beat:
	uv run celery -A app.workers.celery_app beat -S redbeat.RedBeatScheduler

lint:
	uv run ruff check app tests scripts alembic evals loadtests
	uv run ruff format --check app tests scripts alembic evals loadtests

fmt:
	uv run ruff format app tests scripts alembic evals loadtests
	uv run ruff check --fix app tests scripts alembic evals loadtests

typecheck:  ## strict, part of the gate
	uv run mypy

boundaries:  ## api -> services -> repositories -> models; no vendor SDKs outside app/clients
	uv run lint-imports

test:  ## integration tests (tests/integration) skip without Docker; CI requires it
	$(PANGO) uv run pytest -q

evals-nightly:  ## eval suites -> evals/results/latest.json; real-model ones only with keys for 2 model families (costs money), else "not run"
	$(PANGO) uv run python -m evals.nightly $(ARGS)

openapi:  ## the contract the frontend and app repos generate types from (ADR 0001)
	uv run python scripts/export_openapi.py openapi.json

openapi-public:  ## the public API subset (x-public) customers' integrations use (ADR 0146)
	uv run python scripts/export_public_openapi.py openapi.public.json

api-coverage:  ## refresh docs/product/API_PLAN.md row statuses from the live OpenAPI (ADR 0081); totals: scripts/api_coverage.py --totals
	uv run python scripts/api_coverage.py

api-coverage-check:  ## fail if the API plan says `main`/`change` for a route that doesn't exist (CI)
	uv run python scripts/api_coverage.py --check

verify-report:  ## write docs/reference/VERIFY.md, git-ignored (CI artifact `verify-report` on dev): every note and pack datum still to verify (ADR 0127)
	uv run python scripts/verify_report.py

verify-report-check:  ## fail if a note or datum to verify has no register entry, or an entry or anchor is stale
	uv run python scripts/verify_report.py --check

heads-check:  ## exit 1 unless alembic/versions has exactly one head (#797)
	uv run python scripts/ci/alembic_heads.py --check

heads-fix:  ## re-chain this branch's new migration onto BASE's head (default origin/dev)
	uv run python scripts/ci/alembic_heads.py --fix --base $${BASE:-origin/dev}

migrate-check:  ## upgrade 0001->head->base->head on an empty DB + `alembic check` (testcontainers)
	EXIMFLOW_REQUIRE_DOCKER=1 uv run pytest -q tests/integration/test_migrations.py

restore-drill:  ## PITR backup/restore drill in throwaway Postgres containers (docs/runbooks)
	scripts/restore_drill.sh

loadtest:  ## scaled-down load test against a running API (API_URL, default the compose `app` profile)
	uv run python -m loadtests.generate --scale $${SCALE:-0.02}
	uv run locust -f loadtests/locustfile.py --host $${API_URL:-http://localhost:8000} --headless -u 40 -r 10 -t 3m --csv loadtests/results/run --only-summary

audit:  ## known vulnerabilities in the locked dependencies (pip-audit), part of CI
	@tmp=$$(mktemp) && uv export --frozen --no-emit-project --format requirements-txt -o $$tmp >/dev/null && \
	  uv run pip-audit -r $$tmp --disable-pip --progress-spinner off; status=$$?; rm -f $$tmp; exit $$status

secrets:  ## secret scan of the working tree (gitleaks in Docker; CI scans the history)
	docker run --rm -v "$$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:v8.30.0 dir /repo --no-banner --redact --config /repo/.gitleaks.toml

image:  ## build the production image (docker/entrypoint.sh api|worker|beat|migrate)
	docker build -t eximflow-backend:local .

up-app:  ## local stack + migrate + api/worker/beat from the image (compose profile `app`)
	docker compose --profile app up -d --build

# The Windows Tally bridge (connectors/tally-bridge, its own package; ADR 0118): lint, strict types
# and its hermetic tests, run with this repository's environment.
BRIDGE := cd connectors/tally-bridge && PYTHONPATH=src uv run --project ../.. --no-sync

bridge-test:  ## the Tally bridge package: ruff + mypy --strict + pytest (fast, hermetic)
	$(BRIDGE) ruff check src tests
	$(BRIDGE) ruff format --check src tests
	$(BRIDGE) mypy
	$(BRIDGE) python -m pytest -q

check: lint typecheck boundaries test bridge-test  ## the gate: run before every commit

.PHONY: up migrate run worker beat lint fmt typecheck boundaries test bridge-test evals-nightly openapi openapi-public api-coverage api-coverage-check verify-report verify-report-check heads-check heads-fix check image up-app audit secrets migrate-check restore-drill loadtest
