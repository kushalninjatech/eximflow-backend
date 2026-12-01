"""Semantic memory: propose, confirm, retrieve, consolidate (BUILD_PROMPT §11, ADR 0060).

- `propose` stores a memory as `proposed`. Proposed memories are NEVER used: retrieval only returns
  `confirmed` rows, checked in Postgres even when the vector index answered.
- `confirm` / `reject` are a person's decision (the "Learned from your history" panel); a
  confirmed memory is indexed in Qdrant after commit, unless Memory and learning is off (ADR 0080):
  then it is kept in Postgres only and the nightly consolidation indexes it once the feature is on. When the memory was proposed through an
  approval (Purser), that approval is settled the same way, and approving it confirms the memory
  (`apply`, the `confirm_memory` applier).
- `retrieve` is hybrid: vector search (tenant-forced in `VectorRepository`) narrowed by Postgres
  filters on status, scope and validity. Without a vector index it falls back to Postgres only.
- `consolidate` (nightly) merges duplicates, expires stale items, flags contradictions for a person
  and re-indexes confirmed items the index is missing.
"""

from __future__ import annotations

import builtins
import re
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any, Protocol

from app.core import clock, copy
from app.core.ai_features import AIFeature
from app.core.approval_constants import ActionType
from app.core.constants import AuditAction
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.core.permissions import Permission
from app.core.purser_constants import MemoryScope, MemoryStatus
from app.core.tenancy import TenantContext
from app.models.memory import MemoryItem
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.ai_feature import AIFeatureSettingRepository
from app.repositories.memory import MemoryItemRepository, ScopeKey
from app.repositories.party import PartyRepository
from app.repositories.product import ProductRepository
from app.schemas.auth import CurrentUser
from app.schemas.memory import (
    ConsolidationReport,
    MemoryPage,
    MemoryProposal,
    MemoryRead,
    MemoryScopeRef,
)
from app.services.ai_feature_service import feature_enabled
from app.services.approval_service import InternalDecision
from app.services.memory_index import TENANT_SCOPE_ID, IndexEntry, MemoryIndex

log = get_logger("memory")

SUBJECT = "memory_item"
STALE_PROPOSAL_AFTER = timedelta(days=90)
MAX_RETRIEVED = 8


class ApprovalSettler(Protocol):
    async def settle_internal(
        self,
        subject_type: str,
        subject_id: uuid.UUID,
        *,
        approved: bool,
        actor: CurrentUser,
        reason: str | None = None,
    ) -> list[uuid.UUID]: ...


def normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[^\w]+", " ", folded).strip()


def scope_ref(scope: str, scope_id: uuid.UUID | None, scope_key: str | None) -> str:
    if scope_id is not None:
        return str(scope_id)
    if scope_key is not None:
        return scope_key
    return TENANT_SCOPE_ID


def _scope_group(item: MemoryItem) -> tuple[str, str]:
    return (item.scope, scope_ref(item.scope, item.scope_id, item.scope_key))


def same_fact(a: MemoryItem, b: MemoryItem) -> bool:
    """Duplicates: same scope, same kind, and the same words or the same structured fact."""
    if _scope_group(a) != _scope_group(b) or a.kind != b.kind:
        return False
    if normalise(a.text) == normalise(b.text):
        return True
    fa, fb = a.structured.get("field"), b.structured.get("field")
    return fa is not None and fa == fb and a.structured.get("value") == b.structured.get("value")


def contradicts(a: MemoryItem, b: MemoryItem) -> bool:
    """Same scope and structured field, different value: a person must pick one."""
    if _scope_group(a) != _scope_group(b):
        return False
    fa, fb = a.structured.get("field"), b.structured.get("field")
    return fa is not None and fa == fb and a.structured.get("value") != b.structured.get("value")


