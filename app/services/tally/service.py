"""The Tally screen (TLY-01): status, the mapping, the sync log and retry, bridge keys
(ADR 0115-0117). Returns schemas; every write is audited and emits an event."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from app.clients.queue.base import TaskQueue
from app.core import bridge_keys, clock, copy
from app.core.constants import AuditAction, TaskQueueName
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.tally_constants import (
    LEDGER_NAME_TOKENS,
    RETRYABLE_STATUSES,
    BridgeKeyState,
    BridgeKeyStatus,
    MasterKind,
    SyncKind,
    SyncSource,
    TallyMatchedBy,
    TallyReviewReason,
    TallyReviewStatus,
    TallySyncStatus,
)
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.tally import (
    TallyBridge,
    TallyBridgeKey,
    TallyMasterReview,
    TallySettings,
    TallySyncItem,
)
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.tally import SyncFilters, TallyRepositories
from app.schemas.pagination import Page
from app.schemas.tally import (
    BridgeKeyCreate,
    BridgeKeyCreated,
    BridgeKeyPage,
    BridgeKeyRead,
    BridgeKeyRotate,
    BridgeRead,
    MappingFields,
    MappingsRead,
    MappingsUpdate,
    MasterName,
    MastersRefreshRead,
    RetryRequest,
    SyncCounts,
    SyncItemRead,
    SyncLogPage,
    TallyMasterNames,
    TallyReviewCandidate,
    TallyReviewRead,
    TallyReviewResolve,
    TallyStatusRead,
)
from app.services.tally.engine import LIVE_INVOICE, TallySyncEngine
from app.services.tally.outcomes import what
from app.services.tally.vouchers import validate_template

SETTINGS_SUBJECT = "tally_settings"
ITEM_SUBJECT = "tally_sync_item"
KEY_SUBJECT = "tally_bridge_key"
_MAPPING_FIELDS = tuple(MappingFields.model_fields)


def key_state(key: TallyBridgeKey, now: datetime) -> BridgeKeyState:
    if key.status == BridgeKeyStatus.REVOKED.value:
        return BridgeKeyState.REVOKED
    if key.expires_at is not None:
        return BridgeKeyState.EXPIRING if key.expires_at > now else BridgeKeyState.EXPIRED
    return BridgeKeyState.ACTIVE


def key_read(key: TallyBridgeKey, now: datetime) -> BridgeKeyRead:
    return BridgeKeyRead(
        id=key.id,
        label=key.label,
        hint=f"eftb_{key.key_id}",
        state=key_state(key, now),
        created_at=key.created_at,
        created_by=key.created_by,
        expires_at=key.expires_at,
        revoked_at=key.revoked_at,
        last_used_at=key.last_used_at,
        last_used_ip=key.last_used_ip,
        bridge_id=key.bridge_id,
        replaced_by_id=key.replaced_by_id,
    )


def item_read(item: TallySyncItem) -> SyncItemRead:
    detail = item.error_detail or {}
    lines = detail.get("line_errors")
    sent = (item.payload or {}).get("item")
    return SyncItemRead(
        id=item.id,
        kind=SyncKind(item.kind),
        kind_label=copy.TALLY_SYNC_KIND_LABELS[item.kind],
        source_type=item.source_type,
        source_id=item.source_id,
        source_ref=item.source_ref,
        party_id=item.party_id,
        status=TallySyncStatus(item.status),
        status_label=copy.TALLY_SYNC_STATUS_LABELS[item.status],
        attempts=item.attempts,
        generation=item.generation,
        next_attempt_at=item.next_attempt_at
        if item.status == TallySyncStatus.PENDING.value
        else None,
        depends_on_id=item.depends_on_id,
        error_code=item.error_code,
        error_message=item.error_message,
        tally_errors=[str(x) for x in lines] if isinstance(lines, list) else [],
        tally_id=item.tally_id,
        voucher_type=item.voucher_type,
        voucher_number=item.voucher_number,
        voucher_date=item.voucher_date,
        sent=sent if isinstance(sent, dict) else None,
        last_attempt_at=item.last_attempt_at,
        succeeded_at=item.succeeded_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
        can_retry=TallySyncStatus(item.status) in RETRYABLE_STATUSES,
    )


def _mapping_values(settings: TallySettings | None) -> dict[str, Any]:
    if settings is None:
        return MappingFields().model_dump()
    values = {name: getattr(settings, name) for name in _MAPPING_FIELDS}
    values["bank_ledgers"] = {uuid.UUID(k): val for k, val in (settings.bank_ledgers or {}).items()}
    values["party_ledgers"] = {
        uuid.UUID(k): val for k, val in (settings.party_ledgers or {}).items()
    }
    return values


class TallyService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: TallyRepositories,
        audit: AuditRepository,
        events: EventRepository,
        *,
        offline_after_s: int = 300,
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._audit = audit
        self._events = events
        self._offline_after = timedelta(seconds=offline_after_s)
        self._engine = TallySyncEngine(ctx, repos)

    # ============================================================ status

    async def status(self) -> TallyStatusRead:
        now = clock.now()
        settings = await self._r.settings.current()
        bridges = await self._r.bridges.all()
        keys = await self._r.keys.usable_count(now)
        last_seen = max((b.last_seen_at for b in bridges), default=None)
        if not bridges:
            connection = "waiting_for_bridge" if keys else "not_set_up"
        elif last_seen is not None and now - last_seen <= self._offline_after:
            connection = "online"
        else:
            connection = "offline"
        company = settings.company_name if settings else None
        return TallyStatusRead(
            enabled=bool(settings and settings.enabled),
            company=company,
            connection=connection,
            bridges=[self._bridge_read(b, company) for b in bridges],
            last_seen_at=last_seen,
            active_keys=keys,
            counts=SyncCounts(**await self._r.items.counts()),
            last_success_at=await self._r.items.last_success_at(),
            masters_synced_at=settings.masters_synced_at if settings else None,
            missing_mappings=await self._r.items.missing_fields(),
        )

    @staticmethod
    def _bridge_read(bridge: TallyBridge, company: str | None) -> BridgeRead:
        read = BridgeRead.model_validate(bridge)
        if company and bridge.companies:
            read.company_open = company.casefold() in {c.casefold() for c in bridge.companies}
        return read

    # ============================================================ mappings

    async def mappings(self) -> MappingsRead:
        settings = await self._r.settings.current()
        base, _country, tax_label = await self._engine.workspace()
        ledgers = [
            MasterName(name=m.name, parent=m.parent)
            for m in await self._r.masters.names(MasterKind.LEDGER.value)
        ]
        groups = [
            MasterName(name=m.name, parent=m.parent)
            for m in await self._r.masters.names(MasterKind.GROUP.value)
        ]
        types = [
            MasterName(name=m.name, parent=m.parent)
            for m in await self._r.masters.names(MasterKind.VOUCHER_TYPE.value)
        ]
        return MappingsRead(
            **_mapping_values(settings),
            version=settings.version if settings else 0,
            tax_label=tax_label,
            base_currency=base,
            masters_synced_at=settings.masters_synced_at if settings else None,
            tally=TallyMasterNames(
                ledgers=ledgers,
                groups=groups,
                voucher_types=types,
                stock_items_count=await self._r.masters.count(MasterKind.STOCK_ITEM.value),
            ),
            updated_at=settings.updated_at if settings else None,
        )

    async def _validate(self, data: MappingsUpdate) -> None:
        problem = validate_template(data.party_ledger_template)
        if problem:
            raise UnprocessableError(
                copy.TALLY[problem].format(
                    tokens=", ".join(sorted(LEDGER_NAME_TOKENS)), example="{legal_name}"
                ),
                details={"code": problem, "field": "party_ledger_template"},
            )
        if data.enabled and not data.company_name:
            raise UnprocessableError(
                copy.TALLY["company_required"],
                details={"code": "company_required", "field": "company_name"},
            )
        parties = list(data.party_ledgers)
        if parties and await self._r.sources.existing_parties(parties) != set(parties):
            raise UnprocessableError(
                copy.TALLY["party_not_found"],
                details={"code": "party_not_found", "field": "party_ledgers"},
            )
        accounts = list(data.bank_ledgers)
        if accounts and await self._r.sources.existing_bank_accounts(accounts) != set(accounts):
            raise UnprocessableError(
                copy.TALLY["bank_account_not_found"],
                details={"code": "bank_account_not_found", "field": "bank_ledgers"},
            )

    async def update_mappings(self, data: MappingsUpdate, *, expected_version: int) -> MappingsRead:
        await self._validate(data)
        settings = await self._r.settings.current(lock=True)
        before = _mapping_values(settings)
        ensure_version(expected_version, settings.version if settings else 0)
        values = data.model_dump()
        stored = {
            **values,
            "bank_ledgers": {str(k): v for k, v in data.bank_ledgers.items()},
            "party_ledgers": {str(k): v for k, v in data.party_ledgers.items()},
            "currency_mode": data.currency_mode.value,
            "rate_source": data.rate_source.value,
        }
        if settings is None:
            settings = await self._r.settings.add(
                TallySettings(
                    tenant_id=self._ctx.tenant_id,
                    version=1,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                    **stored,
                )
            )
        else:
            for name, value in stored.items():
                setattr(settings, name, value)
            settings.version += 1
            settings.updated_by = self._ctx.actor_id
        await self._r.settings.flush()
        changes = changes_between(
            {k: _jsonable(v) for k, v in before.items()},
            {k: _jsonable(v) for k, v in values.items()},
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SETTINGS_SUBJECT,
            subject_id=settings.id,
            summary=copy.TALLY["mappings_updated"],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="tally.settings_updated",
            subject_type=SETTINGS_SUBJECT,
            subject_id=settings.id,
            payload={"fields": sorted(changes), "enabled": settings.enabled},
        )
        # Items that waited for a mapping or a rate try again with the new one.
        now = clock.now()
        for item in await self._r.items.needing_mapping():
            item.status = TallySyncStatus.PENDING.value
            item.next_attempt_at = now
            item.error_code = None
            item.error_message = None
        if settings.enabled and settings.masters_synced_at is None:
            await self._engine.ensure_export()
        await self._r.settings.refresh(settings)
        return await self.mappings()

    # ============================================================ sync log

    async def sync_log(
        self,
        *,
        status: TallySyncStatus | None = None,
        kind: SyncKind | None = None,
        source_type: SyncSource | None = None,
        source_id: uuid.UUID | None = None,
        cursor: str | None,
        limit: int | None,
    ) -> SyncLogPage:
        filters = SyncFilters(
            status=status.value if status else None,
            kind=kind.value if kind else None,
            source_type=source_type.value if source_type else None,
            source_id=source_id,
        )
        rows, next_cursor = await self._r.items.search(filters, cursor=cursor, limit=limit)
        return SyncLogPage(items=[item_read(i) for i in rows], next_cursor=next_cursor)

    async def get_item(self, item_id: uuid.UUID) -> SyncItemRead:
        item = await self._r.items.get_one(item_id)
        if item is None:
            raise NotFoundError(copy.TALLY["item_not_found"])
        return item_read(item)

    async def retry(self, item_id: uuid.UUID, data: RetryRequest) -> SyncItemRead:
        item = await self._r.items.get_one(item_id, lock=True)
        if item is None:
            raise NotFoundError(copy.TALLY["item_not_found"])
        label = what(SyncKind(item.kind), item.source_ref)
        now = clock.now()
        if data.confirm_in_tally:
            if (
                item.error_code != "in_doubt"
                or item.status != TallySyncStatus.NEEDS_ATTENTION.value
            ):
                raise ConflictError(copy.TALLY["not_in_doubt"], details={"code": "not_in_doubt"})
            item.status = TallySyncStatus.SUCCEEDED.value
            item.succeeded_at = now
            item.error_code = None
            item.error_message = None
            item.updated_by = self._ctx.actor_id
            summary = copy.TALLY["confirmed_in_tally"].format(what=label)
            event = "tally.sync_confirmed"
        else:
            if TallySyncStatus(item.status) not in RETRYABLE_STATUSES:
                raise ConflictError(copy.TALLY["not_retryable"], details={"code": "not_retryable"})
            await self._requeue(item, now)
            # A dependency that failed is retried with it.
            if item.depends_on_id is not None:
                dependency = await self._r.items.get_one(item.depends_on_id, lock=True)
                if (
                    dependency is not None
                    and TallySyncStatus(dependency.status) in RETRYABLE_STATUSES
                ):
                    await self._requeue(dependency, now)
            summary = copy.TALLY["retried"].format(what=label)
            event = "tally.sync_retried"
        await self._r.items.flush()
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=ITEM_SUBJECT,
            subject_id=item.id,
            summary=summary,
            changes={"status": {"to": item.status}, "generation": item.generation},
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=ITEM_SUBJECT,
            subject_id=item.id,
            payload={"kind": item.kind, "ref": item.source_ref},
        )
        await self._r.items.refresh(item)
        return item_read(item)

    async def _requeue(self, item: TallySyncItem, now: datetime) -> None:
        item.status = TallySyncStatus.PENDING.value
        item.attempts = 0
        # The bridge re-sends an item it reported in doubt only for a newer generation.
        item.generation += 1
        item.next_attempt_at = now
        item.error_code = None
        item.error_message = None
        item.error_detail = None
        item.job_id = None
        item.updated_by = self._ctx.actor_id

    async def refresh_masters(self) -> MastersRefreshRead:
        item, created = await self._engine.ensure_export()
        if created:
            await self._audit.record(
                self._ctx,
                action=AuditAction.CREATE,
                subject_type=ITEM_SUBJECT,
                subject_id=item.id,
                summary=copy.TALLY["masters_refresh"],
            )
            await self._events.append(
                self._ctx,
                type="tally.masters_requested",
                subject_type=ITEM_SUBJECT,
                subject_id=item.id,
                payload={},
            )
        return MastersRefreshRead(item=item_read(item), created=created)

    # --- #29 sync now
    async def sync_now(self, queue: TaskQueue) -> tuple[TallyStatusRead, bool]:
        """Queue everything not yet in Tally (TLY-01 "Sync now"). Returns the status and whether the
        work was left to a worker (202) instead of done in the request (200)."""
        settings = await self._r.settings.current(lock=True)  # one click at a time per workspace
        mapping = await self._engine.mapping()
        if mapping is None or settings is None:
            raise ConflictError(copy.TALLY["not_mapped"], details={"code": "tally_not_mapped"})
        now = clock.now()
        sync_from = settings.sync_from
        records = await _candidates(self._r, sync_from)
        queued = len(records) > SYNC_INLINE_LIMIT
        if queued and await self._r.backfill.queued_marker(now, stale_after=SYNC_QUEUED_STALE):
            return await self.status(), True  # a run is already waiting: don't queue another
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SETTINGS_SUBJECT,
            subject_id=settings.id,
            summary=copy.TALLY["sync_requested"].format(count=len(records)),
            changes={"candidates": {"to": len(records)}, "queued": {"to": queued}},
        )
        await self._events.append(
            self._ctx,
            type="tally.sync_requested",
            subject_type=SETTINGS_SUBJECT,
            subject_id=settings.id,
            payload={"candidates": len(records), "queued": queued},
        )
        if queued:
            await self._r.backfill.clear_markers()  # only a stale one can be here
            await self._r.backfill.add_marker(self._ctx.tenant_id, settings.id, now, len(records))
            ctx = self._ctx

            async def start() -> None:
                await queue.enqueue(TALLY_SYNC_TASK, ctx, {}, queue=TaskQueueName.INTEGRATIONS)

            self._r.backfill.after_commit(start)
        else:
            await _reconcile_all(self._engine, self._r, records, sync_from)
        return await self.status(), queued

    # --- end #29

    # --- #675 tally read-back (ADR 0733)
    # ============================================================ read-back reviews

    async def reviews(
        self,
        *,
        status: TallyReviewStatus,
        kind: str | None,
        cursor: str | None,
        limit: int | None,
    ) -> Page[TallyReviewRead]:
        rows, next_cursor = await self._r.reviews.search(
            status=status.value, kind=kind, cursor=cursor, limit=limit
        )
        return Page[TallyReviewRead](items=[review_read(r) for r in rows], next_cursor=next_cursor)

    async def resolve_review(
        self, review_id: uuid.UUID, data: TallyReviewResolve
    ) -> TallyReviewRead:
        review = await self._r.reviews.get_one(review_id, lock=True)
        if review is None:
            raise NotFoundError(copy.TALLY["review_not_found"])
        if review.status != TallyReviewStatus.OPEN.value:
            raise ConflictError(copy.TALLY["review_closed"], details={"code": "review_closed"})
        settings = await self._r.settings.current(lock=True)
        detail: dict[str, Any] = {}
        if data.action == "link":
            detail = await self._link_review(review, data, settings)
            review.status = TallyReviewStatus.LINKED.value
        else:
            review.status = TallyReviewStatus.IGNORED.value
        review.resolved_by = self._ctx.actor_id
        review.resolved_at = clock.now()
        review.updated_by = self._ctx.actor_id
        await self._r.reviews.flush()
        payload = {"review_id": str(review.id), "action": data.action, **detail}
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SETTINGS_SUBJECT,
            subject_id=settings.id if settings else review.id,
            summary=copy.TALLY["review_resolved"].format(
                name=review.tally_name, action=data.action
            ),
            changes={"review": {"to": review.status}, **{k: {"to": v} for k, v in detail.items()}},
        )
        await self._events.append(
            self._ctx,
            type="tally.review_resolved",
            subject_type=SETTINGS_SUBJECT,
            subject_id=settings.id if settings else review.id,
            payload=payload,
        )
        await self._r.reviews.refresh(review)
        return review_read(review)

    async def _link_review(
        self, review: TallyMasterReview, data: TallyReviewResolve, settings: TallySettings | None
    ) -> dict[str, Any]:
        ledger = review.kind == MasterKind.LEDGER.value
        if review.reason == TallyReviewReason.MISSING.value:
            return await self._repoint(review, data, settings, ledger=ledger)
        # An ambiguous name: the person says which record it belongs to.
        name = review.tally_name
        master = await self._r.master_store.by_name(review.kind, name)
        if ledger:
            if data.party_id is None:
                raise self._target_required()
            if await self._r.readback.live_party(data.party_id) is None:
                raise UnprocessableError(
                    copy.TALLY["party_not_found"],
                    details={"code": "party_not_found", "field": "party_id"},
                )
            overrides = (settings.party_ledgers if settings else None) or {}
            if (
                await self._r.links.for_party(data.party_id) is not None
                or str(data.party_id) in overrides
            ):
                raise ConflictError(
                    copy.TALLY["party_already_linked"], details={"code": "party_already_linked"}
                )
            if master is None:
                raise self._name_unknown()
            await self._r.links.add_if_absent(
                tenant_id=self._ctx.tenant_id,
                party_id=data.party_id,
                ledger_name=name,
                tally_guid=master.guid or review.tally_guid,
            )
            review.party_id = data.party_id
            return {"party_id": str(data.party_id)}
        if data.product_id is None:
            raise self._target_required()
        if await self._r.readback.live_product(data.product_id) is None:
            raise UnprocessableError(
                copy.TALLY["product_not_found"],
                details={"code": "product_not_found", "field": "product_id"},
            )
        if await self._r.stock_links.for_product(data.product_id) is not None:
            raise ConflictError(
                copy.TALLY["product_already_linked"], details={"code": "product_already_linked"}
            )
        if master is None:
            raise self._name_unknown()
        await self._r.stock_links.add_if_absent(
            tenant_id=self._ctx.tenant_id,
            product_id=data.product_id,
            stock_item_name=name,
            tally_guid=master.guid or review.tally_guid,
            matched_by=TallyMatchedBy.PERSON.value,
        )
        review.product_id = data.product_id
        return {"product_id": str(data.product_id)}

    async def _repoint(
        self,
        review: TallyMasterReview,
        data: TallyReviewResolve,
        settings: TallySettings | None,
        *,
        ledger: bool,
    ) -> dict[str, Any]:
        """A linked name vanished: the person names where it went (a name of the latest export)."""
        if data.tally_name is None:
            raise self._target_required()
        master = await self._r.master_store.by_name(review.kind, data.tally_name)
        if master is None:
            raise self._name_unknown()
        if ledger and review.party_id is not None:
            overrides = (settings.party_ledgers if settings else None) or {}
            other = await self._r.links.other_with_name(master.name, except_party=review.party_id)
            held = any(v == master.name and k != str(review.party_id) for k, v in overrides.items())
            if other is not None or held:
                raise ConflictError(
                    copy.TALLY["ledger_already_linked"],
                    details={"code": "ledger_already_linked"},
                )
            link = await self._r.links.for_party(review.party_id, lock=True)
            if link is None:
                await self._r.links.add_if_absent(
                    tenant_id=self._ctx.tenant_id,
                    party_id=review.party_id,
                    ledger_name=master.name,
                    tally_guid=master.guid,
                )
            else:
                old = link.ledger_name
                link.ledger_name = master.name
                link.tally_guid = master.guid
                overrides = dict((settings.party_ledgers if settings else None) or {})
                if settings is not None and overrides.get(str(review.party_id)) == old:
                    overrides[str(review.party_id)] = master.name
                    settings.party_ledgers = overrides
                    settings.version += 1
            return {"party_id": str(review.party_id), "tally_name": master.name}
        if review.product_id is not None:
            if (
                await self._r.stock_links.other_with_name(
                    master.name, except_product=review.product_id
                )
                is not None
            ):
                raise ConflictError(
                    copy.TALLY["stock_item_already_linked"],
                    details={"code": "stock_item_already_linked"},
                )
            stock = await self._r.stock_links.for_product(review.product_id, lock=True)
            if stock is None:
                await self._r.stock_links.add_if_absent(
                    tenant_id=self._ctx.tenant_id,
                    product_id=review.product_id,
                    stock_item_name=master.name,
                    tally_guid=master.guid,
                    matched_by=TallyMatchedBy.PERSON.value,
                )
            else:
                stock.stock_item_name = master.name
                stock.tally_guid = master.guid
                stock.matched_by = TallyMatchedBy.PERSON.value
        return {
            "product_id": str(review.product_id) if review.product_id else None,
            "tally_name": master.name,
        }

    @staticmethod
    def _target_required() -> UnprocessableError:
        return UnprocessableError(
            copy.TALLY["resolve_target_required"], details={"code": "resolve_target_required"}
        )

    @staticmethod
    def _name_unknown() -> UnprocessableError:
        return UnprocessableError(
            copy.TALLY["tally_name_unknown"],
            details={"code": "tally_name_unknown", "field": "tally_name"},
        )

    # --- end #675

    # ============================================================ bridge keys

    async def list_keys(self, *, cursor: str | None, limit: int | None) -> BridgeKeyPage:
        now = clock.now()
        rows, next_cursor = await self._r.keys.search(cursor=cursor, limit=limit)
        return BridgeKeyPage(items=[key_read(k, now) for k in rows], next_cursor=next_cursor)

    async def _new_key(self, label: str) -> tuple[TallyBridgeKey, str]:
        new = bridge_keys.generate()
        key = await self._r.keys.add(
            TallyBridgeKey(
                tenant_id=self._ctx.tenant_id,
                key_id=new.key_id,
                secret_hash=new.secret_hash,
                label=label,
                status=BridgeKeyStatus.ACTIVE.value,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._r.keys.refresh(key)
        return key, new.token

    async def create_key(self, data: BridgeKeyCreate) -> BridgeKeyCreated:
        key, token = await self._new_key(data.label)
        hint = f"eftb_{key.key_id}"
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=KEY_SUBJECT,
            subject_id=key.id,
            summary=copy.TALLY["key_created"].format(hint=hint),
            changes={"label": {"to": key.label}},
        )
        await self._events.append(
            self._ctx,
            type="tally.key_created",
            subject_type=KEY_SUBJECT,
            subject_id=key.id,
            payload={"hint": hint, "label": key.label},
        )
        return BridgeKeyCreated(**key_read(key, clock.now()).model_dump(), token=token)

    async def _usable(self, key_id: uuid.UUID) -> TallyBridgeKey:
        key = await self._r.keys.get_one(key_id, lock=True)
        if key is None:
            raise NotFoundError(copy.TALLY["key_not_found"])
        state = key_state(key, clock.now())
        if state is BridgeKeyState.REVOKED:
            raise ConflictError(copy.TALLY["key_revoked"], details={"code": "key_revoked"})
        if state is BridgeKeyState.EXPIRED:
            raise ConflictError(copy.TALLY["key_expired"], details={"code": "key_expired"})
        return key

    async def rotate_key(self, key_id: uuid.UUID, data: BridgeKeyRotate) -> BridgeKeyCreated:
        """A new key now; the old one keeps working for the overlap (never longer than it had
        left), so the bridge can be switched over without missing a poll."""
        old = await self._usable(key_id)
        now = clock.now()
        until = now + timedelta(hours=data.overlap_hours)
        if old.expires_at is not None:
            until = min(until, old.expires_at)
        new, token = await self._new_key(data.label or old.label)
        old.expires_at = until
        old.replaced_by_id = new.id
        old.updated_by = self._ctx.actor_id
        await self._r.keys.flush()
        hint = f"eftb_{old.key_id}"
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=KEY_SUBJECT,
            subject_id=old.id,
            summary=copy.TALLY["key_rotated"].format(hint=hint, until=until.isoformat()),
            changes={
                "expires_at": {"to": until.isoformat()},
                "replaced_by": {"to": f"eftb_{new.key_id}"},
            },
        )
        await self._events.append(
            self._ctx,
            type="tally.key_rotated",
            subject_type=KEY_SUBJECT,
            subject_id=old.id,
            payload={"hint": hint, "replaced_by": str(new.id), "expires_at": until.isoformat()},
        )
        return BridgeKeyCreated(**key_read(new, now).model_dump(), token=token)

    async def revoke_key(self, key_id: uuid.UUID) -> BridgeKeyRead:
        key = await self._r.keys.get_one(key_id, lock=True)
        if key is None:
            raise NotFoundError(copy.TALLY["key_not_found"])
        if key.status == BridgeKeyStatus.REVOKED.value:
            raise ConflictError(copy.TALLY["key_revoked"], details={"code": "key_revoked"})
        now = clock.now()
        key.status = BridgeKeyStatus.REVOKED.value
        key.revoked_at = now
        key.revoked_by = self._ctx.actor_id
        key.updated_by = self._ctx.actor_id
        await self._r.keys.flush()
        hint = f"eftb_{key.key_id}"
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=KEY_SUBJECT,
            subject_id=key.id,
            summary=copy.TALLY["key_revoked_summary"].format(hint=hint),
            changes={"status": {"from": "active", "to": "revoked"}},
        )
        await self._events.append(
            self._ctx,
            type="tally.key_revoked",
            subject_type=KEY_SUBJECT,
            subject_id=key.id,
            payload={"hint": hint},
        )
        return key_read(key, now)


# --- #675 tally read-back (ADR 0733)
def review_read(row: TallyMasterReview) -> TallyReviewRead:
    return TallyReviewRead(
        id=row.id,
        kind="ledger" if row.kind == MasterKind.LEDGER.value else "stock_item",
        reason=TallyReviewReason(row.reason),
        tally_name=row.tally_name,
        tally_parent=row.tally_parent,
        candidates=[TallyReviewCandidate(id=c["id"], name=c["name"]) for c in row.candidates or []],
        party_id=row.party_id,
        product_id=row.product_id,
        status=TallyReviewStatus(row.status),
        resolved_by=row.resolved_by,
        resolved_at=row.resolved_at,
        created_at=row.created_at,
    )


# --- end #675


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "value"):
        return value.value
    return value


# --- #29 sync now
TALLY_SYNC_TASK = "eximflow.tally.sync_now"
# More candidate records than this are queued for a worker; fewer run in the request.
SYNC_INLINE_LIMIT = 500
# A queued run that never finished (the worker died, or the enqueue failed after the commit and
# left the marker behind) stops blocking a new one after this long; runs are idempotent.
SYNC_QUEUED_STALE = timedelta(minutes=30)
SYNC_BATCH = 200


async def _candidates(
    repos: TallyRepositories, sync_from: date | None
) -> list[tuple[str, uuid.UUID]]:
    """Finalised records with no sync item yet, in the order the bridge needs them: invoices,
    then notes, then payments (each oldest first)."""
    found = repos.backfill
    return [
        *(
            ("invoice", i)
            for i in await found.invoice_ids(statuses=LIVE_INVOICE, sync_from=sync_from)
        ),
        *(("invoice_note", i) for i in await found.note_ids(sync_from=sync_from)),
        *(("payment", i) for i in await found.payment_ids(sync_from=sync_from)),
        # --- #654 purchase vouchers: bills before the payments against them
        *(
            (SyncSource.VENDOR_BILL.value, i)
            for i in await repos.purchase.bill_ids(sync_from=sync_from)
        ),
        *(
            (SyncSource.OUTGOING_PAYMENT.value, i)
            for i in await repos.purchase.payment_ids(sync_from=sync_from)
        ),
        # --- end #654
    ]


async def _reconcile_all(
    engine: TallySyncEngine,
    repos: TallyRepositories,
    records: list[tuple[str, uuid.UUID]],
    sync_from: date | None,
) -> None:
    for source_type, source_id in records:
        match source_type:
            case "invoice":
                await engine.reconcile_invoice(source_id, sync_from)
            case "invoice_note":
                await engine.reconcile_note(source_id, sync_from)
            # --- #654 purchase vouchers
            case SyncSource.VENDOR_BILL.value | SyncSource.OUTGOING_PAYMENT.value:
                await engine.reconcile(source_type, source_id)
            # --- end #654
            case _:
                await engine.reconcile_payment(source_id, sync_from)
    # The customers' ledgers go first, as a new customer's own event would have queued them.
    for party_id in await repos.backfill.parties_with_pending_vouchers():
        await engine.reconcile_party(party_id, needed=True)


async def run_sync_backfill(ctx: TenantContext, sessions: SessionMaker) -> int:
    """The queued run (worker): the same records `sync_now` would run inline, in batches of one
    transaction each, then the marker is settled. Idempotent: records that got an item are not
    candidates any more. Returns how many records it ran."""
    async with tenant_session(ctx, sessions) as session:
        repos = TallyRepositories.on(session)
        engine = TallySyncEngine(ctx, repos)
        mapping = await engine.mapping()
        records = [] if mapping is None else await _candidates(repos, mapping.settings.sync_from)
        sync_from = mapping.settings.sync_from if mapping else None
    for start in range(0, len(records), SYNC_BATCH):
        async with tenant_session(ctx, sessions) as session:
            batch_repos = TallyRepositories.on(session)
            await _reconcile_all(
                TallySyncEngine(ctx, batch_repos),
                batch_repos,
                records[start : start + SYNC_BATCH],
                sync_from,
            )
    async with tenant_session(ctx, sessions) as session:
        await TallyRepositories.on(session).backfill.clear_markers()
    return len(records)


# --- end #29
