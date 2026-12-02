"""Fixtures for screening on the real test database (ADRs 0234, 0235).

The list tables are global: every test here starts and ends with no current list, so other
modules' tests (which create many parties) never screen against what these tests load. Versions
can't be deleted while tenant results point at them (and the owner role can't see tenant rows
under FORCE RLS), so cleaning up supersedes them and purges their entries: no current list means
the module is inert.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_object_storage, get_pdf, get_queue, get_upload_scanner
from app.clients.pdf.fake import HtmlOnlyRenderer
from app.clients.queue.fake import FakeTaskQueue
from app.clients.scanning.fake import FakeScanner
from app.clients.screening_lists.base import ListEntry, ListName
from app.clients.screening_lists.fake import FakeScreeningListSource
from app.clients.storage.fake import FakeStorage
from app.core.constants import ActorType
from app.core.screening_constants import (
    AliasStrength,
    ListEntityType,
    ListNameKind,
    ScreeningListCode,
)
from app.core.tenancy import TenantContext
from app.db.rls import SCREENING_LISTS_ROLE
from app.services.screening.ingestion import IngestReport, ScreeningListIngestion
from app.services.timer_dispatch_service import TimerDispatchService
from tests.integration.conftest import Workspace

API = "/api/v1"
FETCHED = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)

# Invented look-alikes only (never a real listing).
LISTED_COMPANY = ListEntry(
    source_ref="SYN-C-1",
    entity_type=ListEntityType.ENTITY,
    names=(
        ListName("Zorvanthe Petrotrade LLC"),
        ListName("Zorvan Petro Trading", ListNameKind.ALIAS),
        ListName("ZPT", ListNameKind.ALIAS, AliasStrength.WEAK),
    ),
    sub_list="SYN",
    programmes=("SYNTHETIC-1",),
    countries=("XX",),
)
LISTED_PERSON = ListEntry(
    source_ref="SYN-P-1",
    entity_type=ListEntityType.INDIVIDUAL,
    names=(
        ListName("Ivanor Petrask Sergeyev"),
        ListName("Иванор Петраск Сергеев", ListNameKind.ORIGINAL_SCRIPT),
    ),
    sub_list="SYN",
    programmes=("SYNTHETIC-2",),
)
LISTED = (LISTED_COMPANY, LISTED_PERSON)


async def _clear_lists(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as s, s.begin():
        await s.execute(text(f"SET LOCAL ROLE {SCREENING_LISTS_ROLE}"))
        await s.execute(
            text(
                "UPDATE screening_list_versions SET status = 'superseded',"
                " superseded_at = coalesce(superseded_at, now()) WHERE status = 'current'"
            )
        )
        await s.execute(text("DELETE FROM screening_list_entries"))


@pytest.fixture(autouse=True)
async def no_lists(app_sessions: async_sessionmaker[AsyncSession]) -> AsyncIterator[None]:
    await _clear_lists(app_sessions)
    yield
    await _clear_lists(app_sessions)


@pytest.fixture
def ingestion(api_sessions: async_sessionmaker[AsyncSession]) -> ScreeningListIngestion:
    """Re-screens only workspaces a test names (`for_ws`): the database is shared."""
    return ScreeningListIngestion(api_sessions, tenant_ids=[])


def for_ws(ws: Workspace) -> ScreeningListIngestion:
    return ScreeningListIngestion(ws.sessions, tenant_ids=[ws.tenant_id])


async def load(
    ingestion: ScreeningListIngestion,
    entries: Sequence[ListEntry] = LISTED,
    *,
    version: str = "synthetic-1",
    code: ScreeningListCode = ScreeningListCode.FAKE,
) -> IngestReport:
    source = FakeScreeningListSource(entries, version_label=version, code=code)
    fetched = await source.fetch()
    return await ingestion.ingest(source.parse(fetched), fetched_at=FETCHED)


@pytest.fixture
def queue() -> FakeTaskQueue:
    return FakeTaskQueue()


@pytest.fixture
def app(app: FastAPI, queue: FakeTaskQueue) -> FastAPI:
    """As the compose tests: fake storage, queue and scanner; HTML-only PDF renderer."""
    storage, pdf = FakeStorage(), HtmlOnlyRenderer()
    app.dependency_overrides[get_object_storage] = lambda: storage
    app.dependency_overrides[get_queue] = lambda: queue
    app.dependency_overrides[get_upload_scanner] = lambda: FakeScanner()
    app.dependency_overrides[get_pdf] = lambda: pdf
    return app


def ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def fire_timers(ws: Workspace, *, now: datetime | None = None) -> int:
    """Run the workspace's due timers through the real dispatcher and handler registry."""
    from app.core import clock

    report = await TimerDispatchService(ws.sessions).fire_due(ctx(ws), now=now or clock.now())
    assert report.failed == 0
    return report.fired


def ok(r: httpx.Response, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


async def new_party(
    client: httpx.AsyncClient,
    ws: Workspace,
    name: str,
    *,
    roles: Sequence[str] = ("customer",),
    country: str = "DE",
) -> dict[str, Any]:
    body = {"legal_name": name, "roles": list(roles), "country": country}
    return ok(await client.post(f"{API}/parties", json=body, headers=ws.headers()), 201)  # type: ignore[no-any-return]


def tag() -> str:
    return uuid.uuid4().hex[:6]