class MemoryService:
    def __init__(
        self,
        ctx: TenantContext,
        items: MemoryItemRepository,
        parties: PartyRepository,
        products: ProductRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        index: MemoryIndex | None = None,
        settler: ApprovalSettler | None = None,
        features: AIFeatureSettingRepository | None = None,
    ) -> None:
        self._ctx = ctx
        self._items = items
        self._parties = parties
        self._products = products
        self._audit = audit
        self._events = events
        self._index = index
        self._settler = settler
        # Memory and learning switch (ADR 0080), read before a confirmed fact is embedded;
        # None = on (callers that already checked it: the nightly jobs, Purser).
        self._features = features

    # ---------------------------------------------------------------- propose

    async def propose(
        self, data: MemoryProposal, *, approval_id: uuid.UUID | None = None
    ) -> MemoryRead:
        if data.dedupe_key is not None:
            existing = await self._items.by_dedupe_key(data.dedupe_key)
            if existing is not None:
                return MemoryRead.model_validate(existing)
        await self._check_scope(data)
        item = await self._items.add(
            MemoryItem(
                tenant_id=self._ctx.tenant_id,
                scope=data.scope.value,
                scope_id=data.scope_id,
                scope_key=data.scope_key,
                kind=data.kind.value,
                text=data.text,
                structured=dict(data.structured),
                status=MemoryStatus.PROPOSED.value,
                source=data.source.value,
                provenance=[p.model_dump(mode="json") for p in data.provenance],
                confidence=data.confidence,
                valid_from=data.valid_from,
                valid_to=data.valid_to,
                dedupe_key=data.dedupe_key,
                approval_id=approval_id,
                created_by=self._ctx.actor_id,
                conflicts_with_ids=[],
            )
        )
        await self._record(item, AuditAction.CREATE, "memory.proposed", "proposed")
        await self._items.refresh(item)
        return MemoryRead.model_validate(item)

    async def exists(self, dedupe_key: str) -> bool:
        return await self._items.by_dedupe_key(dedupe_key) is not None

    async def link_approval(self, memory_id: uuid.UUID, approval_id: uuid.UUID) -> None:
        item = await self._require(memory_id, lock=True)
        item.approval_id = approval_id
        await self._items.flush()

    async def _check_scope(self, ref: MemoryScopeRef) -> None:
        if (
            ref.scope is MemoryScope.PARTY
            and ref.scope_id is not None
            and await self._parties.get_live(ref.scope_id) is None
        ):
            raise BadRequestError(copy.MEMORY["scope_unknown"].format(scope="party"))
        if (
            ref.scope is MemoryScope.PRODUCT
            and ref.scope_id is not None
            and await self._products.get(ref.scope_id) is None
        ):
            raise BadRequestError(copy.MEMORY["scope_unknown"].format(scope="product"))

    # ---------------------------------------------------------------- decide

    async def confirm(
        self, memory_id: uuid.UUID, actor: CurrentUser, note: str | None = None
    ) -> MemoryRead:
        item = await self._decide(memory_id, actor, approved=True, note=note)
        if self._settler is not None:
            await self._settler.settle_internal(SUBJECT, item.id, approved=True, actor=actor)
        return MemoryRead.model_validate(item)

    async def reject(
        self, memory_id: uuid.UUID, actor: CurrentUser, note: str | None = None
    ) -> MemoryRead:
        item = await self._decide(memory_id, actor, approved=False, note=note)
        if self._settler is not None:
            await self._settler.settle_internal(
                SUBJECT, item.id, approved=False, actor=actor, reason=note
            )
        return MemoryRead.model_validate(item)

    async def apply(self, decision: InternalDecision, actor: CurrentUser) -> None:
        """`confirm_memory` approvals: approving confirms the memory, rejecting rejects it."""
        if decision.action_type is not ActionType.CONFIRM_MEMORY or decision.subject_id is None:
            raise ConflictError(copy.APPROVAL_ERRORS["no_applier"])
        if Permission.MASTER_WRITE not in actor.permissions:
            raise PermissionDeniedError("You don't have permission to do that.")
        await self._decide(decision.subject_id, actor, approved=decision.approved, note=None)

    async def _decide(
        self, memory_id: uuid.UUID, actor: CurrentUser, *, approved: bool, note: str | None
    ) -> MemoryItem:
        item = await self._require(memory_id, lock=True)
        if item.status != MemoryStatus.PROPOSED.value:
            raise ConflictError(copy.MEMORY["not_proposed"], details={"status": item.status})
        now = clock.now()
        before = item.status
        item.status = (MemoryStatus.CONFIRMED if approved else MemoryStatus.REJECTED).value
        item.decided_by = actor.user_id
        item.decided_at = now
        item.decision_note = note
        item.updated_by = actor.user_id
        if approved:
            item.confirmed_by = actor.user_id
            item.confirmed_at = now
            item.qdrant_point_id = item.id
        item.version += 1
        await self._items.flush()
        await self._record(
            item,
            AuditAction.APPROVE if approved else AuditAction.REJECT,
            "memory.confirmed" if approved else "memory.rejected",
            "confirmed" if approved else "rejected",
            changes={"status": {"from": before, "to": item.status}},
        )
        if approved and self._index is not None and await self._memory_on():
            # Indexed now; a failure is logged and the nightly consolidation retries. A point
            # whose confirmation rolls back is harmless: every hit is re-checked in Postgres.
            await self._index_now([item])
        await self._items.refresh(item)
        return item

    # ---------------------------------------------------------------- read

    async def get(self, memory_id: uuid.UUID) -> MemoryRead:
        return MemoryRead.model_validate(await self._require(memory_id))

    async def list(
        self,
        *,
        status: MemoryStatus | None = None,
        scope: MemoryScope | None = None,
        scope_id: uuid.UUID | None = None,
        needs_review: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> MemoryPage:
        rows, next_cursor = await self._items.search(
            status=status.value if status else None,
            scope=scope.value if scope else None,
            scope_id=scope_id,
            needs_review=needs_review,
            cursor=cursor,
            limit=limit,
        )
        return MemoryPage(
            items=[MemoryRead.model_validate(r) for r in rows], next_cursor=next_cursor
        )

    async def for_party(self, party_id: uuid.UUID) -> builtins.list[MemoryRead]:
        """Parties screen: confirmed facts and the ones awaiting confirmation."""
        if await self._parties.get_live(party_id) is None:
            raise NotFoundError(copy.MEMORY["scope_unknown"].format(scope="party"))
        rows = await self._items.for_scope(
            MemoryScope.PARTY.value,
            party_id,
            statuses=[MemoryStatus.PROPOSED.value, MemoryStatus.CONFIRMED.value],
        )
        return [MemoryRead.model_validate(r) for r in rows]

    async def retrieve(
        self, query: str, scopes: Sequence[ScopeKey] | None, *, limit: int = MAX_RETRIEVED
    ) -> builtins.list[MemoryRead]:
        """Confirmed memories relevant to `query`, in these scopes (None: any scope). Never a
        proposed, rejected or expired one: every candidate is re-checked in Postgres."""
        if scopes is not None and not scopes:
            return []
        now = clock.now()
        rows: builtins.list[MemoryItem] = []
        if self._index is not None and query.strip():
            try:
                ids = await self._index.search(
                    self._ctx,
                    query,
                    scope_refs=(
                        sorted({scope_ref(*s) for s in scopes}) if scopes is not None else None
                    ),
                    limit=limit,
                )
                found = {
                    r.id: r for r in await self._items.confirmed_by_ids(ids, now=now, scopes=scopes)
                }
                rows = [found[i] for i in ids if i in found]
            except Exception as exc:  # noqa: BLE001 - retrieval degrades to Postgres only
                log.warning("memory_vector_search_failed", error=type(exc).__name__)
                rows = []
        if not rows:
            rows = await self._items.confirmed_in_scopes(scopes, now=now, limit=limit)
        return [MemoryRead.model_validate(r) for r in rows[:limit]]

    # ---------------------------------------------------------------- consolidate (nightly)

    async def consolidate(self) -> ConsolidationReport:
        now = clock.now()
        report = ConsolidationReport()
        rows = await self._items.live(
            statuses=[MemoryStatus.PROPOSED.value, MemoryStatus.CONFIRMED.value]
        )
        gone: set[uuid.UUID] = set()
        to_unindex: builtins.list[uuid.UUID] = []

        # 1. Expire: confirmed past their validity, proposals nobody decided for 90 days.
        for item in rows:
            stale_confirmed = (
                item.status == MemoryStatus.CONFIRMED.value
                and item.valid_to is not None
                and item.valid_to <= now
            )
            stale_proposal = (
                item.status == MemoryStatus.PROPOSED.value
                and item.created_at <= now - STALE_PROPOSAL_AFTER
            )
            if stale_confirmed or stale_proposal:
                if item.status == MemoryStatus.CONFIRMED.value:
                    to_unindex.append(item.id)
                await self._expire(item, reason="stale")
                gone.add(item.id)
                report.expired += 1

        # 2. Merge duplicates into the oldest confirmed (else oldest proposed) item.
        groups: dict[tuple[str, str], builtins.list[MemoryItem]] = defaultdict(list)
        for item in rows:
            if item.id not in gone:
                groups[_scope_group(item)].append(item)
        for members in groups.values():
            ordered = sorted(
                members,
                key=lambda i: (i.status != MemoryStatus.CONFIRMED.value, i.created_at, i.id),
            )
            for i, keeper in enumerate(ordered):
                if keeper.id in gone:
                    continue
                for other in ordered[i + 1 :]:
                    if other.id in gone or not same_fact(keeper, other):
                        continue
                    keeper.provenance = _merge_provenance(keeper.provenance, other.provenance)
                    keeper.confidence = max(keeper.confidence, other.confidence)
                    keeper.version += 1
                    other.merged_into_id = keeper.id
                    if other.status == MemoryStatus.CONFIRMED.value:
                        to_unindex.append(other.id)
                    await self._expire(other, reason="merged")
                    gone.add(other.id)
                    report.merged += 1

        # 3. Contradictions between confirmed items: flag both, ask a person.
        confirmed = [
            r for r in rows if r.id not in gone and r.status == MemoryStatus.CONFIRMED.value
        ]
        for i, a in enumerate(confirmed):
            for b in confirmed[i + 1 :]:
                if not contradicts(a, b) or b.id in a.conflicts_with_ids:
                    continue
                a.conflicts_with_ids = sorted({*a.conflicts_with_ids, b.id})
                b.conflicts_with_ids = sorted({*b.conflicts_with_ids, a.id})
                a.needs_review = b.needs_review = True
                a.version += 1
                b.version += 1
                await self._events.append(
                    self._ctx,
                    type="memory.contradiction",
                    subject_type=SUBJECT,
                    subject_id=a.id,
                    payload={
                        "memory_ids": [str(a.id), str(b.id)],
                        "line": copy.MEMORY["contradiction"].format(a=a.text, b=b.text)[:500],
                    },
                )
                report.contradictions += 1
        await self._items.flush()

        # 4. Rebuild index entries Postgres says are missing.
        missing = await self._items.unindexed_confirmed(limit=500)
        if self._index is not None and missing:
            await self._index_now(missing)
            report.reindexed = len(missing)
        if self._index is not None and to_unindex:
            try:
                await self._index.delete(self._ctx, to_unindex)
            except Exception as exc:  # noqa: BLE001 - Postgres re-check keeps them unused
                log.warning("memory_unindex_failed", error=type(exc).__name__)
        return report

    async def _expire(self, item: MemoryItem, *, reason: str) -> None:
        before = item.status
        item.status = MemoryStatus.EXPIRED.value
        item.confirmed_at = None
        item.decision_note = reason
        item.indexed_at = None
        item.version += 1
        await self._record(
            item,
            AuditAction.UPDATE,
            "memory.expired",
            "expired",
            changes={"status": {"from": before, "to": item.status}},
        )

    # ---------------------------------------------------------------- helpers

    async def _require(self, memory_id: uuid.UUID, *, lock: bool = False) -> MemoryItem:
        item = await (self._items.get_locked(memory_id) if lock else self._items.get(memory_id))
        if item is None:
            raise NotFoundError(copy.MEMORY["not_found"])
        return item

    async def _memory_on(self) -> bool:
        """Off (ADR 0080): a fact a person confirms is not sent to the embedding model; it stays
        unindexed (`indexed_at` null) until the nightly consolidation runs with the feature on."""
        return self._features is None or await feature_enabled(self._features, AIFeature.MEMORY)

    async def _index_now(self, items: Sequence[MemoryItem]) -> None:
        assert self._index is not None
        try:
            await self._index.upsert(self._ctx, [_entry(i) for i in items])
        except Exception as exc:  # noqa: BLE001 - retried by the next consolidation
            log.warning("memory_reindex_failed", error=type(exc).__name__)
            return
        now = clock.now()
        for item in items:
            item.indexed_at = now
            item.qdrant_point_id = item.id
        await self._items.flush()

    async def _record(
        self,
        item: MemoryItem,
        action: AuditAction,
        event_type: str,
        line_key: str,
        *,
        changes: dict[str, Any] | None = None,
    ) -> None:
        line = copy.MEMORY[line_key].format(text=item.text)[:500]
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=item.id,
            summary=line,
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event_type,
            subject_type=SUBJECT,
            subject_id=item.id,
            payload={
                "scope": item.scope,
                "scope_id": str(item.scope_id) if item.scope_id else None,
                "status": item.status,
                "line": line,
            },
        )


def _entry(item: MemoryItem) -> IndexEntry:
    return IndexEntry(
        id=item.id,
        text=item.text,
        scope=item.scope,
        scope_ref=scope_ref(item.scope, item.scope_id, item.scope_key),
        kind=item.kind,
    )


def _merge_provenance(
    a: builtins.list[dict[str, Any]], b: builtins.list[dict[str, Any]]
) -> builtins.list[dict[str, Any]]:
    seen = {(p.get("kind"), p.get("ref")) for p in a}
    merged = list(a)
    for p in b:
        if (p.get("kind"), p.get("ref")) not in seen:
            merged.append(p)
            seen.add((p.get("kind"), p.get("ref")))
    return merged[:50]


def decimal_confidence(count: int) -> Decimal:
    """Confidence of a learned pattern from how often it repeated (3 -> 0.6, 5+ -> 0.8)."""
    return min(Decimal("0.8"), Decimal("0.3") + Decimal("0.1") * count)
