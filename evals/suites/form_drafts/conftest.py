"""Live form_drafts eval fixtures: the Docker-backed workspace of the integration suite, an `app`
with the product index limited to exact catalogue matches, and our own `client`.

`tests/conftest.py` is not imported: it pins fake providers in the environment, which would break
the live run.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_object_storage, get_product_index
from app.clients.embeddings.fake import FakeEmbeddings
from app.clients.storage.fake import FakeStorage
from app.clients.vectors.fake import FakeVectorStore
from app.core.tenancy import TenantContext
from app.db.vectors import VectorRepository
from app.services.product_index_service import ProductHit, ProductIndexService
from tests.integration.conftest import (  # noqa: F401 - pytest finds fixtures by name
    api_engine,
    api_sessions,
    app,
    app_engine,
    app_sessions,
    make_workspace,
    owner_engine,
    stack_settings,
    ws,
)


class NoSemanticHits(ProductIndexService):
    """Exact SKU / name matches only, so product matching is deterministic."""

    async def search(self, ctx: TenantContext, text: str, *, limit: int = 10) -> list[ProductHit]:
        return []


@pytest.fixture
def draft_app(app: FastAPI) -> FastAPI:  # noqa: F811 - the imported fixture
    storage = FakeStorage()
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_product_index] = lambda: NoSemanticHits(
        VectorRepository(FakeVectorStore()), FakeEmbeddings()
    )
    return app


@pytest.fixture
async def client(draft_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=draft_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
