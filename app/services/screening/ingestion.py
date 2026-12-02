"""Loading the official lists (ADR 0234 §2) and asking every workspace to re-screen (ADR 0235 §5).

`refresh` runs from the beat job: for each configured source it downloads the file, parses it and
`ingest`s the snapshot; one list failing never stops the others. `ingest` is idempotent: the same
entries (by content hash, whatever the file's generation stamp) are the same version, and only
the check time moves. New content becomes a new current version in one transaction (the previous
one is superseded and its entries purged; versions themselves are kept, results name them). Then
every active workspace gets a `screening.rescreen` timer, deduplicated per version.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from app.clients.screening_lists.base import (
    ListSnapshot,
    ScreeningListError,
    ScreeningListSource,
)
from app.core import clock
from app.core.constants import ActorType
from app.core.ids import new_id
from app.core.logging import get_logger
from app.core.screening_constants import (
    RESCREEN_SUBJECT,
    RESCREEN_TIMER,
    ListVersionStatus,
    ScreeningListCode,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, system_session, tenant_session
from app.models.sanctions import ScreeningListVersion
from app.repositories.reliability import TimerRepository
from app.repositories.sanctions import ScreeningListRepository, ScreeningTenantDirectory
from app.services.screening.names import normalise

log = get_logger("screening_lists")

TENANT_PAGE: Final = 500


@dataclass(frozen=True)
class IngestReport:
    list_code: ScreeningListCode
    # created: a new current version; unchanged: same content as the current one; failed.
    outcome: str
    version_id: uuid.UUID | None = None
    version_label: str | None = None
    entry_count: int = 0
    error: str | None = None


@dataclass
class RefreshReport:
    lists: list[IngestReport] = field(default_factory=list)
    # Re-screen timers scheduled (one per workspace per new version).
    rescreens_scheduled: int = 0

    @property
    def created(self) -> list[IngestReport]:
        return [r for r in self.lists if r.outcome == "created"]


def _rows(
    snapshot: ListSnapshot, version_id: uuid.UUID
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries: list[dict[str, Any]] = []
    names: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    for entry in snapshot.entries:
        if entry.source_ref in seen_refs:
            continue
        seen_refs.add(entry.source_ref)
        entry_id = new_id()
        entries.append(
            {
                "id": entry_id,
                "version_id": version_id,
                "list_code": snapshot.list_code.value,
                "source_ref": entry.source_ref,
                "entity_type": entry.entity_type.value,
                "primary_name": entry.primary_name[:500],
                "sub_list": entry.sub_list[:200] if entry.sub_list else None,
                "programmes": [p[:300] for p in entry.programmes],
                "countries": [c[:100] for c in entry.countries],
                "birth_dates": [b[:100] for b in entry.birth_dates],
                "listed_on": entry.listed_on,
                "remarks": entry.remarks,
                "fingerprint": entry.fingerprint(),
            }
        )
        seen_names: set[tuple[str, str]] = set()
        for name in entry.names:
            normalised = normalise(name.name)
            if normalised.is_empty or (name.name, name.kind.value) in seen_names:
                continue
            seen_names.add((name.name, name.kind.value))
            names.append(
                {
                    "id": new_id(),
                    "entry_id": entry_id,
                    "version_id": version_id,
                    "name": name.name[:500],
                    "kind": name.kind.value,
                    "strength": name.strength.value,
                    "normalized": normalised.text[:500],
                    "joined": normalised.joined[:500],
                    "keys": [k[:100] for k in normalised.keys],
                }
            )
    return entries, names


class ScreeningListIngestion:
    def __init__(
        self, sessions: SessionMaker, *, tenant_ids: Sequence[uuid.UUID] | None = None
    ) -> None:
        self._sessions = sessions
        # Re-screen only these workspaces (one workspace by hand, tests); None: every active one.
        self._tenant_ids = list(tenant_ids) if tenant_ids is not None else None

    async def ingest(self, snapshot: ListSnapshot, *, fetched_at: datetime) -> IngestReport:
        code = snapshot.list_code
        content_hash = snapshot.content_hash()
        now = clock.now()
        async with system_session(self._sessions) as session:
            lists = ScreeningListRepository(session)
            # The only transaction that writes the list tables, as their writer role.
            await lists.assume_writer()
            await lists.lock_list(code.value)
            current = await lists.current(code.value)
            if current is not None and current.content_sha256 == content_hash:
                current.last_checked_at = now
                await lists.flush()
                return IngestReport(
                    code,
                    "unchanged",
                    version_id=current.id,
                    version_label=current.version_label,
                    entry_count=current.entry_count,
                )
            if current is not None:
                await lists.supersede(current, at=now)
            version_id = new_id()
            entries, names = _rows(snapshot, version_id)
            await lists.add(
                ScreeningListVersion(
                    id=version_id,
                    list_code=code.value,
                    version_label=snapshot.version_label[:200],
                    published_at=snapshot.published_at,
                    content_sha256=content_hash,
                    source_url=snapshot.source_url[:500],
                    fetched_at=fetched_at,
                    last_checked_at=now,
                    entry_count=len(entries),
                    name_count=len(names),
                    status=ListVersionStatus.CURRENT.value,
                )
            )
            await lists.insert_entries(entries)
            await lists.insert_names(names)
            purged = await lists.purge_superseded(code.value)
        log.info(
            "screening_list_loaded",
            list=code.value,
            version=snapshot.version_label,
            entries=len(entries),
            names=len(names),
            purged=purged,
        )
        return IngestReport(
            code,
            "created",
            version_id=version_id,
            version_label=snapshot.version_label,
            entry_count=len(entries),
        )

    async def refresh(
        self, sources: Mapping[ScreeningListCode, ScreeningListSource]
    ) -> RefreshReport:
        report = RefreshReport()
        for code, source in sources.items():
            try:
                fetched = await source.fetch()
                snapshot = source.parse(fetched)
                report.lists.append(await self.ingest(snapshot, fetched_at=fetched.fetched_at))
            except ScreeningListError as exc:
                log.warning(
                    "screening_list_failed",
                    list=code.value,
                    error=str(exc),
                    retryable=exc.retryable,
                )
                report.lists.append(IngestReport(code, "failed", error=type(exc).__name__))
        for created in report.created:
            assert created.version_id is not None
            report.rescreens_scheduled += await self.schedule_rescreens(created.version_id)
        return report

    async def schedule_rescreens(self, version_id: uuid.UUID) -> int:
        """One `screening.rescreen` timer per active workspace, due now, deduplicated per
        version (a repeat schedules nothing new). Returns the workspaces scheduled."""
        if self._tenant_ids is not None:
            for tenant_id in self._tenant_ids:
                await self._schedule(tenant_id, version_id)
            return len(self._tenant_ids)
        count = 0
        after: uuid.UUID | None = None
        while True:
            async with system_session(self._sessions) as session:
                tenants = await ScreeningTenantDirectory(session).active_after(
                    after, limit=TENANT_PAGE
                )
            if not tenants:
                return count
            for tenant_id in tenants:
                await self._schedule(tenant_id, version_id)
                count += 1
            after = tenants[-1]

    async def _schedule(self, tenant_id: uuid.UUID, version_id: uuid.UUID) -> None:
        ctx = TenantContext(tenant_id=tenant_id, actor_type=ActorType.SYSTEM)
        async with tenant_session(ctx, self._sessions) as session:
            await TimerRepository(session).schedule(
                tenant_id=tenant_id,
                kind=RESCREEN_TIMER,
                subject_type=RESCREEN_SUBJECT,
                subject_id=version_id,
                due_at=clock.now(),
                payload={"version_id": str(version_id), "page": 0},
                dedupe_key=f"{RESCREEN_TIMER}:{version_id}",
            )
