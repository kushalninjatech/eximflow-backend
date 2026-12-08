"""The log of questions asked of the reports (tenant-scoped, RLS; ADR 0456)."""

from __future__ import annotations

from app.models.report_question_run import ReportQuestionRun
from app.repositories.base import BaseRepository


class ReportQuestionRunRepository(BaseRepository[ReportQuestionRun]):
    model = ReportQuestionRun

    async def add(self, run: ReportQuestionRun) -> ReportQuestionRun:
        self.db.add(run)
        await self.db.flush()
        return run
