"""The bank's own view of an export shipping bill (#884, RLS-01), recorded by a person.

One current confirmation per shipping bill: `PUT` creates it (no `If-Match`) or replaces it
(`If-Match` required), with an audit row (from/to on a replace) and an
`export_proceeds.bank_confirmed` event. The same body again writes nothing. The bill must be one
the countdown's detail route would show (same 404 rule). History lives in the audit log; a
confirmation is never deleted."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.core.constants import AuditAction, TradeDirection
from app.core.copy.export_proceeds import EXPORT_PROCEEDS
from app.core.copy.logistics_desk import DESK_LOGISTICS_MONTHS
from app.core.copy.proceeds_bank_confirmations import PROCEEDS_BANK_CONFIRMATIONS as COPY
from app.core.diff import changes_between
from app.core.exceptions import (
    NotFoundError,
    PreconditionRequiredError,
    UnprocessableError,
)
from app.core.export_proceeds_constants import (
    BANK_CONFIRMATION_SUBJECT,
    BANK_CONFIRMED,
    BankProceedsStatus,
)
from app.core.http import ensure_version, parse_if_match
from app.core.tenancy import TenantContext
from app.models.proceeds_bank_confirmation import ProceedsBankConfirmation
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.export_proceeds import DeclarationFact, ExportProceedsRepository
from app.repositories.identity import TenantRepository
from app.repositories.proceeds_bank_confirmation import ProceedsBankConfirmationRepository
from app.schemas.export_proceeds import (
    ProceedsBankConfirmationRead,
    ProceedsBankConfirmationWrite,
)
from app.services.payments_support import pack_for, tenant_today

_FIELDS = ("bank_status", "confirmed_on", "note")


@dataclass(frozen=True, slots=True)
class BankConfirmationResult:
    confirmation: ProceedsBankConfirmationRead
    created: bool


class ProceedsBankConfirmationService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: ProceedsBankConfirmationRepository,
        export_repo: ExportProceedsRepository,
        tenants: TenantRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._export = export_repo
        self._tenants = tenants
        self._audit = audit
        self._events = events

    # ------------------------------------------------------------------------- reads

    async def get(self, declaration_id: uuid.UUID) -> ProceedsBankConfirmationRead:
        await self._bill(declaration_id)
        row = await self._repo.get_for_declaration(declaration_id)
        if row is None:
            raise NotFoundError(
                COPY["bank_confirmation_not_found"],
                details={"code": "bank_confirmation_not_found"},
            )
        return _read(row)

    # ------------------------------------------------------------------------ writes

    async def put(
        self,
        declaration_id: uuid.UUID,
        data: ProceedsBankConfirmationWrite,
        *,
        if_match: str | None,
    ) -> BankConfirmationResult:
        bill, today = await self._bill(declaration_id)
        if data.confirmed_on > today:
            raise UnprocessableError(
                COPY["bank_confirmation_date"],
                details={"code": "bank_confirmation_date", "today": today.isoformat()},
            )
        row = await self._repo.get_for_declaration(declaration_id, lock=True)
        if row is None:
            return await self._create(bill, data)
        # A confirmation exists: replacing it needs the version the person last read.
        ensure_version(parse_if_match(if_match), row.version)
        before = _snapshot(row)
        after = {**before, **_values(data)}
        diff = changes_between(before, after)
        if not diff:
            return BankConfirmationResult(_read(row), created=False)
        row.bank_status = data.bank_status.value
        row.confirmed_on = data.confirmed_on
        row.note = data.note
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._repo.flush()
        await self._repo.refresh(row)
        await self._record(bill, row, AuditAction.UPDATE, diff)
        return BankConfirmationResult(_read(row), created=False)

    async def _create(
        self, bill: DeclarationFact, data: ProceedsBankConfirmationWrite
    ) -> BankConfirmationResult:
        entity_id = await self._repo.declaration_entity(bill.id)
        if entity_id is None:  # pragma: no cover - the bill was just read in the same scope
            raise _not_found()
        row = ProceedsBankConfirmation(
            tenant_id=self._ctx.tenant_id,
            entity_id=entity_id,
            customs_declaration_id=bill.id,
            bank_status=data.bank_status.value,
            confirmed_on=data.confirmed_on,
            note=data.note,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        if not await self._repo.insert(row):
            # Another request recorded the first confirmation meanwhile: replace it with If-Match.
            raise PreconditionRequiredError(
                COPY["already_recorded"], details={"code": "bank_confirmation_exists"}
            )
        await self._record(bill, row, AuditAction.CREATE, changes_between({}, _snapshot(row)))
        return BankConfirmationResult(_read(row), created=True)

    # ----------------------------------------------------------------------- helpers

    async def _bill(self, declaration_id: uuid.UUID) -> tuple[DeclarationFact, date]:
        """The shipping bill the countdown's detail route would show, else 404 (#865's rule)."""
        tenant = await self._tenants.get(self._ctx.tenant_id)
        scheme = pack_for(tenant).realisation_for(TradeDirection.EXPORT)
        if tenant is None or scheme is None:
            raise _not_found()
        bill = await self._export.declaration(
            declaration_id,
            country=tenant.country.strip().upper(),
            bank_field=scheme.declaration_bank_field,
        )
        if bill is None:
            raise _not_found()
        return bill, tenant_today(tenant)

    async def _record(
        self,
        bill: DeclarationFact,
        row: ProceedsBankConfirmation,
        action: AuditAction,
        changes: dict[str, Any],
    ) -> None:
        summary = COPY["audit_summary"].format(
            number=bill.number,
            status=COPY[f"status_{row.bank_status}"],
            date=_day(row.confirmed_on),
        )
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=BANK_CONFIRMATION_SUBJECT,
            subject_id=row.id,
            summary=summary[:300],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=BANK_CONFIRMED,
            subject_type=BANK_CONFIRMATION_SUBJECT,
            subject_id=row.id,
            payload={
                "declaration_id": str(bill.id),
                "bank_status": row.bank_status,
                "confirmed_on": row.confirmed_on.isoformat(),
                "label": COPY["event_label"],
            },
        )


def _values(data: ProceedsBankConfirmationWrite) -> dict[str, Any]:
    return {
        "bank_status": data.bank_status.value,
        "confirmed_on": data.confirmed_on.isoformat(),
        "note": data.note,
    }


def _snapshot(row: ProceedsBankConfirmation) -> dict[str, Any]:
    return {
        "bank_status": row.bank_status,
        "confirmed_on": row.confirmed_on.isoformat(),
        "note": row.note,
    }


def _read(row: ProceedsBankConfirmation) -> ProceedsBankConfirmationRead:
    return ProceedsBankConfirmationRead(
        declaration_id=row.customs_declaration_id,
        bank_status=BankProceedsStatus(row.bank_status),
        confirmed_on=row.confirmed_on,
        note=row.note,
        version=row.version,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _day(d: date) -> str:
    """ "10 Dec 2026", with the copy's month names (never the server's locale)."""
    return f"{d.day} {DESK_LOGISTICS_MONTHS[d.month - 1]} {d.year}"


def _not_found() -> NotFoundError:
    return NotFoundError(
        EXPORT_PROCEEDS["shipping_bill_not_found"], details={"code": "shipping_bill_not_found"}
    )
