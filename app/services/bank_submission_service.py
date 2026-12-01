"""Bills lodged with a bank (ADR 0100; BNK-01…04, LC-03f): under an LC, D/P, D/A or direct;
the bank's discrepancies and their resolution; acceptance with a maturity timer.

Nothing here moves money or talks to a bank: people record what the bank did. Lodging the
documents is a documents-track fact (ADR 0101); receipts move the money track (ADR 0043).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import clock, copy
from app.core.bank_constants import (
    BANK_MATURITY_TIMER,
    BANK_SUBMISSION_SERIES,
    DRAWN_STATUSES,
    OPEN_DISCREPANCY_STATUSES,
    TERMINAL_SUBMISSION_STATUSES,
    BankRoute,
    BankSubmissionStatus,
    DiscrepancyResolution,
)
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.rules_constants import LC_ENDED_STATUSES
from app.core.tenancy import TenantContext
from app.models.bank_submission import (
    BankDiscrepancy,
    BankSubmission,
    BankSubmissionDocument,
    BankSubmissionShipment,
)
from app.models.letter_of_credit import LetterOfCredit
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.bank_submission import (
    BankDiscrepancyRepository,
    BankLookupRepository,
    BankSubmissionDocumentRepository,
    BankSubmissionRepository,
    BankSubmissionShipmentRepository,
    SubmissionFilters,
)
from app.repositories.letter_of_credit import (
    DrawnTotals,
    LCTradeRepository,
    LetterOfCreditRepository,
)
from app.repositories.reliability import TimerRepository
from app.rules.lc.utilisation import utilisation
from app.schemas.bank_submission import (
    AcceptanceIn,
    BankSubmissionCreate,
    BankSubmissionRead,
    BankSubmissionUpdate,
    DiscrepancyCreate,
    DiscrepancyRead,
    DiscrepancyUpdate,
    SubmissionDocumentIn,
    SubmissionDocumentRead,
    SubmissionShipmentRead,
    SubmissionTransitionIn,
    SubmissionWarning,
)
from app.schemas.pagination import Page
from app.services import bank_submission_states as states
from app.services.numbering_service import NumberingService
from app.services.record_support import jsonable

SUBJECT = "bank_submission"
MATURITY_HOUR = time(9, 0)
# What may still change once a bill has left the draft (ADR 0100 §2).
_AFTER_DRAFT = frozenset({"bank_reference", "counterparty_bank", "notes", "documents"})
_TERMS = (
    "bank_id",
    "credit_account_id",
    "counterparty_bank",
    "drawee_id",
    "currency",
    "amount",
    "tenor_days",
    "tenor_text",
    "bank_reference",
    "notes",
)


class ShipmentFactsHook(Protocol):
    async def facts_changed(self, shipment_id: uuid.UUID | None) -> None: ...


def maturity_due(maturity: date, zone: str | None) -> datetime:
    """09:00 on the maturity date in the workspace's time zone, as UTC."""
    try:
        tz = ZoneInfo(zone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return datetime.combine(maturity, MATURITY_HOUR, tzinfo=tz).astimezone(UTC)


def maturity_key(submission_id: uuid.UUID, maturity: date) -> str:
    return f"{BANK_MATURITY_TIMER}:{submission_id}:{maturity.isoformat()}"


class BankSubmissionService:
    def __init__(
        self,
        ctx: TenantContext,
        submissions: BankSubmissionRepository,
        shipments: BankSubmissionShipmentRepository,
        documents: BankSubmissionDocumentRepository,
        discrepancies: BankDiscrepancyRepository,
        lookup: BankLookupRepository,
        lcs: LetterOfCreditRepository,
        trade: LCTradeRepository,
        timers: TimerRepository,
        audit: AuditRepository,
        events: EventRepository,
        *,
        numbering: NumberingService | None = None,
        shipment_facts: ShipmentFactsHook | None = None,
    ) -> None:
        self._ctx = ctx
        self._subs = submissions
        self._ships = shipments
        self._docs = documents
        self._disc = discrepancies
        self._lookup = lookup
        self._lcs = lcs
        self._trade = trade
        self._timers = timers
        self._audit = audit
        self._events = events
        self._numbering = numbering
        self._shipment_facts = shipment_facts

    # ---------------------------------------------------------------- reads

    async def list_submissions(
        self,
        *,
        route: BankRoute | None = None,
        status: BankSubmissionStatus | None = None,
        lc_id: uuid.UUID | None = None,
        shipment_id: uuid.UUID | None = None,
        overdue: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[BankSubmissionRead]:
        filters = SubmissionFilters(
            route=route.value if route else None,
            status=status.value if status else None,
            lc_id=lc_id,
            shipment_id=shipment_id,
            overdue_on=clock.now().date() if overdue else None,
        )
        rows, next_cursor = await self._subs.search(filters, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, submission_id: uuid.UUID) -> BankSubmissionRead:
        return (await self._reads([await self._require(submission_id)]))[0]

    # ---------------------------------------------------------------- create and edit

    async def create(self, data: BankSubmissionCreate) -> BankSubmissionRead:
        if self._numbering is None:  # pragma: no cover - wiring
            raise RuntimeError("BankSubmissionService.create needs a NumberingService")
        await self._check_parties(bank_id=data.bank_id, drawee_id=data.drawee_id)
        await self._check_account(data.credit_account_id)
        await self._check_shipments(data.shipment_ids)
        await self._check_documents(data.documents)
        if data.lc_id is not None:
            lc = await self._lc(data.lc_id)
            await self._check_lc(lc, data.currency, data.amount, own=None)
        ref = await self._numbering.next(BANK_SUBMISSION_SERIES)
        sub = await self._subs.add(
            BankSubmission(
                tenant_id=self._ctx.tenant_id,
                ref=ref,
                route=data.route.value,
                lc_id=data.lc_id,
                status=BankSubmissionStatus.DRAFT.value,
                status_since=clock.now(),
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **{f: getattr(data, f) for f in _TERMS},
            )
        )
        await self._ships.replace(sub.id, self._ship_rows(sub, data.shipment_ids))
        await self._docs.replace(sub.id, self._doc_rows(sub, data.documents))
        await self._log(
            sub,
            AuditAction.CREATE,
            copy.BANK_SUBMISSIONS["created"].format(
                ref=ref, route=copy.BANK_ROUTE_LABELS[data.route.value]
            ),
            "bank_submission.created",
        )
        return await self._read_one(sub)

    async def update(
        self, submission_id: uuid.UUID, data: BankSubmissionUpdate, *, expected_version: int
    ) -> BankSubmissionRead:
        sub = await self._require(submission_id, lock=True)
        ensure_version(expected_version, sub.version)
        sent = set(data.model_fields_set)
        if sub.status in {s.value for s in TERMINAL_SUBMISSION_STATUSES}:
            allowed: frozenset[str] = frozenset({"notes"})
        elif sub.status != BankSubmissionStatus.DRAFT.value:
            allowed = _AFTER_DRAFT
        else:
            allowed = frozenset(sent)
        locked = sorted(sent - allowed)
        if locked:
            raise ConflictError(
                copy.BANK_SUBMISSIONS["locked"],
                details={"code": "submission_locked", "fields": locked},
            )
        for required in ("bank_id", "currency", "amount", "tenor_days"):
            if required in sent and getattr(data, required) is None:
                raise UnprocessableError(
                    copy.BANK_SUBMISSIONS["required"].format(field=required),
                    details={"code": "field_required", "field": required},
                )
        if "bank_id" in sent or "drawee_id" in sent:
            await self._check_parties(
                bank_id=data.bank_id if "bank_id" in sent else None,
                drawee_id=data.drawee_id if "drawee_id" in sent else None,
            )
        if "credit_account_id" in sent:
            await self._check_account(data.credit_account_id)
        if data.shipment_ids is not None:
            await self._check_shipments(data.shipment_ids)
        if data.documents is not None:
            await self._check_documents(data.documents)
        before = {f: jsonable(getattr(sub, f)) for f in _TERMS if f in sent}
        for field in _TERMS:
            if field in sent:
                setattr(sub, field, getattr(data, field))
        if sub.lc_id is not None and ({"currency", "amount"} & sent):
            await self._check_lc(await self._lc(sub.lc_id), sub.currency, sub.amount, own=sub)
        after = {f: jsonable(getattr(sub, f)) for f in before}
        changes = changes_between(before, after)
        if data.shipment_ids is not None:
            await self._ships.replace(sub.id, self._ship_rows(sub, data.shipment_ids))
            changes["shipments"] = {"to": [str(s) for s in data.shipment_ids]}
        if data.documents is not None:
            await self._docs.replace(sub.id, self._doc_rows(sub, data.documents))
            changes["documents"] = {"to": [str(d.document_id) for d in data.documents]}
        if changes:
            sub.version += 1
            sub.updated_by = self._ctx.actor_id
            await self._subs.flush()
            await self._log(
                sub,
                AuditAction.UPDATE,
                copy.BANK_SUBMISSIONS["updated"].format(ref=sub.ref),
                "bank_submission.updated",
                changes=changes,
            )
        return await self._read_one(sub)

    # ---------------------------------------------------------------- status

    async def transition(
        self, submission_id: uuid.UUID, data: SubmissionTransitionIn, *, expected_version: int
    ) -> BankSubmissionRead:
        sub = await self._require(submission_id, lock=True)
        ensure_version(expected_version, sub.version)
        current = BankSubmissionStatus(sub.status)
        to = BankSubmissionStatus(data.to)
        try:
            states.check_move(current, to, reason=data.reason, has_date=data.date is not None)
        except states.SubmissionTransitionError as exc:
            raise ConflictError(
                copy.BANK_SUBMISSIONS[exc.code].format(
                    status=copy.BANK_STATUS_LABELS[current.value],
                    to=copy.BANK_STATUS_LABELS[to.value],
                ),
                details={"code": exc.code, "from": current.value, "to": to.value},
            ) from exc
        today = clock.now().date()
        if data.date is not None and data.date > today + timedelta(days=1):
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["future_date"], details={"code": "future_date"}
            )
        if to is BankSubmissionStatus.SUBMITTED and sub.lc_id is not None:
            await self._check_lc(await self._lc(sub.lc_id), sub.currency, sub.amount, own=sub)
        if to is BankSubmissionStatus.SETTLED:
            await self._ensure_no_open_discrepancies(sub)
        changes: dict[str, Any] = {"status": {"from": current.value, "to": to.value}}
        match to:
            case BankSubmissionStatus.SUBMITTED:
                sub.submitted_on = data.date
                if data.reference:
                    sub.bank_reference = data.reference
            case BankSubmissionStatus.FORWARDED:
                sub.forwarded_on = data.date or today
            case BankSubmissionStatus.SETTLED:
                sub.settled_on = data.date
                sub.settled_amount = data.amount if data.amount is not None else sub.amount
            case _:
                sub.status_reason = data.reason
        sub.status = to.value
        sub.status_since = clock.now()
        sub.version += 1
        sub.updated_by = self._ctx.actor_id
        await self._subs.flush()
        if to in TERMINAL_SUBMISSION_STATUSES:
            await self._timers.cancel_for_subject(SUBJECT, sub.id)
        label = copy.BANK_STATUS_LABELS[to.value]
        await self._log(
            sub,
            AuditAction.UPDATE,
            copy.BANK_SUBMISSIONS["moved"].format(ref=sub.ref, status=label)
            + (f": {data.reason}" if data.reason else ""),
            f"bank_submission.{to.value}",
            changes=changes,
            payload={
                "from": current.value,
                "to": to.value,
                **({"reason": data.reason} if data.reason else {}),
                **(
                    {"settled_amount": str(sub.settled_amount), "settled_on": str(sub.settled_on)}
                    if to is BankSubmissionStatus.SETTLED
                    else {}
                ),
            },
        )
        if to is BankSubmissionStatus.SUBMITTED:
            for shipment_id in await self._shipment_ids(sub):
                await self._facts_changed(shipment_id)
        return await self._read_one(sub)

    async def accept(
        self, submission_id: uuid.UUID, data: AcceptanceIn, *, expected_version: int
    ) -> BankSubmissionRead:
        sub = await self._require(submission_id, lock=True)
        ensure_version(expected_version, sub.version)
        current = BankSubmissionStatus(sub.status)
        if not states.can_accept(current, BankRoute(sub.route), sub.tenor_days):
            raise ConflictError(
                copy.BANK_SUBMISSIONS["acceptance_not_applicable"],
                details={"code": "acceptance_not_applicable", "status": current.value},
            )
        if sub.submitted_on is not None and data.date < sub.submitted_on:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["acceptance_before_submission"],
                details={"code": "acceptance_before_submission"},
            )
        if data.date > clock.now().date() + timedelta(days=1):
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["future_date"], details={"code": "future_date"}
            )
        await self._ensure_no_open_discrepancies(sub)
        sub.status = BankSubmissionStatus.ACCEPTED.value
        sub.status_since = clock.now()
        sub.acceptance_date = data.date
        sub.maturity_date = data.maturity
        sub.acceptance_ref = data.ref
        sub.version += 1
        sub.updated_by = self._ctx.actor_id
        await self._subs.flush()
        zone = await self._lookup.tenant_timezone(self._ctx.tenant_id)
        await self._timers.schedule(
            tenant_id=self._ctx.tenant_id,
            kind=BANK_MATURITY_TIMER,
            subject_type=SUBJECT,
            subject_id=sub.id,
            due_at=maturity_due(data.maturity, zone),
            payload={"maturity_date": data.maturity.isoformat()},
            dedupe_key=maturity_key(sub.id, data.maturity),
        )
        await self._log(
            sub,
            AuditAction.UPDATE,
            copy.BANK_SUBMISSIONS["accepted"].format(
                ref=sub.ref, maturity=data.maturity.isoformat()
            ),
            "bank_submission.accepted",
            changes={
                "status": {"from": current.value, "to": sub.status},
                "maturity_date": {"from": None, "to": data.maturity.isoformat()},
            },
            payload={
                "acceptance_date": data.date.isoformat(),
                "maturity_date": data.maturity.isoformat(),
                "amount": str(sub.amount),
                "currency": sub.currency,
                "shipment_ids": [str(s) for s in await self._shipment_ids(sub)],
            },
        )
        return await self._read_one(sub)

    # ---------------------------------------------------------------- discrepancies (BNK-03)

    async def add_discrepancy(
        self, submission_id: uuid.UUID, data: DiscrepancyCreate
    ) -> DiscrepancyRead:
        sub = await self._require(submission_id, lock=True)
        if sub.status in (
            BankSubmissionStatus.DRAFT.value,
            BankSubmissionStatus.CANCELLED.value,
            BankSubmissionStatus.SETTLED.value,
        ):
            raise ConflictError(
                copy.BANK_SUBMISSIONS["discrepancy_not_presented"],
                details={"code": "not_presented", "status": sub.status},
            )
        if sub.submitted_on is not None and data.raised_on < sub.submitted_on:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["discrepancy_before_submission"],
                details={"code": "discrepancy_before_submission"},
            )
        row = await self._disc.add(
            BankDiscrepancy(
                tenant_id=self._ctx.tenant_id,
                submission_id=sub.id,
                raised_on=data.raised_on,
                description=data.description,
                document_type_code=data.document_type_code,
                fee_amount=data.fee_amount,
                fee_currency=data.fee_currency,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._log(
            sub,
            AuditAction.CREATE,
            copy.BANK_SUBMISSIONS["discrepancy_added"].format(ref=sub.ref),
            "bank_submission.discrepancy_raised",
            payload={"discrepancy_id": str(row.id), "description": data.description[:200]},
        )
        await self._disc.refresh(row)
        return DiscrepancyRead.model_validate(row)

    async def update_discrepancy(
        self,
        submission_id: uuid.UUID,
        discrepancy_id: uuid.UUID,
        data: DiscrepancyUpdate,
        *,
        expected_version: int,
    ) -> DiscrepancyRead:
        sub = await self._require(submission_id, lock=True)
        row = await self._disc.locked(sub.id, discrepancy_id)
        if row is None:
            raise NotFoundError(copy.BANK_SUBMISSIONS["discrepancy_not_found"])
        ensure_version(expected_version, row.version)
        if row.status not in {s.value for s in OPEN_DISCREPANCY_STATUSES}:
            raise ConflictError(
                copy.BANK_SUBMISSIONS["discrepancy_resolved"],
                details={"code": "discrepancy_resolved", "status": row.status},
            )
        sent = data.model_fields_set
        fee_amount = data.fee_amount if "fee_amount" in sent else row.fee_amount
        fee_currency = data.fee_currency if "fee_currency" in sent else row.fee_currency
        if (fee_amount is None) != (fee_currency is None):
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["fee_currency"], details={"code": "fee_currency"}
            )
        before = DiscrepancyRead.model_validate(row).model_dump(mode="json")
        status = data.status if data.status is not None else DiscrepancyResolution(row.status)
        resolved = status not in OPEN_DISCREPANCY_STATUSES
        if resolved:
            on = data.resolved_on or clock.now().date()
            if on < row.raised_on:
                raise UnprocessableError(
                    copy.BANK_SUBMISSIONS["resolved_before_raised"],
                    details={"code": "resolved_before_raised"},
                )
            row.resolved_on = on
        elif "resolved_on" in sent and data.resolved_on is not None:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["resolved_on_open"], details={"code": "resolved_on_open"}
            )
        row.status = status.value
        if "resolution_note" in sent:
            row.resolution_note = data.resolution_note
        if data.description is not None:
            row.description = data.description
        row.fee_amount, row.fee_currency = fee_amount, fee_currency
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._disc.flush()
        await self._disc.refresh(row)
        read = DiscrepancyRead.model_validate(row)
        changes = changes_between(
            before,
            read.model_dump(mode="json"),
            fields=["status", "resolution_note", "resolved_on", "description", "fee_amount"],
        )
        await self._log(
            sub,
            AuditAction.UPDATE,
            copy.BANK_SUBMISSIONS["discrepancy_updated"].format(
                ref=sub.ref, status=copy.DISCREPANCY_RESOLUTION_LABELS[status.value]
            ),
            "bank_submission.discrepancy_updated",
            changes={f"discrepancy.{k}": v for k, v in changes.items()} or None,
            payload={"discrepancy_id": str(row.id), "status": status.value},
        )
        return read

    # ---------------------------------------------------------------- checks

    async def _require(self, submission_id: uuid.UUID, *, lock: bool = False) -> BankSubmission:
        sub = await (self._subs.locked(submission_id) if lock else self._subs.get(submission_id))
        if sub is None:
            raise NotFoundError(
                copy.BANK_SUBMISSIONS["not_found"], context={"submission_id": str(submission_id)}
            )
        return sub

    async def _check_parties(
        self, *, bank_id: uuid.UUID | None, drawee_id: uuid.UUID | None
    ) -> None:
        ids = [i for i in (bank_id, drawee_id) if i is not None]
        found = await self._lookup.parties(ids)
        if bank_id is not None:
            bank = found.get(bank_id)
            if bank is None or bank.archived:
                raise UnprocessableError(
                    copy.BANK_SUBMISSIONS["bank_not_found"], details={"code": "bank_not_found"}
                )
            if PartyRole.BANK.value not in bank.roles:
                raise UnprocessableError(
                    copy.BANK_SUBMISSIONS["bank_role"], details={"code": "bank_role"}
                )
        if drawee_id is not None:
            drawee = found.get(drawee_id)
            if drawee is None or drawee.archived:
                raise UnprocessableError(
                    copy.BANK_SUBMISSIONS["drawee_not_found"],
                    details={"code": "drawee_not_found"},
                )

    async def _check_account(self, account_id: uuid.UUID | None) -> None:
        if account_id is None:
            return
        account = (await self._lookup.accounts([account_id])).get(account_id)
        if account is None or account[1]:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["account_not_found"], details={"code": "account_not_found"}
            )

    async def _check_shipments(self, ids: list[uuid.UUID]) -> None:
        missing = set(ids) - await self._lookup.live_shipments(ids)
        if missing:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["shipment_not_found"],
                details={"code": "shipment_not_found", "shipment_ids": sorted(map(str, missing))},
            )

    async def _check_documents(self, documents: list[SubmissionDocumentIn]) -> None:
        ids = [d.document_id for d in documents]
        if len(set(ids)) != len(ids):
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["document_twice"], details={"code": "document_twice"}
            )
        missing = set(ids) - await self._lookup.documents(ids)
        if missing:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["document_not_found"],
                details={"code": "document_not_found", "document_ids": sorted(map(str, missing))},
            )

    async def _lc(self, lc_id: uuid.UUID) -> LetterOfCredit:
        lc = await self._lcs.get(lc_id)
        if lc is None:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["lc_not_found"], details={"code": "lc_not_found"}
            )
        return lc

    async def _check_lc(
        self,
        lc: LetterOfCredit,
        currency: str,
        amount: Decimal,
        *,
        own: BankSubmission | None,
    ) -> None:
        """Under an LC: same currency, the LC still running, the amount within its balance
        (the bill's own amount, when it already counts as drawn, is not counted twice)."""
        if lc.status in {s.value for s in LC_ENDED_STATUSES}:
            raise ConflictError(
                copy.LC_LIFECYCLE["lc_closed"].format(
                    number=lc.lc_number, status=copy.LC_STATUS_LABELS.get(lc.status, lc.status)
                ),
                details={"code": "lc_closed", "status": lc.status},
            )
        if currency != lc.currency:
            raise UnprocessableError(
                copy.BANK_SUBMISSIONS["lc_currency"].format(currency=lc.currency),
                details={"code": "lc_currency", "lc_currency": lc.currency},
            )
        await self._subs.flush()
        totals = (await self._trade.totals([lc.id])).get(lc.id, DrawnTotals())
        drawn = totals.drawn
        if own is not None and own.status in {s.value for s in DRAWN_STATUSES}:
            drawn -= own.amount
        u = utilisation(
            amount=lc.amount,
            currency=lc.currency,
            tolerance_plus_pct=lc.tolerance_plus_pct,
            tolerance_minus_pct=lc.tolerance_minus_pct,
            partial_shipments=None,
            drawn=drawn,
            settled=totals.settled,
        )
        if amount > u.balance:
            raise ConflictError(
                copy.BANK_SUBMISSIONS["lc_amount_exceeded"].format(
                    available=f"{u.balance:f}", currency=lc.currency
                ),
                details={
                    "code": "lc_amount_exceeded",
                    "available": format(u.balance.quantize(Decimal("0.0001")), "f"),
                    "currency": lc.currency,
                },
            )

    async def _ensure_no_open_discrepancies(self, sub: BankSubmission) -> None:
        count = await self._disc.open_count(sub.id)
        if count:
            raise ConflictError(
                copy.BANK_SUBMISSIONS["open_discrepancies"].format(count=count),
                details={"code": "open_discrepancies", "count": count},
            )

    # ---------------------------------------------------------------- helpers

    def _ship_rows(self, sub: BankSubmission, ids: list[uuid.UUID]) -> list[BankSubmissionShipment]:
        return [
            BankSubmissionShipment(
                tenant_id=self._ctx.tenant_id, submission_id=sub.id, shipment_id=i
            )
            for i in ids
        ]

    def _doc_rows(
        self, sub: BankSubmission, documents: list[SubmissionDocumentIn]
    ) -> list[BankSubmissionDocument]:
        return [
            BankSubmissionDocument(
                tenant_id=self._ctx.tenant_id,
                submission_id=sub.id,
                document_id=d.document_id,
                position=n,
                originals=d.originals,
                copies=d.copies,
            )
            for n, d in enumerate(documents, start=1)
        ]

    async def _shipment_ids(self, sub: BankSubmission) -> list[uuid.UUID]:
        return [s for s, _ in (await self._ships.for_submissions([sub.id])).get(sub.id, [])]

    async def _facts_changed(self, shipment_id: uuid.UUID) -> None:
        if self._shipment_facts is not None:
            await self._shipment_facts.facts_changed(shipment_id)

    async def _read_one(self, sub: BankSubmission) -> BankSubmissionRead:
        await self._subs.refresh(sub)
        return (await self._reads([sub]))[0]

    async def _reads(self, rows: list[BankSubmission]) -> list[BankSubmissionRead]:
        """A page of bills: shipments, documents, discrepancies, parties, accounts, LCs and the
        first sailing, one query each."""
        ids = [r.id for r in rows]
        ships = await self._ships.for_submissions(ids)
        docs = await self._docs.for_submissions(ids)
        discs = await self._disc.for_submissions(ids)
        parties = await self._lookup.parties(
            list({p for r in rows for p in (r.bank_id, r.drawee_id) if p is not None})
        )
        accounts = await self._lookup.accounts(
            list({r.credit_account_id for r in rows if r.credit_account_id is not None})
        )
        lc_ids = list({r.lc_id for r in rows if r.lc_id is not None})
        lcs = await self._lcs.by_ids(lc_ids)
        sailed = await self._lookup.first_sailed([r.id for r in rows if r.lc_id is not None])
        today = clock.now().date()
        out: list[BankSubmissionRead] = []
        for row in rows:
            read = BankSubmissionRead.model_validate(row)
            row_discs = discs.get(row.id, [])
            lc = lcs.get(row.lc_id) if row.lc_id is not None else None
            open_count = sum(
                1 for d in row_discs if d.status in {s.value for s in OPEN_DISCREPANCY_STATUSES}
            )
            overdue = (
                row.status == BankSubmissionStatus.ACCEPTED.value
                and row.maturity_date is not None
                and row.maturity_date < today
            )
            out.append(
                read.model_copy(
                    update={
                        "lc_number": lc.lc_number if lc is not None else None,
                        "bank_name": parties[row.bank_id].name if row.bank_id in parties else None,
                        "drawee_name": (
                            parties[row.drawee_id].name
                            if row.drawee_id is not None and row.drawee_id in parties
                            else None
                        ),
                        "credit_account_label": (
                            accounts[row.credit_account_id][0]
                            if row.credit_account_id is not None
                            and row.credit_account_id in accounts
                            else None
                        ),
                        "shipments": [
                            SubmissionShipmentRead(shipment_id=s, ref=ref)
                            for s, ref in ships.get(row.id, [])
                        ],
                        "documents": [
                            SubmissionDocumentRead(
                                document_id=d.document_id,
                                file_name=d.file_name,
                                document_type_code=d.document_type_code,
                                originals=d.originals,
                                copies=d.copies,
                            )
                            for d in docs.get(row.id, [])
                        ],
                        "discrepancies": [DiscrepancyRead.model_validate(d) for d in row_discs],
                        "open_discrepancies": open_count,
                        "overdue": overdue,
                        "days_to_maturity": (
                            (row.maturity_date - today).days
                            if row.maturity_date is not None
                            and row.status == BankSubmissionStatus.ACCEPTED.value
                            else None
                        ),
                        "warnings": _warnings(row, lc, sailed.get(row.id)),
                        "transitions": states.allowed(
                            BankSubmissionStatus(row.status), BankRoute(row.route), row.tenor_days
                        ),
                    }
                )
            )
        return out

    async def _log(
        self,
        sub: BankSubmission,
        action: AuditAction,
        summary: str,
        event: str,
        *,
        changes: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=sub.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=sub.id,
            payload={
                "ref": sub.ref,
                "route": sub.route,
                "lc_id": str(sub.lc_id) if sub.lc_id else None,
                **(payload or {}),
            },
        )


def _warnings(
    sub: BankSubmission, lc: LetterOfCredit | None, first_sailed: datetime | None
) -> list[SubmissionWarning]:
    if lc is None or sub.submitted_on is None:
        return []
    out: list[SubmissionWarning] = []
    if sub.submitted_on > lc.expiry_date:
        out.append(
            SubmissionWarning(
                code="presented_after_expiry",
                message=copy.BANK_SUBMISSIONS["presented_after_expiry"].format(
                    expiry=lc.expiry_date.isoformat()
                ),
            )
        )
    if first_sailed is not None:
        deadline = first_sailed.date() + timedelta(days=lc.presentation_days)
        if sub.submitted_on > deadline:
            out.append(
                SubmissionWarning(
                    code="late_presentation",
                    message=copy.BANK_SUBMISSIONS["late_presentation"].format(
                        days=lc.presentation_days, deadline=deadline.isoformat()
                    ),
                )
            )
    return out
