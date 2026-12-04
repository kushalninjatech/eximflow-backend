"""Commission agreements with sales representatives, and picking the one that applies to a sales
order (ADR 0411).

A sales representative is a party with the role `agent`. An agreement covers some buyers and/or
destination countries (empty = all) between `valid_from` and `valid_to`, and says what the
commission is calculated on: a rate (percent) of the FOB or invoice value, or a fixed amount (and
currency) per unit or per order. Agreements are master data (`master:read` / `master:write`).

Their terms are finance-sensitive. They follow the one field policy (ADR 0145) on sales orders:
a reader who can't see both costs and margins there reads `rate_pct` and `amount` as null and may
not create, change or archive agreements (403 `costs_hidden`). Audit entries record that a term
changed, never its values (the record history has no hiding rule for agreements), and events carry
no terms.

Accruing and paying commissions is the commissions-payable ticket's job; this module only records
the contract and the order's link to it.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from app.core import clock, copy
from app.core.access_policy import (
    HIDDEN_CHANGE,
    AccessPolicy,
    FieldClass,
    SensitiveResource,
    field_visible,
)
from app.core.constants import AuditAction, PartyRole
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.order_constants import (
    COMMISSION_RATE_BASES,
    CommissionAgreementStatus,
    CommissionBasis,
)
from app.core.tenancy import TenantContext
from app.models.commission import COMMISSION_AGREEMENT_SUBJECT, CommissionAgreement
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.commission import CommissionAgreementRepository
from app.schemas.commission import (
    AgreementCandidate,
    CommissionAgreementCreate,
    CommissionAgreementRead,
    CommissionAgreementUpdate,
    CommissionWarning,
)
from app.schemas.pagination import Page
from app.services.order_support import costs_hidden_error
from app.services.payments.money import fits_minor_unit
from app.validators.iso import validate_country, validate_currency

SUBJECT = COMMISSION_AGREEMENT_SUBJECT
# Terms: what the commission is worth. Hidden from readers without cost and margin visibility.
TERM_FIELDS = ("rate_pct", "amount", "currency")
_AUDITED = (
    "name",
    "scope_buyer_ids",
    "scope_countries",
    "basis",
    "rate_pct",
    "amount",
    "currency",
    "earned_on",
    "valid_from",
    "valid_to",
    "status",
    "notes",
)
HUNDRED = Decimal(100)


# ================================================================ pure rules


class AgreementScope(Protocol):
    """What decides whether an agreement covers an order (an ORM row or a test double)."""

    @property
    def id(self) -> uuid.UUID: ...
    @property
    def agent_id(self) -> uuid.UUID: ...
    @property
    def status(self) -> str: ...
    @property
    def scope_buyer_ids(self) -> Sequence[uuid.UUID]: ...
    @property
    def scope_countries(self) -> Sequence[str]: ...
    @property
    def valid_from(self) -> date: ...
    @property
    def valid_to(self) -> date | None: ...


def covers(
    agreement: AgreementScope, *, buyer_id: uuid.UUID, country: str | None, on: date
) -> bool:
    """Active, in its dates (both ends inclusive), the buyer in scope (or no buyer listed) and the
    destination in scope (or no country listed; an unknown destination matches only then)."""
    if agreement.status != CommissionAgreementStatus.ACTIVE.value:
        return False
    if on < agreement.valid_from or (agreement.valid_to is not None and on > agreement.valid_to):
        return False
    if agreement.scope_buyer_ids and buyer_id not in agreement.scope_buyer_ids:
        return False
    countries = [c.strip().upper() for c in agreement.scope_countries]
    return not countries or (country is not None and country.upper() in countries)


def matching[A: AgreementScope](
    agreements: Iterable[A], *, buyer_id: uuid.UUID, country: str | None, on: date
) -> builtins.list[A]:
    return [a for a in agreements if covers(a, buyer_id=buyer_id, country=country, on=on)]


def basis_problem(
    basis: CommissionBasis,
    *,
    rate_pct: Decimal | None,
    amount: Decimal | None,
    currency: str | None,
) -> str | None:
    """The copy key when the fields don't fit the basis: a value basis takes a rate and nothing
    else, a fixed basis an amount and its currency and no rate. None when they fit."""
    if basis in COMMISSION_RATE_BASES:
        ok = rate_pct is not None and amount is None and currency is None
        return None if ok else "rate_needed"
    ok = rate_pct is None and amount is not None and currency is not None
    return None if ok else "amount_needed"


def order_date(*, pi_date: date | None, created_on: date) -> date:
    """The date an order is matched on: its proforma invoice date, else the day it was created."""
    return pi_date or created_on


# ================================================================ service


@dataclass(frozen=True)
class CommissionRepositories:
    agreements: CommissionAgreementRepository
    audit: AuditRepository
    events: EventRepository


@dataclass(frozen=True)
class OrderAgentPick:
    """The representative and agreement to put on an order, and what the person should know."""

    agent_id: uuid.UUID
    agent_name: str
    commission_agreement_id: uuid.UUID | None
    warnings: builtins.list[CommissionWarning] = field(default_factory=list)


class OrderAgentPicker(Protocol):
    """What the sales order service needs to set an order's representative."""

    async def pick_for_order(
        self,
        agent_id: uuid.UUID,
        *,
        buyer_id: uuid.UUID,
        on: date,
        explicit_id: uuid.UUID | None = None,
    ) -> OrderAgentPick: ...


