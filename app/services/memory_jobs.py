"""Nightly memory jobs (BUILD_PROMPT §11.2-11.3, ADR 0060-0061), independent of Celery.

Per tenant, in that tenant's RLS session: learn from feedback (propose memories and rule
suggestions from repeated corrections), then consolidate memory (merge duplicates, expire stale
items, flag contradictions for a person, re-index what the vector index is missing).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.clients.queue.base import TaskQueue
from app.core.ai_features import AIFeature
from app.db.session import SessionMaker
from app.repositories.learning import memory_job_repositories, tenants_for_memory_jobs
from app.schemas.memory import ConsolidationReport
from app.services.ai_feature_service import AIFeatureGate
from app.services.learning_service import LearningReport, LearningService
from app.services.memory_index import MemoryIndex
from app.services.memory_service import MemoryService
from app.services.outbox_dispatcher import system_context
from app.services.rule_pack_service import RulePackService

MEMORY_TENANT_TASK = "eximflow.memory.nightly_tenant"


class MemoryJobReport(BaseModel):
    learning: LearningReport
    consolidation: ConsolidationReport
    # True when Memory and learning is off for the workspace (ADR 0080): nothing ran.
    skipped: bool = False


async def fan_out_memory_jobs(sessions: SessionMaker, queue: TaskQueue) -> int:
    tenants = await tenants_for_memory_jobs(sessions)
    for tenant_id in tenants:
        await queue.enqueue(MEMORY_TENANT_TASK, system_context(tenant_id), {})
    return len(tenants)


async def run_memory_jobs(
    sessions: SessionMaker, tenant_id: uuid.UUID, *, index: MemoryIndex | None
) -> MemoryJobReport:
    ctx = system_context(tenant_id)
    if not await AIFeatureGate.on(sessions).enabled(ctx, AIFeature.MEMORY):
        return MemoryJobReport(
            learning=LearningReport(), consolidation=ConsolidationReport(), skipped=True
        )
    async with memory_job_repositories(ctx, sessions) as r:
        store = r.store
        memory = MemoryService(
            ctx,
            store.memory,
            store.parties,
            store.products,
            store.audit,
            store.events,
            index=index,
        )
        rules = RulePackService(
            ctx,
            r.rule_packs,
            r.rule_pack_versions,
            r.doc_rules,
            r.doc_dependencies,
            r.rule_suggestions,
            store.audit,
            store.events,
        )
        learning = await LearningService(ctx, r.learning, store.lookups, memory, rules).run()
    async with memory_job_repositories(ctx, sessions) as r:
        store = r.store
        memory = MemoryService(
            ctx,
            store.memory,
            store.parties,
            store.products,
            store.audit,
            store.events,
            index=index,
        )
        consolidation = await memory.consolidate()
    return MemoryJobReport(learning=learning, consolidation=consolidation)
