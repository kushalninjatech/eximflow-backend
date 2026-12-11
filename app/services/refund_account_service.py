"""Refund account status on the company's own bank accounts (#880, SET-04).

Some authorities pay a programme's refund only into an account registered with them and validated
by their payment system (IN: IGST refunds into the ICEGATE incentive account, validated by PFMS).
The pack says which programmes (`IncentiveProgram.payout_account`); a person with `finance:write`
records what they saw on the portal. Nothing is read from the portal. Every status write is
audited, emits an event and re-evaluates the entity's open claims under those programmes in the
same transaction: an explicit `not_validated` account, with no `validated` one, blocks them.
"""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from app.core import copy
from app.core.constants import AuditAction
from app.core.copy.refund_accounts import REFUND_ACCOUNT_STATUS_LABELS, REFUND_ACCOUNTS
from app.core.exceptions import NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.payment_constants import IncentiveStatus
from app.core.refund_account_constants import REFUND_STATUS_CHANGED, RefundAccountStatus
from app.core.tenancy import TenantContext
from app.packs.base import CountryPack, IncentiveProgram, PayoutAccountRule
from app.packs.registry import get_pack
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import CompanyBankAccountRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository
from app.repositories.payments import IncentiveRepository
from app.schemas.company import CompanyBankAccountRead
from app.schemas.refund_accounts import PayoutAccountRuleRead, RefundAccountStatusUpdate
from app.services.bank_account_service import COMPANY_SUBJECT, BankAccountService
from app.services.entity_support import resolve_entity
from app.services.incentive_service import IncentiveService
from app.services.tenant_time import tenant_today

# Claims a refund account can still hold up: open, or filed and waiting to be paid.
OPEN_STATUSES = (
    IncentiveStatus.ELIGIBLE.value,
    IncentiveStatus.BLOCKED.value,
    IncentiveStatus.CLAIMED.value,
)
_FIELDS = ("refund_account_status", "refund_account_checked_on", "refund_account_note")


def _plain(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


class RefundAccountService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        accounts: CompanyBankAccountRepository,
        entities: LegalEntityRepository,
        tenants: TenantRepository,
        claims: IncentiveRepository,
        incentives: IncentiveService,
        bank: BankAccountService,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._accounts = accounts
        self._entities = entities
        self._tenants = tenants
        self._claims = claims
        self._incentives = incentives
        self._bank = bank
        self._audit = audit
        self._events = events

    async def set_status(
        self,
        account_id: uuid.UUID,
        data: RefundAccountStatusUpdate,
        *,
        expected_version: int,
    ) -> CompanyBankAccountRead:
        row = await self._accounts.get_live(account_id, lock=True)
        if row is None:
            raise NotFoundError(copy.BANK["account_not_found"])
        ensure_version(expected_version, row.version)
        programmes = await self._programmes(row.entity_id)
        if not programmes:
            raise UnprocessableError(
                REFUND_ACCOUNTS["not_in_pack"], details={"code": "refund_account_not_in_pack"}
            )
        if data.status is not RefundAccountStatus.NONE:
            rule = _rule_for(programmes, row.currency)
            if rule is None:
                first = programmes[0].payout_account
                assert first is not None
                raise UnprocessableError(
                    REFUND_ACCOUNTS["currency"].format(
                        currency=first.currency,
                        label=first.label,
                        account_currency=row.currency,
                    ),
                    details={"code": "refund_account_currency", "field": "status"},
                )
        today = tenant_today(await self._tenants.get(self._ctx.tenant_id))
        if data.checked_on is not None and data.checked_on > today:
            raise UnprocessableError(
                REFUND_ACCOUNTS["checked_on"].format(today=today.isoformat()),
                details={"code": "refund_account_checked_on", "field": "checked_on"},
            )
        before = {f: getattr(row, f) for f in _FIELDS}
        after = {
            "refund_account_status": data.status.value,
            "refund_account_checked_on": data.checked_on,
            "refund_account_note": data.note,
        }
        if before == after:  # the same body again: nothing to record
            return await self._bank.get_company(row.id)
        for field, value in after.items():
            setattr(row, field, value)
        row.version += 1
        row.updated_by = self._ctx.actor_id
        await self._accounts.flush()
        await self._accounts.refresh(row)
        status_label = REFUND_ACCOUNT_STATUS_LABELS[data.status.value]
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=COMPANY_SUBJECT,
            subject_id=row.id,
            summary=REFUND_ACCOUNTS["summary"].format(label=row.label, status=status_label)[:500],
            changes={
                f: {"from": _plain(before[f]), "to": _plain(after[f])}
                for f in _FIELDS
                if before[f] != after[f]
            },
        )
        await self._events.append(
            self._ctx,
            type=REFUND_STATUS_CHANGED,
            subject_type=COMPANY_SUBJECT,
            subject_id=row.id,
            payload={
                "status": data.status.value,
                "previous": before["refund_account_status"],
                "label": REFUND_ACCOUNTS["event_label"],
            },
        )
        claim_ids = await self._claims.open_for_entity(
            row.entity_id, [p.code for p in programmes], OPEN_STATUSES
        )
        await self._incentives.reevaluate(
            claim_ids,
            because=REFUND_ACCOUNTS["because"].format(label=row.label, status=status_label),
        )
        return await self._bank.get_company(row.id)

    async def account_changed(
        self, account_id: uuid.UUID, *, archived: bool
    ) -> builtins.list[uuid.UUID]:
        """An account's details changed (its refund status reset to `registered`) or it was
        archived: re-check the entity's open claims under the pack's programmes, in the same
        transaction (a not-validated sibling may now block them). Returns the claims changed."""
        row = await self._accounts.get(account_id)
        if row is None:
            return []
        programmes = await self._programmes(row.entity_id)
        if not programmes:
            return []
        claim_ids = await self._claims.open_for_entity(
            row.entity_id, [p.code for p in programmes], OPEN_STATUSES
        )
        key = "because_archived" if archived else "because_changed"
        return await self._incentives.reevaluate(
            claim_ids, because=REFUND_ACCOUNTS[key].format(label=row.label)
        )

    async def rules(self, entity_id: uuid.UUID | None) -> builtins.list[PayoutAccountRuleRead]:
        entity = await resolve_entity(self._entities, entity_id)
        out = []
        for program in await self._programmes(entity):
            rule = program.payout_account
            assert rule is not None
            out.append(
                PayoutAccountRuleRead(
                    programme_code=program.code,
                    programme_name=program.name,
                    label=rule.label,
                    authority=rule.authority,
                    where_to_check=rule.where_to_check,
                    currency=rule.currency,
                    sources=list(rule.sources),
                    accessed_on=rule.accessed_on,
                    verified=rule.verified,
                    verify=rule.verify,
                )
            )
        return out

    async def _programmes(self, entity_id: uuid.UUID) -> builtins.list[IncentiveProgram]:
        """The programmes of the entity's pack whose refund goes to a validated account."""
        entity = await self._entities.get(entity_id)
        pack: CountryPack = get_pack(entity.country if entity is not None else None)
        return [p for p in pack.incentive_programs if p.payout_account is not None]


def _rule_for(
    programmes: builtins.list[IncentiveProgram], currency: str
) -> PayoutAccountRule | None:
    for program in programmes:
        rule = program.payout_account
        if rule is not None and rule.currency in (None, currency):
            return rule
    return None
