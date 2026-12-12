#!/usr/bin/env bash
# Deploy one environment on the VPS: pull the GHCR images, migrate, roll the services.
#   ./deploy.sh prod            # IMAGE_TAG from /srv/eximflow/prod/.env (main)
#   ./deploy.sh staging
#   ./deploy.sh prod main-1a2b3c4    # pin (or roll back to) one build
# Runs as the deploy user from /srv/eximflow/kit (this folder, copied without the source).
set -euo pipefail

env="${1:?usage: deploy.sh prod|staging [image-tag]}"
case "$env" in prod|staging) ;; *) echo "unknown environment: $env" >&2; exit 2 ;; esac
dir="/srv/eximflow/$env"
kit="$(cd "$(dirname "$0")" && pwd)"
for f in .env .env.app .env.web; do [ -f "$dir/$f" ] || { echo "missing $dir/$f" >&2; exit 1; }; done

# compose resolves env_file paths relative to the compose file: link this env's files in.
ln -sf "$dir/.env.app" "$kit/.env.app"
ln -sf "$dir/.env.web" "$kit/.env.web"

export COMPOSE_PROJECT_NAME="eximflow-$env"
[ -n "${2:-}" ] && export IMAGE_TAG="$2"
dc() { docker compose --env-file "$dir/.env" -f "$kit/compose.yml" "$@"; }

echo "== pull"
dc --profile migrate pull --quiet
echo "== data services"
dc up -d --wait postgres redis qdrant rustfs
echo "== migrate"
dc --profile migrate run --rm migrate
echo "== app"
dc up -d --remove-orphans api worker worker-ai-heavy beat web
dc up -d --wait --wait-timeout 180 api web
dc ps --format 'table {{.Service}}\t{{.Status}}\t{{.Image}}'
docker image prune -f >/dev/null
echo "== done: $env"
