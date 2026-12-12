# syntax=docker/dockerfile:1.7
# EximFlow backend image: one image, four roles (docker/entrypoint.sh api|worker|beat|migrate).
#
#   docker build -t eximflow-backend .                          # without OCR
#   docker build --build-arg WITH_TESSERACT=1 -t eximflow-backend .   # with Tesseract OCR
#
# Stage 1 resolves dependencies from uv.lock into /app/.venv (no dev group). Stage 2 is a slim
# runtime with the shared libraries WeasyPrint needs (Pango, HarfBuzz) and, optionally,
# Tesseract; it runs as an unprivileged user and holds no build tools, no uv and no secrets.

ARG PYTHON_IMAGE=python:3.12.12-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.5.30

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------- build
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first (cached until uv.lock changes), then the project itself.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project
COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY app ./app
COPY alembic ./alembic
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
ARG WITH_TESSERACT=0
ARG APP_VERSION=0.1.0
# WeasyPrint (ADR 0052): Pango >= 1.44 + HarfBuzz + fonts. Tesseract (ADR 0048) is optional; without
# it, scans fall back to vision reading.
RUN set -eux; \
    apt-get update; \
    # Security fixes released after the pinned base image (OpenSSL, GnuTLS, ...).
    apt-get upgrade -y --no-install-recommends; \
    apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 \
        libfontconfig1 fonts-dejavu-core fonts-liberation2 ca-certificates tini; \
    if [ "$WITH_TESSERACT" = "1" ]; then \
        apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng; \
    fi; \
    rm -rf /var/lib/apt/lists/*; \
    groupadd --system --gid 10001 eximflow; \
    useradd --system --uid 10001 --gid eximflow --home-dir /app --shell /usr/sbin/nologin eximflow

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_VERSION=${APP_VERSION} \
    APP_ENV=production \
    OCR_PROVIDER=none
WORKDIR /app
COPY --from=build --chown=root:root /app /app
COPY --chown=root:root --chmod=0755 docker/entrypoint.sh /usr/local/bin/eximflow-entrypoint
COPY --chown=root:root --chmod=0755 docker/healthcheck.py /usr/local/bin/eximflow-healthcheck
# The code is owned by root and read-only for the app user; it writes nothing to the image.
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "/usr/local/bin/eximflow-healthcheck"]
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/eximflow-entrypoint"]
CMD ["api"]
