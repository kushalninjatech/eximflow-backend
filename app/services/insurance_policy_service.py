"""Insurance policies: marine open covers, single-voyage policies and credit policies (ADR 0354).

Commercial terms, so finance data: `finance:read` to read, `finance:write` to write. The status is
computed on read from the validity dates and today in the workspace's time zone. Usage (declared
total and count, open claims) comes from `InsurancePolicyRepository.usage`, which the declarations
ticket and E09 fill; until then it is zero. Events carry the number, kind and status, never
amounts; audit entries carry the terms.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction, PartyRole
from app.core.diff import changes_between
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.insurance_constants import (
    MARINE_KINDS,
    SUBJECT,
    BuyerLimitStatus,
    PolicyKind,
    PolicyStatus,
    compute_status,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.insurance import InsuranceBuyerLimit, InsurancePolicy
from app.models.party import Party
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.identity import TenantRepository
from app.repositories.insurance import InsurancePolicyRepository, LimitRow, PolicyUsage
from app.schemas.insurance import (
    BuyerLimitIn,
    BuyerLimitRead,
    CreditTerms,
    CreditTermsIn,
    CreditTermsRead,
    InsurancePolicyCreate,
    InsurancePolicyRead,
    InsurancePolicyUpdate,
    MarineTerms,
    Money,
)
from app.schemas.pagination import Page
from app.services.payments.money import fits_minor_unit
from app.services.payments_support import tenant_today
from app.services.record_support import ensure_can_see_archived
from app.services.subject_access import ensure_not_archived
from app.validators.iso import validate_currency

_AUDITED = (
    "policy_no",
    "insurer_party_id",
    "insurer_name",
    "broker_name",
    "currency",
    "valid_from",
    "valid_to",
    "marine",
    "credit",
    "notes",
)


@dataclass(frozen=True)
class InsuranceRepositories:
    policies: InsurancePolicyRepository
    tenants: TenantRepository
    audit: AuditRepository
    events: EventRepository


def _unprocessable(code: str, **params: str) -> UnprocessableError:
    return UnprocessableError(
        copy.INSURANCE_POLICIES[code].format(**params), details={"code": code}
    )


def _credit_core(credit: CreditTermsIn | CreditTerms) -> dict[str, Any]:
    return CreditTerms.model_validate(credit.model_dump(exclude={"buyer_limits"})).model_dump(
        mode="json"
    )


def check_terms(
    *,
    kind: PolicyKind,
    currency: str,
    marine: MarineTerms | None,
    credit: CreditTerms | CreditTermsIn | None,
    limits: Sequence[Money] = (),
) -> None:
    """The terms block must match the kind (422 `policy_terms_mismatch`), and every amount must be
    in the policy currency (422 `policy_currency_mismatch`) and fit its minor unit."""
    wants_marine = kind in MARINE_KINDS
    if (marine is not None) != wants_marine or (credit is not None) == wants_marine:
        raise _unprocessable("policy_terms_mismatch")
    moneys: builtins.list[Money] = [*limits]
    amounts: builtins.list[Decimal] = []
    if marine is not None:
        moneys += [
            m for m in (marine.per_shipment_limit, marine.annual_limit, marine.min_premium) if m
        ]
        if marine.deductible.amount is not None:
            amounts.append(marine.deductible.amount)
    if credit is not None and credit.discretionary_limit is not None:
        moneys.append(credit.discretionary_limit)
    if any(m.currency != currency for m in moneys):
        raise _unprocessable("policy_currency_mismatch", currency=currency)
    if any(not fits_minor_unit(m.amount, currency) for m in moneys) or any(
        not fits_minor_unit(a, currency) for a in amounts
    ):
        raise _unprocessable("amount_precision", currency=currency)


def _limit_money(row: InsuranceBuyerLimit) -> Money:
    return Money(amount=row.limit_amount, currency=row.limit_currency)


class InsurancePolicyService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: InsuranceRepositories,
        *,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._permissions = permissions

    # ================================================================ writes

    async def create(self, data: InsurancePolicyCreate) -> InsurancePolicyRead:
        self._check_currency(data.currency)
        if data.valid_to < data.valid_from:
            raise _unprocessable("policy_dates")
        limits = data.credit.buyer_limits if data.credit is not None else []
        check_terms(
            kind=data.kind,
            currency=data.currency,
            marine=data.marine,
            credit=data.credit,
            limits=[b.limit for b in limits],
        )
        insurer_name = await self._insurer_name(data.insurer_party_id, data.insurer_name)
        await self._ensure_buyers(limits)
        await self._ensure_number_free(data.policy_no)
        policy = InsurancePolicy(
            id=new_id(),
            tenant_id=self._ctx.tenant_id,
            kind=data.kind.value,
            policy_no=data.policy_no,
            insurer_party_id=data.insurer_party_id,
            insurer_name=insurer_name,
            broker_name=data.broker_name,
            currency=data.currency,
            valid_from=data.valid_from,
            valid_to=data.valid_to,
            marine=data.marine.model_dump(mode="json") if data.marine else None,
            credit=_credit_core(data.credit) if data.credit else None,
            notes=data.notes,
            version=1,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
        )
        policy = await self._r.policies.add(policy)
        await self._r.policies.flush()
        if limits:
            await self._r.policies.replace_limits(policy.id, self._limit_rows(policy.id, limits))
        read = await self._fresh(policy)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=policy.id,
            summary=copy.INSURANCE_POLICIES["created"].format(
                policy_no=policy.policy_no, insurer=policy.insurer_name
            )[:500],
            changes=changes_between({}, _snapshot(read)),
        )
        await self._event(policy, "insurance_policy.created", read.status)
        return read

    async def update(
        self, policy_id: uuid.UUID, data: InsurancePolicyUpdate, *, expected_version: int
    ) -> InsurancePolicyRead:
        policy = await self._writable(policy_id)
        ensure_version(expected_version, policy.version)
        before = (await self._reads([policy]))[0]
        sent = data.model_fields_set
        policy_no = data.policy_no if "policy_no" in sent and data.policy_no else policy.policy_no
        currency = data.currency if "currency" in sent and data.currency else policy.currency
        valid_from = (
            data.valid_from if "valid_from" in sent and data.valid_from else policy.valid_from
        )
        valid_to = data.valid_to if "valid_to" in sent and data.valid_to else policy.valid_to
        if "currency" in sent:
            self._check_currency(currency)
        if valid_to < valid_from:
            raise _unprocessable("policy_dates")
        kind = PolicyKind(policy.kind)
        marine = data.marine if "marine" in sent else _stored_marine(policy)
        new_limits: builtins.list[BuyerLimitIn] | None = None
        if "credit" in sent:
            credit: CreditTerms | CreditTermsIn | None = data.credit
            # Omitted `buyer_limits` keeps the stored rows; a sent `[]` clears them.
            if data.credit is not None and "buyer_limits" in data.credit.model_fields_set:
                new_limits = data.credit.buyer_limits
        else:
            credit = CreditTerms.model_validate(policy.credit) if policy.credit else None
        if new_limits is not None:
            limit_moneys = [b.limit for b in new_limits]
        elif credit is not None:
            stored = (await self._r.policies.limits([policy.id])).get(policy.id, [])
            limit_moneys = [_limit_money(r.limit) for r in stored]
        else:
            limit_moneys = []
        check_terms(kind=kind, currency=currency, marine=marine, credit=credit, limits=limit_moneys)
        if "insurer_party_id" in sent or "insurer_name" in sent:
            party_id = (
                data.insurer_party_id if "insurer_party_id" in sent else policy.insurer_party_id
            )
            name = data.insurer_name if "insurer_name" in sent else None
            if "insurer_party_id" in sent and party_id is not None:
                policy.insurer_name = await self._insurer_name(party_id, name)
            elif name is not None:
                policy.insurer_name = name
            policy.insurer_party_id = party_id
        if policy_no != policy.policy_no:
            await self._ensure_number_free(policy_no, excluding=policy.id)
        if new_limits is not None:
            await self._ensure_buyers(new_limits)
        policy.policy_no = policy_no
        policy.currency = currency
        policy.valid_from = valid_from
        policy.valid_to = valid_to
        if "broker_name" in sent:
            policy.broker_name = data.broker_name
        if "notes" in sent:
            policy.notes = data.notes
        if "marine" in sent:
            policy.marine = marine.model_dump(mode="json") if marine else None
        if "credit" in sent:
            policy.credit = _credit_core(credit) if credit else None
            if new_limits is not None:
                await self._r.policies.replace_limits(
                    policy.id, self._limit_rows(policy.id, new_limits)
                )
            elif credit is None:
                await self._r.policies.replace_limits(policy.id, [])
        await self._r.policies.flush()
        after = await self._fresh(policy)
        changes = changes_between(_snapshot(before), _snapshot(after))
        if not changes:
            return after
        policy.version += 1
        policy.updated_by = self._ctx.actor_id
        after = await self._fresh(policy)
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=policy.id,
            summary=copy.INSURANCE_POLICIES["updated"].format(policy_no=policy.policy_no)[:500],
            changes=changes,
        )
        await self._event(policy, "insurance_policy.updated", after.status, fields=sorted(changes))
        return after

    async def archive(self, policy_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive, not delete (ADR 0074). 409 `policy_in_use` while a live declaration is under
        it (#252)."""
        policy = await self._writable(policy_id)
        ensure_version(expected_version, policy.version)
        # --- #252 insurance declarations
        in_use = await self._r.policies.live_declarations(policy.id)
        if in_use:
            raise ConflictError(
                copy.INSURANCE_DECLARATIONS["policy_in_use"].format(
                    policy_no=policy.policy_no, count=in_use
                ),
                details={"code": "policy_in_use", "count": in_use},
            )
        # --- end #252
        await self._set_archived(policy, clock.now())

    async def restore(self, policy_id: uuid.UUID) -> InsurancePolicyRead:
        ensure_can_see_archived(self._permissions, True)
        policy = await self._r.policies.get_one(policy_id, lock=True)
        if policy is None:
            raise NotFoundError(copy.INSURANCE_POLICIES["not_found"])
        if policy.archived_at is None:
            raise BadRequestError(copy.ARCHIVE["not_archived"])
        await self._ensure_number_free(policy.policy_no, excluding=policy.id)
        return await self._set_archived(policy, None)

    async def _set_archived(
        self, policy: InsurancePolicy, at: datetime | None
    ) -> InsurancePolicyRead:
        before = policy.archived_at.isoformat() if policy.archived_at else None
        policy.archived_at = at
        policy.version += 1
        policy.updated_by = self._ctx.actor_id
        read = await self._fresh(policy)
        archived = at is not None
        await self._r.audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            subject_type=SUBJECT,
            subject_id=policy.id,
            summary=copy.INSURANCE_POLICIES["archived" if archived else "restored"].format(
                policy_no=policy.policy_no
            )[:500],
            changes={"archived_at": {"from": before, "to": at.isoformat() if at else None}},
        )
        await self._event(
            policy,
            "insurance_policy.archived" if archived else "insurance_policy.restored",
            read.status,
        )
        return read

    # ================================================================ reads

    async def get(self, policy_id: uuid.UUID) -> InsurancePolicyRead:
        policy = await self._r.policies.get_one(policy_id)
        if policy is None:
            raise NotFoundError(copy.INSURANCE_POLICIES["not_found"])
        return (await self._reads([policy]))[0]

    async def list(
        self,
        *,
        q: str | None,
        kind: PolicyKind | None,
        status: PolicyStatus | None,
        include_archived: bool = False,
        cursor: str | None,
        limit: int | None,
    ) -> Page[InsurancePolicyRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        today = await self._today()
        rows, next_cursor = await self._r.policies.search(
            q=q,
            kind=kind,
            status=status,
            today=today,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows, today), next_cursor=next_cursor)

    # ================================================================ helpers

    async def _today(self) -> date:
        return tenant_today(await self._r.tenants.get(self._ctx.tenant_id))

    async def _fresh(self, policy: InsurancePolicy) -> InsurancePolicyRead:
        await self._r.policies.flush()
        await self._r.policies.refresh(policy)
        return (await self._reads([policy]))[0]

    async def _reads(
        self, rows: Sequence[InsurancePolicy], today: date | None = None
    ) -> builtins.list[InsurancePolicyRead]:
        if not rows:
            return []
        today = today or await self._today()
        ids = [r.id for r in rows]
        usage = await self._r.policies.usage(ids)
        limits = await self._r.policies.limits(ids)
        return [_read(r, today, usage[r.id], limits.get(r.id, [])) for r in rows]

    async def _writable(self, policy_id: uuid.UUID) -> InsurancePolicy:
        """Order of answers (ADR 0074): 404, archived (409), then the version."""
        policy = await self._r.policies.get_one(policy_id, lock=True)
        if policy is None:
            raise NotFoundError(copy.INSURANCE_POLICIES["not_found"])
        ensure_not_archived(policy.archived_at)
        return policy

    @staticmethod
    def _check_currency(currency: str) -> None:
        if not validate_currency(currency, tradable=True).ok:
            raise _unprocessable("policy_currency_invalid")

    async def _ensure_number_free(
        self, policy_no: str, *, excluding: uuid.UUID | None = None
    ) -> None:
        if await self._r.policies.live_by_number(policy_no, excluding=excluding) is not None:
            raise ConflictError(
                copy.INSURANCE_POLICIES["policy_no_taken"].format(policy_no=policy_no),
                details={"code": "policy_no_taken", "policy_no": policy_no},
            )

    async def _insurer_name(self, party_id: uuid.UUID | None, name: str | None) -> str:
        if party_id is None:
            if name is None:
                raise _unprocessable("insurer_required")
            return name
        party = (await self._r.policies.live_parties([party_id])).get(party_id)
        if party is None or PartyRole.INSURER.value not in party.roles:
            raise _unprocessable("insurer_party_invalid")
        return name or _party_name(party)

    async def _ensure_buyers(self, limits: Sequence[BuyerLimitIn]) -> None:
        wanted = {b.party_id for b in limits}
        if wanted and set(await self._r.policies.live_parties(list(wanted))) != wanted:
            raise _unprocessable("buyer_not_found")

    def _limit_rows(
        self, policy_id: uuid.UUID, limits: Sequence[BuyerLimitIn]
    ) -> builtins.list[InsuranceBuyerLimit]:
        return [
            InsuranceBuyerLimit(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                policy_id=policy_id,
                party_id=b.party_id,
                limit_amount=b.limit.amount,
                limit_currency=b.limit.currency,
                status=b.status.value,
                valid_to=b.valid_to,
            )
            for b in limits
        ]

    async def _event(
        self, policy: InsurancePolicy, type_: str, status: PolicyStatus, **extra: Any
    ) -> None:
        # No amounts in events: the activity feed is workspace-wide.
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=policy.id,
            payload={
                "label": copy.INSURANCE_POLICY_EVENTS[type_],
                "policy_no": policy.policy_no,
                "kind": policy.kind,
                "status": status.value,
                **extra,
            },
        )


