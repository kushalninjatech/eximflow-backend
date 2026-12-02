"""List ingestion on the real database (ADR 0234 §2): every adapter's fixture loads as a version,
loading it again changes nothing (idempotent), new content becomes a new current version and the
old one is superseded with its entries purged. Runs as the app role (the job's grants)."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.clients.screening_lists.base import ListName
from app.core.screening_constants import RESCREEN_TIMER, ListNameKind, ScreeningListCode
from app.db.session import system_session, tenant_session
from app.models.outbox import Timer
from app.models.sanctions import ScreeningListEntry, ScreeningListName, ScreeningListVersion
from app.repositories.sanctions import ScreeningListRepository, ScreeningTenantDirectory
from app.services.screening.engine import NameScreener
from app.services.screening.ingestion import ScreeningListIngestion
from tests.clients.screening_lists.helpers import REAL_LISTS, fetched, fixture_bytes, source
from tests.integration.conftest import Workspace
from tests.integration.screening.conftest import (
    FETCHED,
    LISTED,
    LISTED_COMPANY,
    ctx,
    for_ws,
    load,
)

pytestmark = pytest.mark.integration


async def _versions(
    sessions: async_sessionmaker[AsyncSession], code: ScreeningListCode
) -> list[ScreeningListVersion]:
    async with system_session(sessions) as s:
        rows = await s.execute(
            select(ScreeningListVersion)
            .where(ScreeningListVersion.list_code == code.value)
            .order_by(ScreeningListVersion.fetched_at, ScreeningListVersion.created_at)
        )
        return list(rows.scalars())


async def _count(
    sessions: async_sessionmaker[AsyncSession], model: type, version_id: object
) -> int:
    async with system_session(sessions) as s:
        stmt = select(func.count()).select_from(model).where(model.version_id == version_id)  # type: ignore[attr-defined]
        return int((await s.execute(stmt)).scalar_one())


@pytest.mark.parametrize("code", REAL_LISTS)
async def test_every_adapter_fixture_loads_once_and_is_idempotent(
    code: ScreeningListCode,
    ingestion: ScreeningListIngestion,
    api_sessions: async_sessionmaker[AsyncSession],
) -> None:
    snapshot = source(code).parse(fetched(fixture_bytes(code)))

    first = await ingestion.ingest(snapshot, fetched_at=FETCHED)
    assert first.outcome == "created"
    assert first.entry_count == len({e.source_ref for e in snapshot.entries})
    [loaded] = [v for v in await _versions(api_sessions, code) if v.status == "current"]

    again = await ingestion.ingest(
        source(code).parse(fetched(fixture_bytes(code))), fetched_at=FETCHED
    )
    assert again.outcome == "unchanged"
    assert again.version_id == first.version_id

    versions = [v for v in await _versions(api_sessions, code) if v.status == "current"]
    assert [v.id for v in versions] == [first.version_id]
    current = versions[0]
    assert current.version_label == snapshot.version_label
    assert current.entry_count == await _count(api_sessions, ScreeningListEntry, current.id)
    assert current.name_count == await _count(api_sessions, ScreeningListName, current.id)
    assert current.fetched_at == FETCHED  # the second read only moved last_checked_at
    assert current.last_checked_at >= loaded.last_checked_at  # both from the app clock

    # The synthetic target is found by name through the index.
    async with system_session(api_sessions) as s:
        result = await NameScreener.on(s).screen_names(["Zorvanthe Petro Trade Ltd"])
    if any("zorvanthe" in n.name.casefold() for e in snapshot.entries for n in e.names):
        assert [h.entry_ref for h in result.hits if h.list_code is code]


async def test_new_content_is_a_new_version_and_the_old_entries_are_purged(
    ingestion: ScreeningListIngestion, api_sessions: async_sessionmaker[AsyncSession]
) -> None:
    v1 = await load(ingestion, version="synthetic-1")
    # The same entries under a new generation label: still the same version.
    same = await load(ingestion, version="synthetic-1b")
    assert same.outcome == "unchanged"
    assert same.version_id == v1.version_id

    changed = replace(
        LISTED_COMPANY,
        names=(*LISTED_COMPANY.names, ListName("Zorvan Kolvex", ListNameKind.ALIAS)),
    )
    v2 = await load(ingestion, [changed, LISTED[1]], version="synthetic-2")
    assert v2.outcome == "created"
    assert v2.version_id != v1.version_id

    versions = await _versions(api_sessions, ScreeningListCode.FAKE)
    by_id = {v.id: v for v in versions}
    assert by_id[v1.version_id].status == "superseded"
    assert by_id[v1.version_id].superseded_at is not None
    assert by_id[v2.version_id].status == "current"
    assert await _count(api_sessions, ScreeningListEntry, v1.version_id) == 0
    assert await _count(api_sessions, ScreeningListEntry, v2.version_id) == 2
    async with system_session(api_sessions) as s:
        current = await ScreeningListRepository(s).current_versions()
    assert [v.version_label for v in current] == ["synthetic-2"]


async def test_stored_names_carry_normalised_forms_and_keys(
    ingestion: ScreeningListIngestion, api_sessions: async_sessionmaker[AsyncSession]
) -> None:
    report = await load(ingestion)
    async with system_session(api_sessions) as s:
        rows = (
            (
                await s.execute(
                    select(ScreeningListName).where(
                        ScreeningListName.version_id == report.version_id
                    )
                )
            )
            .scalars()
            .all()
        )
    by_name = {r.name: r for r in rows}
    primary = by_name["Zorvanthe Petrotrade LLC"]
    assert primary.normalized == "zorvanthe petrotrade"
    assert primary.joined == "zorvanthepetrotrade"
    assert "zorvanthe" in primary.keys
    assert by_name["ZPT"].strength == "weak"
    assert by_name["Иванор Петраск Сергеев"].kind == "original_script"
    assert by_name["Иванор Петраск Сергеев"].normalized == "ivanor petrask sergeev"


async def test_refresh_reports_each_list_and_one_failure_does_not_stop_the_others(
    ws: Workspace,
) -> None:
    from app.clients.screening_lists.base import FetchedList, ScreeningListError
    from app.clients.screening_lists.fake import FakeScreeningListSource

    class Broken(FakeScreeningListSource):
        async def fetch(self) -> FetchedList:
            raise ScreeningListError("publisher down")

    report = await for_ws(ws).refresh(
        {
            ScreeningListCode.UN_SC: Broken(code=ScreeningListCode.UN_SC),
            ScreeningListCode.FAKE: FakeScreeningListSource(LISTED),
        }
    )
    outcomes = {r.list_code: r.outcome for r in report.lists}
    assert outcomes == {ScreeningListCode.UN_SC: "failed", ScreeningListCode.FAKE: "created"}
    assert [r.list_code for r in report.created] == [ScreeningListCode.FAKE]
    # The workspace got a re-screen timer for the new version, deduplicated per version.
    assert report.rescreens_scheduled == 1
    async with tenant_session(ctx(ws), ws.sessions) as s:
        timers = (await s.execute(select(Timer).where(Timer.kind == RESCREEN_TIMER))).scalars()
        rows = list(timers)
    assert len(rows) == 1
    assert rows[0].dedupe_key == f"{RESCREEN_TIMER}:{report.created[0].version_id}"
    assert await for_ws(ws).schedule_rescreens(report.created[0].version_id) == 1
    async with tenant_session(ctx(ws), ws.sessions) as s:
        count = (
            await s.execute(
                select(func.count()).select_from(Timer).where(Timer.kind == RESCREEN_TIMER)
            )
        ).scalar_one()
    assert count == 1


async def test_tenant_directory_pages_through_active_workspaces(
    ws: Workspace, other_ws: Workspace, api_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with system_session(api_sessions) as s:
        directory = ScreeningTenantDirectory(s)
        seen: list[uuid.UUID] = []
        after = None
        while page := await directory.active_after(after, limit=50):
            seen += page
            after = page[-1]
    assert seen == sorted(seen)
    assert {ws.tenant_id, other_ws.tenant_id} <= set(seen)


async def test_name_screener_without_lists_reports_nothing_screened(
    api_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with system_session(api_sessions) as s:
        result = await NameScreener.on(s).screen_names(["Zorvanthe Petrotrade"])
    assert not result.screened
    assert result.hits == []


async def test_name_screener_for_sign_up(
    ingestion: ScreeningListIngestion, api_sessions: async_sessionmaker[AsyncSession]
) -> None:
    await load(ingestion)
    async with system_session(api_sessions) as s:
        result = await NameScreener.on(s).screen_names(
            ["ZORVANTHE PETRO-TRADE L.L.C.", "Meridian Synthetic Exports", "Иванор Сергеев"]
        )
    assert result.screened
    assert [x.list_code for x in result.lists] == [ScreeningListCode.FAKE]
    refs = {h.entry_ref: h for h in result.hits}
    assert set(refs) == {"SYN-C-1", "SYN-P-1"}
    assert refs["SYN-C-1"].match_type.value == "exact"
    assert refs["SYN-C-1"].version_label == "synthetic-1"
