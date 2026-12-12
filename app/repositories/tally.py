"""Tally sync storage (ADR 0115-0118). Tenant-scoped like every repository: RLS filters each query;
the one cross-tenant read is the key lookup, through a SECURITY DEFINER function that returns a
tenant id only."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, delete, exists, func, select, text, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.buying_constants import VendorBillStatus
from app.core.constants import TimerStatus
from app.core.integration_constants import ImportedSubject
from app.core.money_constants import OutgoingPaymentStatus
from app.core.payment_constants import InvoiceKind, InvoiceNoteStatus
from app.core.tally_constants import (
    BridgeKeyStatus,
    JobStatus,
    SyncKind,
    SyncSource,
    TallySyncStatus,
    purchase_key,
)
from app.db.after_commit import after_commit
from app.models.buying import VendorBill
from app.models.company import CompanyBankAccount, CompanyRegistration
from app.models.imports import ImportedRecord
from app.models.money import OutgoingPayment
from app.models.orders import PurchaseOrder
from app.models.outbox import Timer
from app.models.party import Contact, Party, PartyAddress
from app.models.payments import (
    FxRateRecord,
    Invoice,
    InvoiceNote,
    PaymentAllocation,
    PaymentReceived,
)
from app.models.product import Product
from app.models.reference import Country
from app.models.tally import (
    TallyBridge,
    TallyBridgeKey,
    TallyJob,
    TallyMaster,
    TallyMasterReview,
    TallyPartyLedger,
    TallySettings,
    TallyStockItemLink,
    TallySyncItem,
)
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository

# Lease order: masters and ledgers first (vouchers name them), the sales voucher before what
# adjusts its bill; cancellations first (#654: a re-approved voucher waits for its cancellation).
_PRIORITY = case(
    # --- #654 purchase vouchers: a cancellation another item waits on (a re-approved bill or
    # invoice reuses the voucher number) goes first, so waiting items can never starve it.
    (TallySyncItem.kind == SyncKind.CANCEL_VOUCHER.value, 0),
    # --- end #654
    (TallySyncItem.kind == SyncKind.EXPORT_MASTERS.value, 0),
    (TallySyncItem.kind == SyncKind.LEDGER.value, 0),
    (TallySyncItem.kind == SyncKind.SALES_VOUCHER.value, 1),
    # --- #654 purchase vouchers: a bill before the payments against it
    (TallySyncItem.kind == SyncKind.PURCHASE_VOUCHER.value, 1),
    (TallySyncItem.kind == SyncKind.PAYMENT_VOUCHER.value, 4),
    # --- end #654
    (TallySyncItem.kind == SyncKind.DEBIT_NOTE_VOUCHER.value, 2),
    (TallySyncItem.kind == SyncKind.CREDIT_NOTE_VOUCHER.value, 3),
    (TallySyncItem.kind == SyncKind.RECEIPT_VOUCHER.value, 4),
    else_=5,
)


class TallyBridgeKeyRepository(BaseRepository[TallyBridgeKey]):
    model = TallyBridgeKey

    async def tenant_for_key(self, key_id: str) -> uuid.UUID | None:
        """Cross-tenant lookup (SECURITY DEFINER): the workspace of a usable key, nothing else."""
        row = await self.db.execute(
            text("SELECT tenant_for_tally_bridge_key(:key_id)"), {"key_id": key_id}
        )
        value = row.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None

    async def by_key_id(self, key_id: str) -> TallyBridgeKey | None:
        stmt = select(TallyBridgeKey).where(TallyBridgeKey.key_id == key_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_one(self, key_id: uuid.UUID, *, lock: bool = False) -> TallyBridgeKey | None:
        stmt = select(TallyBridgeKey).where(TallyBridgeKey.id == key_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[TallyBridgeKey], str | None]:
        return await self.page(
            select(TallyBridgeKey),
            sort=[TallyBridgeKey.created_at, TallyBridgeKey.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def usable_count(self, now: datetime) -> int:
        stmt = select(func.count()).where(
            TallyBridgeKey.status == BridgeKeyStatus.ACTIVE.value,
            (TallyBridgeKey.expires_at.is_(None)) | (TallyBridgeKey.expires_at > now),
        )
        return int((await self.db.execute(stmt)).scalar_one())

    async def touch(self, key: TallyBridgeKey, *, now: datetime, ip: str | None) -> None:
        """Last seen, at most once a minute per key (a poll every few seconds needn't write)."""
        recent = key.last_used_at is not None and now - key.last_used_at < timedelta(seconds=60)
        if recent and key.last_used_ip == ip:
            return
        await self.db.execute(
            update(TallyBridgeKey)
            .where(TallyBridgeKey.id == key.id)
            .values(last_used_at=now, last_used_ip=ip)
            .execution_options(synchronize_session=False)
        )


class TallyBridgeRepository(BaseRepository[TallyBridge]):
    model = TallyBridge

    async def by_machine(self, machine_name: str, *, lock: bool = False) -> TallyBridge | None:
        stmt = select(TallyBridge).where(TallyBridge.machine_name == machine_name)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def all(self) -> builtins.list[TallyBridge]:
        stmt = select(TallyBridge).order_by(TallyBridge.last_seen_at.desc(), TallyBridge.id)
        return list((await self.db.execute(stmt)).scalars())

    async def seen(self, bridge_id: uuid.UUID, *, now: datetime, ip: str | None) -> None:
        await self.db.execute(
            update(TallyBridge)
            .where(TallyBridge.id == bridge_id, TallyBridge.last_seen_at < now)
            .values(last_seen_at=now, last_ip=ip)
            .execution_options(synchronize_session=False)
        )


class TallySettingsRepository(BaseRepository[TallySettings]):
    model = TallySettings

    async def current(self, *, lock: bool = False) -> TallySettings | None:
        stmt = select(TallySettings)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class TallyMasterRepository(BaseRepository[TallyMaster]):
    model = TallyMaster

    async def names(self, kind: str) -> builtins.list[TallyMaster]:
        stmt = select(TallyMaster).where(TallyMaster.kind == kind).order_by(TallyMaster.name)
        return list((await self.db.execute(stmt)).scalars())

    async def exists(self, kind: str, name: str) -> bool:
        stmt = select(TallyMaster.id).where(
            TallyMaster.kind == kind, func.lower(TallyMaster.name) == name.lower()
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def count(self, kind: str) -> int:
        stmt = select(func.count()).where(TallyMaster.kind == kind)
        return int((await self.db.execute(stmt)).scalar_one())

    async def replace(
        self,
        *,
        tenant_id: uuid.UUID,
        kind: str,
        rows: Sequence[tuple[str, str | None]],
        now: datetime,
    ) -> None:
        """The names Tally sent replace the previous export of that kind (a cache, not records)."""
        await self.db.execute(delete(TallyMaster).where(TallyMaster.kind == kind))
        if rows:
            await self.db.execute(
                insert(TallyMaster)
                .values(
                    [
                        {
                            "id": uuid.uuid4(),
                            "tenant_id": tenant_id,
                            "kind": kind,
                            "name": name,
                            "parent": parent,
                            "synced_at": now,
                        }
                        for name, parent in rows
                    ]
                )
                .on_conflict_do_nothing()
            )


class TallyPartyLedgerRepository(BaseRepository[TallyPartyLedger]):
    model = TallyPartyLedger

    async def for_party(
        self, party_id: uuid.UUID, *, lock: bool = False
    ) -> TallyPartyLedger | None:
        stmt = select(TallyPartyLedger).where(TallyPartyLedger.party_id == party_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def upsert(
        self,
        *,
        tenant_id: uuid.UUID,
        party_id: uuid.UUID,
        ledger_name: str,
        created_by_sync: bool,
        synced_version: int,
    ) -> None:
        stmt = insert(TallyPartyLedger).values(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            party_id=party_id,
            ledger_name=ledger_name,
            created_by_sync=created_by_sync,
            synced_version=synced_version,
        )
        await self.db.execute(
            stmt.on_conflict_do_update(
                index_elements=["tenant_id", "party_id"],
                set_={
                    "ledger_name": stmt.excluded.ledger_name,
                    "created_by_sync": stmt.excluded.created_by_sync,
                    "synced_version": func.greatest(
                        TallyPartyLedger.synced_version, stmt.excluded.synced_version
                    ),
                    "updated_at": func.now(),
                },
            )
        )


class TallyJobRepository(BaseRepository[TallyJob]):
    model = TallyJob

    async def get_one(self, job_id: uuid.UUID, *, lock: bool = False) -> TallyJob | None:
        stmt = select(TallyJob).where(TallyJob.id == job_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def expired(self, now: datetime, *, limit: int = 100) -> builtins.list[TallyJob]:
        stmt = (
            select(TallyJob)
            .where(TallyJob.status == JobStatus.LEASED.value, TallyJob.lease_expires_at <= now)
            .order_by(TallyJob.lease_expires_at, TallyJob.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(stmt)).scalars())


@dataclass(frozen=True)
class SyncFilters:
    status: str | None = None
    kind: str | None = None
    source_type: str | None = None
    source_id: uuid.UUID | None = None


class TallySyncItemRepository(BaseRepository[TallySyncItem]):
    model = TallySyncItem

    async def get_one(self, item_id: uuid.UUID, *, lock: bool = False) -> TallySyncItem | None:
        stmt = select(TallySyncItem).where(TallySyncItem.id == item_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_key(self, key: str, *, lock: bool = False) -> TallySyncItem | None:
        stmt = select(TallySyncItem).where(TallySyncItem.idempotency_key == key)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def ensure(self, values: dict[str, Any]) -> tuple[TallySyncItem, bool]:
        """Insert once per idempotency key; (item, created)."""
        stmt = (
            insert(TallySyncItem)
            .values(id=uuid.uuid4(), **values)
            .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
            .returning(TallySyncItem.id)
        )
        new_id = (await self.db.execute(stmt)).scalar_one_or_none()
        if new_id is None:
            existing = await self.by_key(str(values["idempotency_key"]), lock=True)
            assert existing is not None
            return existing, False
        item = await self.db.get(TallySyncItem, new_id)
        assert item is not None
        return item, True

    async def claim_candidates(
        self, now: datetime, *, limit: int, kinds: Sequence[str] | None = None
    ) -> builtins.list[TallySyncItem]:
        """Due pending items, locked for this lease; other bridges skip them."""
        stmt = (
            select(TallySyncItem)
            .where(
                TallySyncItem.status == TallySyncStatus.PENDING.value,
                TallySyncItem.next_attempt_at <= now,
                TallySyncItem.kind.in_(list(kinds)) if kinds is not None else true(),
            )
            .order_by(_PRIORITY, TallySyncItem.created_at, TallySyncItem.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def for_job(
        self, job_id: uuid.UUID, *, lock: bool = False
    ) -> builtins.list[TallySyncItem]:
        stmt = (
            select(TallySyncItem)
            .where(TallySyncItem.job_id == job_id)
            .order_by(_PRIORITY, TallySyncItem.created_at, TallySyncItem.id)
        )
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.db.execute(stmt)).scalars())

    async def for_source(
        self, source_type: str, source_id: uuid.UUID, *, kind: str | None = None, lock: bool = False
    ) -> builtins.list[TallySyncItem]:
        stmt = select(TallySyncItem).where(
            TallySyncItem.source_type == source_type, TallySyncItem.source_id == source_id
        )
        if kind is not None:
            stmt = stmt.where(TallySyncItem.kind == kind)
        stmt = stmt.order_by(TallySyncItem.created_at, TallySyncItem.id)
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.db.execute(stmt)).scalars())

    async def latest_ledger(self, party_id: uuid.UUID) -> TallySyncItem | None:
        """The party's newest ledger item that isn't replaced."""
        stmt = (
            select(TallySyncItem)
            .where(
                TallySyncItem.kind == SyncKind.LEDGER.value,
                TallySyncItem.source_id == party_id,
                TallySyncItem.status != TallySyncStatus.SUPERSEDED.value,
            )
            .order_by(TallySyncItem.revision.desc(), TallySyncItem.created_at.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def supersede_ledgers(self, party_id: uuid.UUID, *, below: int) -> int:
        """Older ledger revisions of a party that no bridge has yet are replaced."""
        stmt = (
            update(TallySyncItem)
            .where(
                TallySyncItem.kind == SyncKind.LEDGER.value,
                TallySyncItem.source_id == party_id,
                TallySyncItem.revision < below,
                TallySyncItem.status.in_(
                    [
                        TallySyncStatus.PENDING.value,
                        TallySyncStatus.FAILED.value,
                        TallySyncStatus.NEEDS_ATTENTION.value,
                    ]
                ),
            )
            .values(status=TallySyncStatus.SUPERSEDED.value, updated_at=func.now())
            .returning(TallySyncItem.id)
            .execution_options(synchronize_session=False)
        )
        return len((await self.db.execute(stmt)).all())

    async def open_export(self) -> TallySyncItem | None:
        stmt = (
            select(TallySyncItem)
            .where(
                TallySyncItem.kind == SyncKind.EXPORT_MASTERS.value,
                TallySyncItem.status.in_(
                    [TallySyncStatus.PENDING.value, TallySyncStatus.LEASED.value]
                ),
            )
            .order_by(TallySyncItem.created_at)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def waiting_on(self, item_ids: Sequence[uuid.UUID]) -> builtins.list[TallySyncItem]:
        """Pending items whose dependency is one of these."""
        if not item_ids:
            return []
        stmt = select(TallySyncItem).where(
            TallySyncItem.depends_on_id.in_(list(item_ids)),
            TallySyncItem.status.in_(
                [TallySyncStatus.PENDING.value, TallySyncStatus.NEEDS_ATTENTION.value]
            ),
        )
        return list((await self.db.execute(stmt)).scalars())

    async def needing_mapping(self) -> builtins.list[TallySyncItem]:
        stmt = select(TallySyncItem).where(
            TallySyncItem.status == TallySyncStatus.NEEDS_ATTENTION.value,
            TallySyncItem.error_code.in_(["mapping_missing", "rate_missing"]),
        )
        return list((await self.db.execute(stmt)).scalars())

    async def missing_fields(self) -> builtins.list[str]:
        """Readable messages of items waiting for a mapping (distinct)."""
        stmt = (
            select(TallySyncItem.error_message)
            .where(
                TallySyncItem.status == TallySyncStatus.NEEDS_ATTENTION.value,
                TallySyncItem.error_code == "mapping_missing",
            )
            .distinct()
            .limit(20)
        )
        return [m for m in (await self.db.execute(stmt)).scalars() if m]

    async def counts(self) -> dict[str, int]:
        stmt = select(TallySyncItem.status, func.count()).group_by(TallySyncItem.status)
        return {str(s): int(n) for s, n in (await self.db.execute(stmt)).all()}

    async def last_success_at(self) -> datetime | None:
        stmt = select(func.max(TallySyncItem.succeeded_at))
        value = (await self.db.execute(stmt)).scalar_one_or_none()
        return value if isinstance(value, datetime) else None

    async def has_pending(self, now: datetime) -> bool:
        stmt = select(TallySyncItem.id).where(
            TallySyncItem.status == TallySyncStatus.PENDING.value,
            TallySyncItem.next_attempt_at <= now,
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def search(
        self, f: SyncFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[TallySyncItem], str | None]:
        stmt = select(TallySyncItem)
        if f.status:
            stmt = stmt.where(TallySyncItem.status == f.status)
        if f.kind:
            stmt = stmt.where(TallySyncItem.kind == f.kind)
        if f.source_type:
            stmt = stmt.where(TallySyncItem.source_type == f.source_type)
        if f.source_id:
            stmt = stmt.where(TallySyncItem.source_id == f.source_id)
        return await self.page(
            stmt,
            sort=[TallySyncItem.created_at, TallySyncItem.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


# ================================================================ what vouchers are built from


@dataclass(frozen=True)
class PartyRow:
    party: Party
    address: PartyAddress | None
    email: str | None
    country_name: str | None


class TallySourceRepository:
    """Reads the records vouchers are built from (invoices, notes, payments, parties, rates)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def tenant(self, tenant_id: uuid.UUID) -> Tenant | None:
        return await self.db.get(Tenant, tenant_id)

    async def party(self, party_id: uuid.UUID) -> PartyRow | None:
        party = await self.db.get(Party, party_id)
        if party is None:
            return None
        address = (
            await self.db.execute(
                select(PartyAddress)
                .where(PartyAddress.party_id == party_id, PartyAddress.archived_at.is_(None))
                .order_by(
                    PartyAddress.is_default.desc(),
                    (PartyAddress.kind == "billing").desc(),
                    PartyAddress.created_at,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        email = (
            await self.db.execute(
                select(Contact.email)
                .where(
                    Contact.party_id == party_id,
                    Contact.archived_at.is_(None),
                    Contact.email.is_not(None),
                )
                .order_by(Contact.is_primary.desc(), Contact.created_at)
                .limit(1)
            )
        ).scalar_one_or_none()
        name = (
            await self.db.execute(select(Country.name).where(Country.iso2 == party.country))
        ).scalar_one_or_none()
        return PartyRow(party, address, email, name)

    async def existing_parties(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        stmt = select(Party.id).where(Party.id.in_(list(ids)))
        return set((await self.db.execute(stmt)).scalars())

    async def existing_bank_accounts(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        stmt = select(CompanyBankAccount.id).where(CompanyBankAccount.id.in_(list(ids)))
        return set((await self.db.execute(stmt)).scalars())

    async def invoice(self, invoice_id: uuid.UUID) -> Invoice | None:
        return await self.db.get(Invoice, invoice_id)

    async def note(self, note_id: uuid.UUID) -> InvoiceNote | None:
        return await self.db.get(InvoiceNote, note_id)

    async def payment(self, payment_id: uuid.UUID) -> PaymentReceived | None:
        return await self.db.get(PaymentReceived, payment_id)

    async def allocation(self, allocation_id: uuid.UUID) -> PaymentAllocation | None:
        return await self.db.get(PaymentAllocation, allocation_id)

    async def allocations_of_payment(
        self, payment_id: uuid.UUID
    ) -> builtins.list[PaymentAllocation]:
        """Every allocation, live and reversed, oldest first."""
        stmt = (
            select(PaymentAllocation)
            .where(PaymentAllocation.payment_id == payment_id)
            .order_by(PaymentAllocation.created_at, PaymentAllocation.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def allocations_of_invoice(
        self, invoice_id: uuid.UUID
    ) -> builtins.list[PaymentAllocation]:
        stmt = (
            select(PaymentAllocation)
            .where(PaymentAllocation.invoice_id == invoice_id)
            .order_by(PaymentAllocation.created_at, PaymentAllocation.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def issued_notes(self, invoice_id: uuid.UUID) -> builtins.list[InvoiceNote]:
        stmt = (
            select(InvoiceNote)
            .where(
                InvoiceNote.invoice_id == invoice_id,
                InvoiceNote.status == InvoiceNoteStatus.ISSUED.value,
            )
            .order_by(InvoiceNote.created_at, InvoiceNote.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def rates(
        self, currencies: Sequence[str], *, on: date, max_age_days: int
    ) -> builtins.list[FxRateRecord]:
        stmt = select(FxRateRecord).where(
            FxRateRecord.base.in_(list(currencies)),
            FxRateRecord.quote.in_(list(currencies)),
            FxRateRecord.rate_date <= on,
            FxRateRecord.rate_date >= on - timedelta(days=max_age_days),
            FxRateRecord.archived_at.is_(None),
        )
        return list((await self.db.execute(stmt)).scalars())

    # --- #24 skip imported
    async def is_imported(self, subject_type: str, subject_id: uuid.UUID) -> bool:
        """The record came in through an open-balance import (it is already in the customer's
        Tally books). One indexed EXISTS on (tenant_id, subject_type, subject_id); RLS keeps it to
        this workspace."""
        from sqlalchemy import exists

        from app.models.imports import ImportedRecord

        stmt = select(
            exists().where(
                ImportedRecord.subject_type == subject_type,
                ImportedRecord.subject_id == subject_id,
            )
        )
        return bool((await self.db.execute(stmt)).scalar_one())

    # --- end #24 skip imported


@dataclass(frozen=True)
class TallyRepositories:
    keys: TallyBridgeKeyRepository
    bridges: TallyBridgeRepository
    settings: TallySettingsRepository
    masters: TallyMasterRepository
    party_ledgers: TallyPartyLedgerRepository
    jobs: TallyJobRepository
    items: TallySyncItemRepository
    sources: TallySourceRepository
    # --- #675 tally read-back
    links: TallyLinkRepository
    stock_links: TallyStockItemLinkRepository
    reviews: TallyReviewRepository
    readback: TallyReadbackSourceRepository
    master_store: TallyMasterStore
    # --- end #675
    # --- #29 sync now
    backfill: TallyBackfillRepository
    # --- end #29
    # --- #654 purchase vouchers
    purchase: TallyPurchaseRepository
    # --- end #654

    @classmethod
    def on(cls, db: AsyncSession) -> TallyRepositories:
        return cls(
            keys=TallyBridgeKeyRepository(db),
            bridges=TallyBridgeRepository(db),
            settings=TallySettingsRepository(db),
            masters=TallyMasterRepository(db),
            party_ledgers=TallyPartyLedgerRepository(db),
            jobs=TallyJobRepository(db),
            items=TallySyncItemRepository(db),
            sources=TallySourceRepository(db),
            # --- #675 tally read-back
            links=TallyLinkRepository(db),
            stock_links=TallyStockItemLinkRepository(db),
            reviews=TallyReviewRepository(db),
            readback=TallyReadbackSourceRepository(db),
            master_store=TallyMasterStore(db),
            # --- end #675
            # --- #29 sync now
            backfill=TallyBackfillRepository(db),
            # --- end #29
            # --- #654 purchase vouchers
            purchase=TallyPurchaseRepository(db),
            # --- end #654
        )


# --- #675 tally read-back (ADR 0733)
class TallyMasterStore(BaseRepository[TallyMaster]):
    """The names of the last export, with Tally's GUIDs."""

    model = TallyMaster

    async def replace(
        self,
        *,
        tenant_id: uuid.UUID,
        kind: str,
        rows: Sequence[tuple[str, str | None, str | None]],
        now: datetime,
    ) -> None:
        """The (name, parent, guid) rows Tally sent replace the previous export of that kind. The
        caller never passes an empty list: that means "not exported", not "all deleted"."""
        await self.db.execute(delete(TallyMaster).where(TallyMaster.kind == kind))
        if rows:
            await self.db.execute(
                insert(TallyMaster)
                .values(
                    [
                        {
                            "id": uuid.uuid4(),
                            "tenant_id": tenant_id,
                            "kind": kind,
                            "name": name,
                            "parent": parent,
                            "guid": guid,
                            "synced_at": now,
                        }
                        for name, parent, guid in rows
                    ]
                )
                .on_conflict_do_nothing()
            )

    async def export_requested_since(self, since: datetime) -> bool:
        """A names export was queued at or after `since`, whatever became of it (a rejected or
        unanswered export must not make every poll queue another)."""
        stmt = select(TallySyncItem.id).where(
            TallySyncItem.kind == SyncKind.EXPORT_MASTERS.value, TallySyncItem.created_at >= since
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def by_name(self, kind: str, name: str) -> TallyMaster | None:
        stmt = select(TallyMaster).where(TallyMaster.kind == kind, TallyMaster.name == name)
        return (await self.db.execute(stmt)).scalar_one_or_none()


class TallyLinkRepository(BaseRepository[TallyPartyLedger]):
    """Party ledger links, as read-back needs them."""

    model = TallyPartyLedger

    async def all(self) -> builtins.list[TallyPartyLedger]:
        stmt = select(TallyPartyLedger).order_by(TallyPartyLedger.ledger_name, TallyPartyLedger.id)
        return list((await self.db.execute(stmt)).scalars())

    async def for_party(
        self, party_id: uuid.UUID, *, lock: bool = False
    ) -> TallyPartyLedger | None:
        stmt = select(TallyPartyLedger).where(TallyPartyLedger.party_id == party_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def other_with_name(
        self, name: str, *, except_party: uuid.UUID
    ) -> TallyPartyLedger | None:
        stmt = select(TallyPartyLedger).where(
            TallyPartyLedger.ledger_name == name, TallyPartyLedger.party_id != except_party
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()

    async def add_if_absent(
        self,
        *,
        tenant_id: uuid.UUID,
        party_id: uuid.UUID,
        ledger_name: str,
        tally_guid: str | None,
    ) -> bool:
        """Link a party matched to an existing ledger; never touches a party that has a link."""
        stmt = (
            insert(TallyPartyLedger)
            .values(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                party_id=party_id,
                ledger_name=ledger_name,
                created_by_sync=False,
                synced_version=0,
                tally_guid=tally_guid,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "party_id"])
            .returning(TallyPartyLedger.id)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None


class TallyStockItemLinkRepository(BaseRepository[TallyStockItemLink]):
    model = TallyStockItemLink

    async def all(self) -> builtins.list[TallyStockItemLink]:
        stmt = select(TallyStockItemLink).order_by(
            TallyStockItemLink.stock_item_name, TallyStockItemLink.id
        )
        return list((await self.db.execute(stmt)).scalars())

    async def for_product(
        self, product_id: uuid.UUID, *, lock: bool = False
    ) -> TallyStockItemLink | None:
        stmt = select(TallyStockItemLink).where(TallyStockItemLink.product_id == product_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def other_with_name(
        self, name: str, *, except_product: uuid.UUID
    ) -> TallyStockItemLink | None:
        stmt = select(TallyStockItemLink).where(
            TallyStockItemLink.stock_item_name == name,
            TallyStockItemLink.product_id != except_product,
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()

    async def add_if_absent(
        self,
        *,
        tenant_id: uuid.UUID,
        product_id: uuid.UUID,
        stock_item_name: str,
        tally_guid: str | None,
        matched_by: str,
    ) -> bool:
        stmt = (
            insert(TallyStockItemLink)
            .values(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                product_id=product_id,
                stock_item_name=stock_item_name,
                tally_guid=tally_guid,
                matched_by=matched_by,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "product_id"])
            .returning(TallyStockItemLink.id)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None


class TallyReviewRepository(BaseRepository[TallyMasterReview]):
    model = TallyMasterReview

    async def get_one(
        self, review_id: uuid.UUID, *, lock: bool = False
    ) -> TallyMasterReview | None:
        stmt = select(TallyMasterReview).where(TallyMasterReview.id == review_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def open_review(
        self,
        *,
        tenant_id: uuid.UUID,
        kind: str,
        reason: str,
        tally_name: str,
        tally_parent: str | None,
        tally_guid: str | None,
        candidates: builtins.list[dict[str, str]],
        party_id: uuid.UUID | None,
        product_id: uuid.UUID | None,
    ) -> TallyMasterReview | None:
        """A new open row, unless the name already has one for that reason: a closed row never
        reopens for the same name, an open one is not duplicated."""
        seen = select(TallyMasterReview.id).where(
            TallyMasterReview.kind == kind,
            TallyMasterReview.reason == reason,
            TallyMasterReview.tally_name == tally_name,
            TallyMasterReview.party_id.is_not_distinct_from(party_id),
            TallyMasterReview.product_id.is_not_distinct_from(product_id),
        )
        if (await self.db.execute(seen.limit(1))).scalar_one_or_none() is not None:
            return None
        try:
            # A savepoint: two linked records sharing one Tally name hit the open-row unique
            # index; the first row already says it.
            async with self.db.begin_nested():
                return await self.add(
                    TallyMasterReview(
                        tenant_id=tenant_id,
                        kind=kind,
                        reason=reason,
                        tally_name=tally_name,
                        tally_parent=tally_parent,
                        tally_guid=tally_guid,
                        candidates=candidates,
                        party_id=party_id,
                        product_id=product_id,
                    )
                )
        except IntegrityError:
            return None

    async def search(
        self, *, status: str, kind: str | None, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[TallyMasterReview], str | None]:
        stmt = select(TallyMasterReview).where(TallyMasterReview.status == status)
        if kind:
            stmt = stmt.where(TallyMasterReview.kind == kind)
        return await self.page(
            stmt,
            sort=[TallyMasterReview.created_at, TallyMasterReview.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class TallyReadbackSourceRepository:
    """The records a Tally name is matched to: live parties and products (not entity-scoped)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def live_parties(
        self,
    ) -> builtins.list[tuple[uuid.UUID, str, str | None, builtins.list[str]]]:
        stmt = select(Party.id, Party.legal_name, Party.display_name, Party.roles).where(
            Party.archived_at.is_(None), Party.merged_into_id.is_(None)
        )
        return [(i, a, b, list(c)) for i, a, b, c in (await self.db.execute(stmt)).all()]

    async def live_products(self) -> builtins.list[tuple[uuid.UUID, str, str]]:
        stmt = select(Product.id, Product.name, Product.sku).where(Product.archived_at.is_(None))
        return [(i, n, k) for i, n, k in (await self.db.execute(stmt)).all()]

    async def live_party(self, party_id: uuid.UUID) -> Party | None:
        stmt = select(Party).where(
            Party.id == party_id, Party.archived_at.is_(None), Party.merged_into_id.is_(None)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_product(self, product_id: uuid.UUID) -> Product | None:
        stmt = select(Product).where(Product.id == product_id, Product.archived_at.is_(None))
        return (await self.db.execute(stmt)).scalar_one_or_none()


# --- end #675


# --- #29 sync now
class TallyBackfillRepository:
    """Candidate ids for "Sync now": finalised records with no sync item yet (ids only, oldest
    first), and the marker that says a queued run has not finished. RLS keeps every query to the
    caller's workspace."""

    MARKER_KIND = "tally.sync_now"
    # A marker never comes due: no timer claimer takes it, the worker's finish call settles it.
    _NEVER = timedelta(days=3650)

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def after_commit(self, callback: Callable[[], Awaitable[None]]) -> None:
        """Run `callback` once this request's transaction has committed."""
        after_commit(self.db, callback)

    @staticmethod
    def _unsent(kind: SyncKind, source_type: str, source_id: Any) -> Any:
        return ~exists().where(
            TallySyncItem.kind == kind.value,
            TallySyncItem.source_type == source_type,
            TallySyncItem.source_id == source_id,
        )

    @staticmethod
    def _invoice_in_scope(sync_from: date | None) -> Any:
        """The invoice a note or receipt belongs to can reach Tally: not an imported opening
        balance, not issued before `sync_from` (its voucher would never exist)."""
        conditions = [
            ~exists().where(
                ImportedRecord.subject_type == ImportedSubject.INVOICE.value,
                ImportedRecord.subject_id == Invoice.id,
            )
        ]
        if sync_from is not None:
            conditions.append(Invoice.issue_date >= sync_from)
        return and_(*conditions)

    async def invoice_ids(
        self, *, statuses: Collection[str], sync_from: date | None
    ) -> builtins.list[uuid.UUID]:
        stmt = select(Invoice.id).where(
            Invoice.kind == InvoiceKind.COMMERCIAL.value,
            Invoice.status.in_(list(statuses)),
            Invoice.ref.is_not(None),
            self._unsent(SyncKind.SALES_VOUCHER, "invoice", Invoice.id),
            ~exists().where(
                ImportedRecord.subject_type == ImportedSubject.INVOICE.value,
                ImportedRecord.subject_id == Invoice.id,
            ),
        )
        if sync_from is not None:
            stmt = stmt.where(Invoice.issue_date >= sync_from)
        stmt = stmt.order_by(Invoice.issue_date, Invoice.id)
        return list((await self.db.execute(stmt)).scalars())

    async def note_ids(self, *, sync_from: date | None) -> builtins.list[uuid.UUID]:
        stmt = (
            select(InvoiceNote.id)
            .join(Invoice, Invoice.id == InvoiceNote.invoice_id)
            .where(self._invoice_in_scope(sync_from))
        ).where(
            InvoiceNote.status == InvoiceNoteStatus.ISSUED.value,
            ~exists().where(
                TallySyncItem.source_type == "invoice_note",
                TallySyncItem.source_id == InvoiceNote.id,
            ),
        )
        if sync_from is not None:
            stmt = stmt.where(InvoiceNote.note_date >= sync_from)
        stmt = stmt.order_by(InvoiceNote.note_date, InvoiceNote.id)
        return list((await self.db.execute(stmt)).scalars())

    async def payment_ids(self, *, sync_from: date | None) -> builtins.list[uuid.UUID]:
        """Payments with a live allocation that has no receipt item yet."""
        stmt = (
            select(PaymentReceived.id, PaymentReceived.value_date)
            .join(PaymentAllocation, PaymentAllocation.payment_id == PaymentReceived.id)
            .join(Invoice, Invoice.id == PaymentAllocation.invoice_id)
            .where(
                self._invoice_in_scope(sync_from),
                PaymentAllocation.reversed_at.is_(None),
                self._unsent(SyncKind.RECEIPT_VOUCHER, "payment_allocation", PaymentAllocation.id),
            )
            .group_by(PaymentReceived.id, PaymentReceived.value_date)
            .order_by(PaymentReceived.value_date, PaymentReceived.id)
        )
        if sync_from is not None:
            stmt = stmt.where(PaymentReceived.value_date >= sync_from)
        return [row[0] for row in (await self.db.execute(stmt)).all()]

    async def parties_with_pending_vouchers(self) -> builtins.list[uuid.UUID]:
        """Customers whose vouchers are queued: each needs its ledger queued too."""
        stmt = (
            select(TallySyncItem.party_id)
            .where(
                TallySyncItem.party_id.is_not(None),
                TallySyncItem.status == TallySyncStatus.PENDING.value,
                TallySyncItem.kind != SyncKind.LEDGER.value,
                TallySyncItem.kind != SyncKind.EXPORT_MASTERS.value,
            )
            .distinct()
        )
        return [p for p in (await self.db.execute(stmt)).scalars() if p is not None]

    async def queued_marker(self, now: datetime, *, stale_after: timedelta) -> Timer | None:
        stmt = select(Timer).where(
            Timer.kind == self.MARKER_KIND,
            Timer.status == TimerStatus.PENDING.value,
            Timer.created_at > now - stale_after,
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()

    async def add_marker(
        self, tenant_id: uuid.UUID, subject_id: uuid.UUID, now: datetime, count: int
    ) -> Timer:
        timer = Timer(
            tenant_id=tenant_id,
            kind=self.MARKER_KIND,
            subject_type="tally_settings",
            subject_id=subject_id,
            due_at=now + self._NEVER,
            payload={"candidates": count},
            # One marker at a time, whatever the race (unique per workspace and key).
            dedupe_key=self.MARKER_KIND,
        )
        self.db.add(timer)
        await self.db.flush()
        return timer

    async def clear_markers(self) -> None:
        """Remove the marker (a finished run, or a stale one): the key is free for the next."""
        await self.db.execute(delete(Timer).where(Timer.kind == self.MARKER_KIND))


# --- end #29


# --- #654 purchase vouchers (ADR 0732)
class TallyPurchaseRepository:
    """Supplier bills and payments out as vouchers read them, and the "Sync now" candidates for
    them. RLS keeps every query to the workspace; nothing depends on the caller's entity."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def bill(self, bill_id: uuid.UUID) -> VendorBill | None:
        return await self.db.get(VendorBill, bill_id)

    async def payment(self, payment_id: uuid.UUID) -> OutgoingPayment | None:
        return await self.db.get(OutgoingPayment, payment_id)

    async def recorded_payments_of_bill(self, bill_id: uuid.UUID) -> builtins.list[OutgoingPayment]:
        """The bill's recorded payments, in the order they were recorded."""
        stmt = (
            select(OutgoingPayment)
            .where(
                OutgoingPayment.vendor_bill_id == bill_id,
                OutgoingPayment.status == OutgoingPaymentStatus.RECORDED.value,
            )
            .order_by(OutgoingPayment.recorded_at, OutgoingPayment.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def ship_to_location(self, purchase_order_id: uuid.UUID | None) -> uuid.UUID | None:
        if purchase_order_id is None:
            return None
        stmt = select(PurchaseOrder.ship_to_location_id).where(
            PurchaseOrder.id == purchase_order_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def gstins(self, entity_id: uuid.UUID) -> builtins.list[tuple[str, uuid.UUID | None]]:
        """The entity's live Indian GSTINs with the location each belongs to."""
        stmt = (
            select(CompanyRegistration.number, CompanyRegistration.location_id)
            .where(
                CompanyRegistration.entity_id == entity_id,
                CompanyRegistration.country == "IN",
                CompanyRegistration.type_code == "GSTIN",
                CompanyRegistration.archived_at.is_(None),
            )
            .order_by(CompanyRegistration.number)
        )
        return [(str(n), loc) for n, loc in (await self.db.execute(stmt)).all()]

    async def primary_gstin(self, entity_id: uuid.UUID) -> str | None:
        """The number of the entity's live Indian GSTIN marked primary, if one is."""
        stmt = select(CompanyRegistration.number).where(
            CompanyRegistration.entity_id == entity_id,
            CompanyRegistration.country == "IN",
            CompanyRegistration.type_code == "GSTIN",
            CompanyRegistration.is_primary.is_(True),
            CompanyRegistration.archived_at.is_(None),
        )
        number = (await self.db.execute(stmt)).scalar_one_or_none()
        return str(number) if number is not None else None

    async def bill_ids(self, *, sync_from: date | None) -> builtins.list[uuid.UUID]:
        """Approved, partly paid and paid bills with no live purchase item for their current
        approval (a bill approved again after an earlier voucher is a candidate again)."""
        stmt = select(VendorBill.id, VendorBill.approved_at).where(
            VendorBill.status.in_(
                [
                    VendorBillStatus.APPROVED.value,
                    VendorBillStatus.PARTIALLY_PAID.value,
                    VendorBillStatus.PAID.value,
                ]
            ),
            VendorBill.approved_at.is_not(None),
        )
        if sync_from is not None:
            stmt = stmt.where(VendorBill.bill_date >= sync_from)
        rows = (await self.db.execute(stmt.order_by(VendorBill.bill_date, VendorBill.id))).all()
        if not rows:
            return []
        live = select(TallySyncItem.idempotency_key).where(
            TallySyncItem.kind == SyncKind.PURCHASE_VOUCHER.value,
            TallySyncItem.source_type == SyncSource.VENDOR_BILL.value,
            TallySyncItem.source_id.in_([r[0] for r in rows]),
            TallySyncItem.status.not_in(
                [TallySyncStatus.CANCELLED.value, TallySyncStatus.SUPERSEDED.value]
            ),
        )
        have = set((await self.db.execute(live)).scalars())
        return [
            bid
            for bid, approved in rows
            if approved is not None and purchase_key(bid, approved) not in have
        ]

    async def payment_ids(self, *, sync_from: date | None) -> builtins.list[uuid.UUID]:
        """Recorded payments with no payment item yet."""
        stmt = select(OutgoingPayment.id).where(
            OutgoingPayment.status == OutgoingPaymentStatus.RECORDED.value,
            ~exists().where(
                TallySyncItem.kind == SyncKind.PAYMENT_VOUCHER.value,
                TallySyncItem.source_type == SyncSource.OUTGOING_PAYMENT.value,
                TallySyncItem.source_id == OutgoingPayment.id,
            ),
        )
        if sync_from is not None:
            stmt = stmt.where(OutgoingPayment.payment_date >= sync_from)
        return list(
            (
                await self.db.execute(
                    stmt.order_by(OutgoingPayment.payment_date, OutgoingPayment.id)
                )
            ).scalars()
        )


# --- end #654