def _party_name(party: Party) -> str:
    return party.display_name or party.legal_name


def _stored_marine(policy: InsurancePolicy) -> MarineTerms | None:
    return MarineTerms.model_validate(policy.marine) if policy.marine else None


def _snapshot(read: InsurancePolicyRead) -> dict[str, Any]:
    return read.model_dump(mode="json", include=set(_AUDITED))


def _read(
    p: InsurancePolicy, today: date, usage: PolicyUsage, limits: Sequence[LimitRow]
) -> InsurancePolicyRead:
    credit = None
    if p.credit is not None:
        credit = CreditTermsRead.model_validate(
            {
                **p.credit,
                "buyer_limits": [
                    BuyerLimitRead(
                        id=row.limit.id,
                        party_id=row.limit.party_id,
                        party_name=row.party_name,
                        country=row.country,
                        limit=_limit_money(row.limit),
                        status=BuyerLimitStatus(row.limit.status),
                        valid_to=row.limit.valid_to,
                    )
                    for row in limits
                ],
            }
        )
    return InsurancePolicyRead(
        id=p.id,
        kind=PolicyKind(p.kind),
        policy_no=p.policy_no,
        insurer_party_id=p.insurer_party_id,
        insurer_name=p.insurer_name,
        broker_name=p.broker_name,
        currency=p.currency,
        valid_from=p.valid_from,
        valid_to=p.valid_to,
        status=compute_status(today, p.valid_from, p.valid_to),
        marine=_stored_marine(p),
        credit=credit,
        notes=p.notes,
        declared_total=Money(amount=usage.declared_total, currency=p.currency),
        declarations_count=usage.declarations_count,
        open_claims_count=usage.open_claims_count,
        version=p.version,
        archived_at=p.archived_at,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )
