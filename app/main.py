"""FastAPI application factory. `uvicorn app.main:app`."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.openapi import install_openapi, operation_id
from app.api.v1.router import api_router
from app.clients.storage.factory import get_storage
from app.clients.vectors.factory import close_vector_store, get_vector_store
from app.core.config import get_settings
from app.core.exceptions import install_error_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.core.redis import close_redis
from app.core.tracing import configure_tracing
from app.db.session import engine
from app.db.vectors import ensure_vector_collections

log = get_logger("startup")


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    if settings.allows_fakes:
        # Locally the bucket may not exist yet; cells provision it with infra. /readyz reports it.
        with contextlib.suppress(Exception):
            await get_storage().ensure_bucket()
    # Vector collections are schema, not data: create any that are missing (idempotent). A
    # failure here is reported by /readyz rather than refusing to boot.
    try:
        await ensure_vector_collections(
            get_vector_store(), dense_size=settings.embedding_dimensions
        )
    except Exception:  # noqa: BLE001
        log.warning("vector_collections_not_ensured")
    log.info("startup", cell_id=settings.cell_id, app_env=settings.app_env.value)
    try:
        yield
    finally:
        await close_vector_store()
        await close_redis()
        await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()
    configure_tracing("api")

    app = FastAPI(
        title="EximFlow API",
        version=settings.app_version,
        lifespan=lifespan,
        docs_url=None if settings.is_prod else "/docs",
        redoc_url=None,
        generate_unique_id_function=operation_id,
    )
    install_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id", "etag"],
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    install_openapi(app)

    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz")
    return app


app = create_app()
