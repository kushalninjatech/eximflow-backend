"""AI highlights on a report (#107): `POST /reports/{key}/summary`.

The service runs the report with the posted query through `ReportService` (so the caller's column
visibility, entity scope and pack apply exactly as for `GET /reports/{key}`), builds the facts in
code and asks the model only to word a selection of them. Nothing is stored except `ai_runs`.
A model failure is a 200 with no highlights; the report itself is unaffected.
"""

from __future__ import annotations

import json

from app.ai.reports.summary import MAX_ROWS, Fact, ReportSummariser, build_facts
from app.core import clock
from app.core.pagination import MAX_LIMIT
from app.core.tenancy import TenantContext
from app.schemas.report import ReportData, ReportGroupBlock, ReportRow
from app.schemas.report_summary import ReportSummaryCreate, ReportSummaryRead
from app.services.report_service import ReportService


class ReportSummaryService:
    def __init__(
        self, ctx: TenantContext, reports: ReportService, summariser: ReportSummariser
    ) -> None:
        self._ctx = ctx
        self._reports = reports
        self._summariser = summariser

    async def _result(self, key: str, body: ReportSummaryCreate) -> tuple[ReportData, bool]:
        """The report's rows (up to `MAX_ROWS`) and whether they are all of them."""
        query = body.query
        filters = json.dumps(query.filters) if query.filters else None
        rows: list[ReportRow] = []
        groups: dict[str | None, ReportGroupBlock] = {}
        cursor: str | None = None
        while True:
            page = await self._reports.data(
                key,
                filters=filters,
                group_by=query.group_by,
                sort=query.sort,
                cursor=cursor,
                limit=MAX_LIMIT,
            )
            rows += page.rows
            groups.update({g.key: g for g in page.groups})
            cursor = page.next_cursor
            if cursor is None or len(rows) >= MAX_ROWS:
                merged = page.model_copy(update={"rows": rows, "groups": list(groups.values())})
                return merged, cursor is None

    async def summarise(self, key: str, body: ReportSummaryCreate) -> ReportSummaryRead:
        data, complete = await self._result(key, body)
        facts: list[Fact] = build_facts(data, complete=complete)
        accepted = await self._summariser.summarise(self._ctx, title=data.title, facts=facts)
        return ReportSummaryRead(
            key=data.key.value,
            highlights=accepted.highlights,
            confidence=accepted.confidence,
            dropped=accepted.dropped,
            generated_at=clock.now(),
        )