def _unprocessable(code: str, key: str | None = None, **params: str) -> UnprocessableError:
    return UnprocessableError(
        copy.COMMISSIONS[key or code].format(**params), details={"code": code}
    )


def _not_found(agreement_id: uuid.UUID) -> NotFoundError:
    return NotFoundError(
        copy.COMMISSIONS["agreement_not_found"],
        context={"agreement_id": str(agreement_id)},
        details={"code": "agreement_not_found"},
    )


def _plain(value: object) -> object:
    if isinstance(value, Decimal):
        # 2.5000 from the database and 2.5 from a request are one rate.
        return f"{value.normalize():f}"
    if isinstance(value, list):
        return [str(v) for v in value]
    if value is not None and not isinstance(value, str):
        return str(value)
    return value


def _snapshot(a: CommissionAgreement) -> dict[str, Any]:
    return {name: _plain(getattr(a, name)) for name in _AUDITED}


def _masked(changes: dict[str, Any]) -> dict[str, Any]:
    """Audit changes with every term's values replaced by "changed" (ADR 0411)."""
    return {k: (dict(HIDDEN_CHANGE) if k in TERM_FIELDS else v) for k, v in changes.items()}


class CommissionAgreementService:
    def __init__(
        self, ctx: TenantContext, repos: CommissionRepositories, *, policy: AccessPolicy
    ) -> None:
        self._ctx = ctx
        self._r = repos
        self._policy = policy

    @property
    def hidden_fields(self) -> builtins.list[FieldClass]:
        """The field classes the terms follow (cost and margin on sales orders, ADR 0145 policy)
        that are hidden from this reader."""
        return [
            c
            for c in (FieldClass.COST, FieldClass.MARGIN)
            if not field_visible(self._policy, c, SensitiveResource.SALES_ORDER)
        ]

    @property
    def terms_visible(self) -> bool:
        """Commission is a cost of the sale that shows its margin: visible to readers who see both
        costs and margins on sales orders (ADR 0145 policy)."""
        return not self.hidden_fields

    def _ensure_may_write(self) -> None:
        if not self.terms_visible:
            raise costs_hidden_error()

    # ------------------------------------------------------------ reads

    async def list(
        self,
        *,
        agent_id: uuid.UUID | None = None,
        statuses: builtins.list[CommissionAgreementStatus] | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[CommissionAgreementRead]:
        rows, next_cursor = await self._r.agreements.search(
            agent_id=agent_id,
            statuses=[s.value for s in statuses] if statuses else None,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, agreement_id: uuid.UUID) -> CommissionAgreementRead:
        return (await self._reads([await self._require(agreement_id)]))[0]

    # ------------------------------------------------------------ writes

    async def create(self, data: CommissionAgreementCreate) -> CommissionAgreementRead:
        self._ensure_may_write()
        agent = await self._agent(data.agent_id)
        values = await self._checked(
            basis=data.basis,
            rate_pct=data.rate_pct,
            amount=data.amount,
            currency=data.currency,
            valid_from=data.valid_from,
            valid_to=data.valid_to,
            buyer_ids=data.scope_buyer_ids,
            countries=data.scope_countries,
        )
        agreement = CommissionAgreement(
            tenant_id=self._ctx.tenant_id,
            agent_id=data.agent_id,
            name=data.name,
            earned_on=data.earned_on.value,
            status=data.status.value,
            notes=data.notes,
            created_by=self._ctx.actor_id,
            updated_by=self._ctx.actor_id,
            **values,
        )
        await self._r.agreements.add(agreement)
        await self._r.agreements.refresh(agreement)
        changes = {k: {"from": None, "to": v} for k, v in _snapshot(agreement).items()}
        await self._log(
            agreement,
            action=AuditAction.CREATE,
            summary=copy.COMMISSIONS["created"].format(name=agreement.name, representative=agent),
            event="commission_agreement.created",
            changes=_masked(changes),
        )
        return await self.get(agreement.id)

    async def update(
        self, agreement_id: uuid.UUID, data: CommissionAgreementUpdate, *, expected_version: int
    ) -> CommissionAgreementRead:
        self._ensure_may_write()
        agreement = await self._require(agreement_id, lock=True)
        ensure_version(expected_version, agreement.version)
        sent = data.model_fields_set
        basis = data.basis if "basis" in sent and data.basis else CommissionBasis(agreement.basis)
        # Moving between a rate and a fixed amount drops the old kind's terms unless re-sent.
        switched = (basis in COMMISSION_RATE_BASES) != (
            CommissionBasis(agreement.basis) in COMMISSION_RATE_BASES
        )

        def term(name: str) -> Any:
            if name in sent:
                return getattr(data, name)
            return None if switched else getattr(agreement, name)

        values = await self._checked(
            basis=basis,
            rate_pct=term("rate_pct"),
            amount=term("amount"),
            currency=term("currency"),
            valid_from=data.valid_from if data.valid_from else agreement.valid_from,
            valid_to=data.valid_to if "valid_to" in sent else agreement.valid_to,
            buyer_ids=(
                data.scope_buyer_ids
                if data.scope_buyer_ids is not None
                else list(agreement.scope_buyer_ids)
            ),
            countries=(
                data.scope_countries
                if data.scope_countries is not None
                else list(agreement.scope_countries)
            ),
            check_buyers="scope_buyer_ids" in sent,
        )
        before = _snapshot(agreement)
        for name, value in values.items():
            setattr(agreement, name, value)
        if data.name is not None:
            agreement.name = data.name
        if data.earned_on is not None:
            agreement.earned_on = data.earned_on.value
        if data.status is not None:
            agreement.status = data.status.value
        if "notes" in sent:
            agreement.notes = data.notes
        changes = {
            k: {"from": before[k], "to": v}
            for k, v in _snapshot(agreement).items()
            if before[k] != v
        }
        if not changes:
            return await self.get(agreement.id)
        agreement.version += 1
        agreement.updated_by = self._ctx.actor_id
        await self._r.agreements.flush()
        await self._r.agreements.refresh(agreement)
        await self._log(
            agreement,
            action=AuditAction.UPDATE,
            summary=copy.COMMISSIONS["updated"].format(name=agreement.name),
            event="commission_agreement.updated",
            changes=_masked(changes),
            fields=sorted(changes),
        )
        return await self.get(agreement.id)

    async def archive(self, agreement_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive (ADR 0074); refused (409 `agreement_in_use`) while an open order uses it."""
        self._ensure_may_write()
        agreement = await self._require(agreement_id, lock=True)
        refs = await self._r.agreements.open_orders_using(agreement.id)
        if refs:
            raise ConflictError(
                copy.COMMISSIONS["agreement_in_use"].format(refs=", ".join(refs)),
                details={"code": "agreement_in_use", "sales_orders": refs},
            )
        ensure_version(expected_version, agreement.version)
        at = clock.now()
        agreement.archived_at = at
        agreement.version += 1
        agreement.updated_by = self._ctx.actor_id
        await self._r.agreements.flush()
        await self._log(
            agreement,
            action=AuditAction.ARCHIVE,
            summary=copy.COMMISSIONS["archived"].format(name=agreement.name),
            event="commission_agreement.archived",
            changes={"archived_at": {"from": None, "to": at.isoformat()}},
        )

    # ------------------------------------------------------------ orders

    async def pick_for_order(
        self,
        agent_id: uuid.UUID,
        *,
        buyer_id: uuid.UUID,
        on: date,
        explicit_id: uuid.UUID | None = None,
    ) -> OrderAgentPick:
        """The representative to put on an order and the agreement that applies.

        An explicit agreement must be this representative's and cover the order (else 422
        `agreement_not_applicable`). Otherwise the one active agreement covering the order's
        buyer, destination (the buyer's country) and date applies; several are 409
        `agreement_ambiguous` with the candidates; none sets no agreement, with a warning.

        The agreements read are locked FOR SHARE until the order's transaction ends, so an
        archive (which locks the agreement FOR UPDATE, then looks for open orders using it)
        either waits and then sees this order (409 `agreement_in_use`), or commits first and
        the archived agreement is no longer found here: an open order never points at an
        archived agreement."""
        name = await self._agent(agent_id)
        # An archived buyer still has a country: its orders keep matching country-scoped
        # agreements.
        parties = await self._r.agreements.parties([buyer_id], include_archived=True)
        buyer = parties.get(buyer_id)
        country = buyer.country if buyer is not None else None
        if explicit_id is not None:
            agreement = await self._r.agreements.get_one(explicit_id, share=True)
            if agreement is None:
                raise _not_found(explicit_id)
            if agreement.agent_id != agent_id or not covers(
                agreement, buyer_id=buyer_id, country=country, on=on
            ):
                raise _unprocessable("agreement_not_applicable", agreement=agreement.name)
            return OrderAgentPick(agent_id, name, agreement.id)
        found = matching(
            await self._r.agreements.active_for_agent(agent_id, share=True),
            buyer_id=buyer_id,
            country=country,
            on=on,
        )
        if len(found) > 1:
            candidates = [
                AgreementCandidate(
                    id=a.id, name=a.name, valid_from=a.valid_from, valid_to=a.valid_to
                ).model_dump(mode="json")
                for a in found
            ]
            raise ConflictError(
                copy.COMMISSIONS["agreement_ambiguous"].format(name=name),
                details={"code": "agreement_ambiguous", "candidates": candidates},
            )
        if found:
            return OrderAgentPick(agent_id, name, found[0].id)
        warning = CommissionWarning(
            code="no_agreement", message=copy.COMMISSIONS["no_agreement"].format(name=name)
        )
        return OrderAgentPick(agent_id, name, None, [warning])

    # ------------------------------------------------------------ helpers

    async def _require(self, agreement_id: uuid.UUID, *, lock: bool = False) -> CommissionAgreement:
        agreement = await self._r.agreements.get_one(agreement_id, lock=lock)
        if agreement is None:
            raise _not_found(agreement_id)
        return agreement

    async def _agent(self, agent_id: uuid.UUID) -> str:
        """The representative's name; 422 when the party is missing or isn't one."""
        party = (await self._r.agreements.parties([agent_id])).get(agent_id)
        if party is None:
            raise _unprocessable("agent_not_found")
        if PartyRole.AGENT.value not in party.roles:
            raise _unprocessable("party_role_mismatch", name=party.name)
        return party.name

    async def _checked(
        self,
        *,
        basis: CommissionBasis,
        rate_pct: Decimal | None,
        amount: Decimal | None,
        currency: str | None,
        valid_from: date,
        valid_to: date | None,
        buyer_ids: Sequence[uuid.UUID],
        countries: Sequence[str],
        check_buyers: bool = True,
    ) -> dict[str, Any]:
        """The basis, terms, dates and scope as stored, or 422 with the ticket's codes."""
        problem = basis_problem(basis, rate_pct=rate_pct, amount=amount, currency=currency)
        if problem is not None:
            label = copy.COMMISSION_BASIS_LABELS[basis.value]
            raise _unprocessable("basis_fields_invalid", problem, basis=label)
        if rate_pct is not None and not (0 < rate_pct <= HUNDRED):
            raise _unprocessable("basis_fields_invalid", "rate_range")
        code: str | None = None
        if currency is not None:
            checked = validate_currency(currency)
            if not checked.ok or checked.value is None:
                raise _unprocessable("currency_invalid")
            code = checked.value
        if amount is not None:
            if amount <= 0:
                raise _unprocessable("basis_fields_invalid", "amount_range")
            # A per-order amount is money in its currency; a per-unit one may be finer (0.0150).
            if (
                basis is CommissionBasis.FIXED_PER_ORDER
                and code is not None
                and not fits_minor_unit(amount, code)
            ):
                raise _unprocessable("amount_precision", currency=code)
        if valid_to is not None and valid_to < valid_from:
            raise _unprocessable("agreement_dates")
        buyers = list(dict.fromkeys(buyer_ids))
        if check_buyers and buyers:
            parties = await self._r.agreements.parties(buyers)
            if any(
                b not in parties or PartyRole.CUSTOMER.value not in parties[b].roles for b in buyers
            ):
                raise _unprocessable("scope_buyer_invalid")
        alpha2: list[str] = []
        for raw in countries:
            result = validate_country(raw)
            if not result.ok or result.value is None:
                raise _unprocessable("scope_country_invalid", country=raw)
            if result.value not in alpha2:
                alpha2.append(result.value)
        return {
            "basis": basis.value,
            "rate_pct": rate_pct,
            "amount": amount,
            "currency": code,
            "valid_from": valid_from,
            "valid_to": valid_to,
            "scope_buyer_ids": buyers,
            "scope_countries": alpha2,
        }

    async def _log(
        self,
        agreement: CommissionAgreement,
        *,
        action: str,
        summary: str,
        event: str,
        changes: dict[str, Any],
        fields: builtins.list[str] | None = None,
    ) -> None:
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=agreement.id,
            summary=summary[:500],
            changes=changes,
        )
        payload: dict[str, Any] = {
            "name": agreement.name,
            "agent_id": str(agreement.agent_id),
            "status": agreement.status,
        }
        if fields is not None:
            payload["fields"] = fields
        await self._r.events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=agreement.id,
            payload=payload,
        )

    async def _reads(
        self, rows: Sequence[CommissionAgreement]
    ) -> builtins.list[CommissionAgreementRead]:
        names = await self._r.agreements.names(r.agent_id for r in rows)
        hidden = self.hidden_fields
        # The same flags as every other record with hidden fields (order_support._redact_header):
        # null terms are hidden, not empty.
        flags: dict[str, Any] = {"costs_visible": not hidden, "hidden_fields": hidden}
        if hidden:
            flags |= {"rate_pct": None, "amount": None}
        out: builtins.list[CommissionAgreementRead] = []
        for r in rows:
            read = CommissionAgreementRead.model_validate(r).model_copy(
                update={
                    "agent_name": names.get(r.agent_id),
                    "scope_countries": [c.strip() for c in r.scope_countries],
                    **flags,
                }
            )
            out.append(read)
        return out


__all__ = [
    "AgreementScope",
    "CommissionAgreementService",
    "CommissionRepositories",
    "OrderAgentPick",
    "OrderAgentPicker",
    "basis_problem",
    "covers",
    "matching",
    "order_date",
]
