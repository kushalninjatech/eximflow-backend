"""Commission agreements, hermetic (ADR 0411): which agreements cover an order (status, dates,
buyers, countries), which fields each basis takes, picking the agreement for an order, the
request schemas, terms hidden by the field policy, and the codes the service answers before
anything is written."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core import copy
from app.core.access_policy import AccessPolicy, FieldClass, HiddenField, SensitiveResource
from app.core.constants import ActorType, PartyRole, Role
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.order_constants import (
    CommissionAgreementStatus,
    CommissionBasis,
    CommissionEarnedOn,
)
from app.core.subjects import SubjectType, spec_for
from app.core.tenancy import TenantContext
from app.models.commission import CommissionAgreement
from app.repositories.commission import PartyFacts
from app.schemas.commission import (
    CommissionAgreementCreate,
    CommissionAgreementUpdate,
    SalesOrderAgentRead,
    SalesOrderAgentSet,
)
from app.services.commission_agreement_service import (
    CommissionAgreementService,
    CommissionRepositories,
    basis_problem,
    covers,
    matching,
    order_date,
)

BUYER = uuid.uuid4()
OTHER_BUYER = uuid.uuid4()
AGENT = uuid.uuid4()
ON = date(2027, 3, 15)


@dataclass
class Scope:
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    agent_id: uuid.UUID = AGENT
    status: str = "active"
    scope_buyer_ids: list[uuid.UUID] = field(default_factory=list)
    scope_countries: list[str] = field(default_factory=list)
    valid_from: date = date(2027, 1, 1)
    valid_to: date | None = None


# ---------------------------------------------------------------- covers


def test_an_agreement_without_scope_covers_every_buyer_and_country() -> None:
    assert covers(Scope(), buyer_id=BUYER, country="AE", on=ON)
    assert covers(Scope(), buyer_id=BUYER, country=None, on=ON)


@pytest.mark.parametrize("status", ["suspended", "ended"])
def test_only_active_agreements_cover(status: str) -> None:
    assert not covers(Scope(status=status), buyer_id=BUYER, country="AE", on=ON)


@pytest.mark.parametrize(
    ("valid_from", "valid_to", "on", "expected"),
    [
        (date(2027, 1, 1), None, date(2027, 1, 1), True),  # first day included
        (date(2027, 1, 1), None, date(2026, 12, 31), False),  # before it starts
        (date(2027, 1, 1), date(2027, 6, 30), date(2027, 6, 30), True),  # last day included
        (date(2027, 1, 1), date(2027, 6, 30), date(2027, 7, 1), False),  # after it ended
        (date(2027, 1, 1), None, date(2035, 1, 1), True),  # open-ended
    ],
)
def test_dates_are_inclusive_at_both_ends(
    valid_from: date, valid_to: date | None, on: date, expected: bool
) -> None:
    agreement = Scope(valid_from=valid_from, valid_to=valid_to)
    assert covers(agreement, buyer_id=BUYER, country="AE", on=on) is expected


def test_buyer_scope_lists_the_buyers_covered() -> None:
    agreement = Scope(scope_buyer_ids=[BUYER])
    assert covers(agreement, buyer_id=BUYER, country="DE", on=ON)
    assert not covers(agreement, buyer_id=OTHER_BUYER, country="DE", on=ON)


@pytest.mark.parametrize(
    ("country", "expected"), [("AE", True), ("om", True), ("DE", False), (None, False)]
)
def test_country_scope_lists_destinations_and_an_unknown_one_never_matches(
    country: str | None, expected: bool
) -> None:
    agreement = Scope(scope_countries=["AE", "SA", "OM"])
    assert covers(agreement, buyer_id=BUYER, country=country, on=ON) is expected


def test_buyer_and_country_scopes_must_both_hold() -> None:
    agreement = Scope(scope_buyer_ids=[BUYER], scope_countries=["AE"])
    assert covers(agreement, buyer_id=BUYER, country="AE", on=ON)
    assert not covers(agreement, buyer_id=BUYER, country="SA", on=ON)
    assert not covers(agreement, buyer_id=OTHER_BUYER, country="AE", on=ON)


def test_matching_keeps_only_the_agreements_that_cover_the_order() -> None:
    gcc = Scope(scope_countries=["AE", "SA"])
    europe = Scope(scope_countries=["DE"])
    ended = Scope(status="ended")
    assert matching([gcc, europe, ended], buyer_id=BUYER, country="AE", on=ON) == [gcc]


# ---------------------------------------------------------------- basis fields


@pytest.mark.parametrize("basis", [CommissionBasis.FOB_VALUE, CommissionBasis.INVOICE_VALUE])
def test_value_bases_take_a_rate_and_nothing_else(basis: CommissionBasis) -> None:
    rate = Decimal("2.5")
    assert basis_problem(basis, rate_pct=rate, amount=None, currency=None) is None
    assert basis_problem(basis, rate_pct=None, amount=None, currency=None) == "rate_needed"
    assert basis_problem(basis, rate_pct=rate, amount=Decimal(10), currency="USD") == "rate_needed"
    assert basis_problem(basis, rate_pct=rate, amount=None, currency="USD") == "rate_needed"


@pytest.mark.parametrize("basis", [CommissionBasis.FIXED_PER_UNIT, CommissionBasis.FIXED_PER_ORDER])
def test_fixed_bases_take_an_amount_and_currency_and_no_rate(basis: CommissionBasis) -> None:
    amount = Decimal("150")
    assert basis_problem(basis, rate_pct=None, amount=amount, currency="USD") is None
    assert basis_problem(basis, rate_pct=None, amount=amount, currency=None) == "amount_needed"
    assert basis_problem(basis, rate_pct=None, amount=None, currency="USD") == "amount_needed"
    assert (
        basis_problem(basis, rate_pct=Decimal(1), amount=amount, currency="USD") == "amount_needed"
    )


def test_an_order_is_matched_on_its_pi_date_else_the_day_it_was_created() -> None:
    assert order_date(pi_date=date(2027, 2, 1), created_on=date(2027, 1, 5)) == date(2027, 2, 1)
    assert order_date(pi_date=None, created_on=date(2027, 1, 5)) == date(2027, 1, 5)


# ---------------------------------------------------------------- schemas


def _create(**kw: Any) -> CommissionAgreementCreate:
    body: dict[str, Any] = {
        "agent_id": str(AGENT),
        "name": "GCC 2027",
        "scope_countries": ["ae", "SA"],
        "basis": "fob_value",
        "rate_pct": "2.5000",
        "valid_from": "2027-01-01",
    }
    body.update(kw)
    return CommissionAgreementCreate.model_validate(body)


def test_create_defaults_earned_on_payment_and_active() -> None:
    data = _create()
    assert data.earned_on is CommissionEarnedOn.PAYMENT_RECEIVED
    assert data.status is CommissionAgreementStatus.ACTIVE
    assert data.scope_countries == ["AE", "SA"]
    assert data.scope_buyer_ids == []


def test_create_refuses_unknown_fields_floats_and_five_decimals() -> None:
    with pytest.raises(ValidationError):
        _create(commission="2.5")
    with pytest.raises(ValidationError):
        _create(rate_pct=2.5)
    with pytest.raises(ValidationError):
        _create(rate_pct="2.12345")


def test_update_refuses_emptying_a_required_field() -> None:
    with pytest.raises(ValidationError, match="valid_from"):
        CommissionAgreementUpdate.model_validate({"valid_from": None})
    assert CommissionAgreementUpdate.model_validate({"valid_to": None}).valid_to is None


def test_setting_an_agent_needs_the_key_and_the_read_carries_warnings() -> None:
    with pytest.raises(ValidationError):
        SalesOrderAgentSet.model_validate({})
    assert SalesOrderAgentSet.model_validate({"agent_id": None}).agent_id is None
    assert "warnings" in SalesOrderAgentRead.model_fields
    assert {"agent_id", "agent_name", "commission_agreement_id"} <= set(
        SalesOrderAgentRead.model_fields
    )


def test_the_role_subject_and_copy_are_registered_without_saying_agent() -> None:
    assert PartyRole("agent") is PartyRole.AGENT
    spec = spec_for(SubjectType.COMMISSION_AGREEMENT)
    assert spec.read.value == "master:read"
    assert spec.write.value == "master:write"
    texts = [
        *copy.COMMISSIONS.values(),
        *copy.COMMISSION_BASIS_LABELS.values(),
        *copy.COMMISSION_EARNED_ON_LABELS.values(),
        *copy.COMMISSION_STATUS_LABELS.values(),
        *copy.COMMISSION_EVENTS.values(),
        copy.SUBJECT_LABELS["commission_agreement"],
    ]
    assert not [t for t in texts if "agent" in t.lower()]


# ---------------------------------------------------------------- the service with fakes


class FakeAgreements:
    def __init__(self, parties: dict[uuid.UUID, PartyFacts]) -> None:
        self._parties = parties
        self.rows: dict[uuid.UUID, CommissionAgreement] = {}
        self.open_refs: list[str] = []
        self.added: list[CommissionAgreement] = []
        self.archived_parties: set[uuid.UUID] = set()
        # How each read for an order locked the agreements: ("get_one" | "active", share).
        self.reads: list[tuple[str, bool]] = []

    async def parties(
        self, ids: Any, *, include_archived: bool = False
    ) -> dict[uuid.UUID, PartyFacts]:
        return {
            i: self._parties[i]
            for i in ids
            if i in self._parties and (include_archived or i not in self.archived_parties)
        }

    async def names(self, ids: Any) -> dict[uuid.UUID, str]:
        return {i: self._parties[i].name for i in ids if i in self._parties}

    async def get_one(
        self, agreement_id: uuid.UUID, *, lock: bool = False, share: bool = False
    ) -> CommissionAgreement | None:
        self.reads.append(("get_one", share))
        return self.rows.get(agreement_id)

    async def active_for_agent(
        self, agent_id: uuid.UUID, *, share: bool = False
    ) -> list[CommissionAgreement]:
        self.reads.append(("active", share))
        return [r for r in self.rows.values() if r.agent_id == agent_id and r.status == "active"]

    async def open_orders_using(self, agreement_id: uuid.UUID) -> list[str]:
        return self.open_refs

    async def add(self, obj: CommissionAgreement) -> CommissionAgreement:
        obj.id = uuid.uuid4()
        obj.version = 1
        self.added.append(obj)
        self.rows[obj.id] = obj
        return obj

    async def refresh(self, obj: CommissionAgreement) -> None:
        return None

    async def flush(self) -> None:
        return None


@dataclass
class Recorder:
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.calls.append(kw)


def _party(name: str, roles: list[str], country: str | None = "AE") -> PartyFacts:
    return PartyFacts(uuid.uuid4(), name, tuple(roles), country)


@dataclass
class World:
    service: CommissionAgreementService
    repo: FakeAgreements
    audit: Recorder
    events: Recorder
    agent: PartyFacts
    buyer: PartyFacts
    supplier: PartyFacts


def _world(policy: AccessPolicy | None = None) -> World:
    agent = _party("Gulf Trade Reps Synthetic", ["agent"])
    buyer = _party("Dubai Foods Synthetic", ["customer"], "AE")
    supplier = _party("Kerala Spice Synthetic", ["supplier"], "IN")
    repo = FakeAgreements({p.id: p for p in (agent, buyer, supplier)})
    audit, events = Recorder(), Recorder()
    service = CommissionAgreementService(
        TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM),
        CommissionRepositories(
            agreements=cast(Any, repo), audit=cast(Any, audit), events=cast(Any, events)
        ),
        policy=policy or AccessPolicy.for_role(Role.OWNER),
    )
    return World(service, repo, audit, events, agent, buyer, supplier)


def _row(w: World, **kw: Any) -> CommissionAgreement:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": uuid.uuid4(),
        "agent_id": w.agent.id,
        "name": "GCC 2027",
        "scope_buyer_ids": [],
        "scope_countries": [],
        "basis": "fob_value",
        "rate_pct": Decimal("2.5000"),
        "amount": None,
        "currency": None,
        "earned_on": "payment_received",
        "valid_from": date(2027, 1, 1),
        "valid_to": None,
        "status": "active",
        "notes": None,
        "version": 1,
    }
    values.update(kw)
    row = CommissionAgreement(**values)
    w.repo.rows[row.id] = row
    return row


async def test_create_records_the_agreement_with_terms_masked_in_the_audit() -> None:
    w = _world()
    read = await w.service.create(_create(agent_id=str(w.agent.id), scope_countries=["are"]))
    assert read.agent_name == "Gulf Trade Reps Synthetic"
    assert read.rate_pct == Decimal("2.5000")
    assert read.scope_countries == ["AE"]  # alpha-3 normalised to alpha-2
    audit, event = w.audit.calls[0], w.events.calls[0]
    assert audit["changes"]["rate_pct"] == {"changed": True}
    assert audit["changes"]["name"] == {"from": None, "to": "GCC 2027"}
    assert event["type"] == "commission_agreement.created"
    assert "rate_pct" not in event["payload"]
    assert "amount" not in event["payload"]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"rate_pct": None}, "basis_fields_invalid"),
        ({"amount": "100", "currency": "USD"}, "basis_fields_invalid"),
        ({"basis": "fixed_per_order", "rate_pct": None, "amount": "100"}, "basis_fields_invalid"),
        ({"rate_pct": "0"}, "basis_fields_invalid"),
        ({"rate_pct": "100.0001"}, "basis_fields_invalid"),
        (
            {"basis": "fixed_per_order", "rate_pct": None, "amount": "10.005", "currency": "USD"},
            "amount_precision",
        ),
        (
            {"basis": "fixed_per_order", "rate_pct": None, "amount": "10", "currency": "XYZ"},
            "currency_invalid",
        ),
        ({"valid_to": "2026-12-31"}, "agreement_dates"),
        ({"scope_countries": ["QQ"]}, "scope_country_invalid"),
    ],
)
async def test_create_answers_the_tickets_codes(change: dict[str, Any], code: str) -> None:
    w = _world()
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(_create(agent_id=str(w.agent.id), **change))
    assert err.value.details == {"code": code}
    assert w.repo.added == []


async def test_a_per_unit_amount_may_be_finer_than_the_currency() -> None:
    w = _world()
    read = await w.service.create(
        _create(
            agent_id=str(w.agent.id),
            basis="fixed_per_unit",
            rate_pct=None,
            amount="0.0150",
            currency="usd",
        )
    )
    assert read.amount == Decimal("0.0150")
    assert read.currency == "USD"


async def test_create_needs_an_agent_party_and_customers_in_scope() -> None:
    w = _world()
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(_create(agent_id=str(w.buyer.id)))
    assert err.value.details == {"code": "party_role_mismatch"}
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(_create(agent_id=str(uuid.uuid4())))
    assert err.value.details == {"code": "agent_not_found"}
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(
            _create(agent_id=str(w.agent.id), scope_buyer_ids=[str(w.supplier.id)])
        )
    assert err.value.details == {"code": "scope_buyer_invalid"}


SALES_NO_COSTS = AccessPolicy.build(
    {*AccessPolicy.for_role(Role.SALES).permissions},
    {HiddenField(FieldClass.COST), HiddenField(FieldClass.MARGIN)},
)
MARGIN_ON_ORDERS = AccessPolicy.build(
    AccessPolicy.for_role(Role.SALES).permissions,
    {HiddenField(FieldClass.MARGIN, SensitiveResource.SALES_ORDER)},
)


@pytest.mark.parametrize(
    "policy",
    [AccessPolicy.for_role(Role.VIEWER), SALES_NO_COSTS, MARGIN_ON_ORDERS],
    ids=["viewer", "sales-without-costs", "margin-hidden-on-orders"],
)
async def test_hidden_terms_read_as_null_and_cant_be_written(policy: AccessPolicy) -> None:
    w = _world(policy)
    row = _row(w, basis="fixed_per_order", rate_pct=None, amount=Decimal(150), currency="USD")
    read = await w.service.get(row.id)
    assert read.rate_pct is None
    assert read.amount is None
    assert read.name == "GCC 2027"
    assert read.agent_name == "Gulf Trade Reps Synthetic"
    assert not w.service.terms_visible
    with pytest.raises(PermissionDeniedError):
        await w.service.create(_create(agent_id=str(w.agent.id)))
    with pytest.raises(PermissionDeniedError):
        await w.service.update(row.id, CommissionAgreementUpdate(name="x"), expected_version=1)
    with pytest.raises(PermissionDeniedError):
        await w.service.archive(row.id, expected_version=1)


@pytest.mark.parametrize(
    "role", [Role.OWNER, Role.ADMIN, Role.SALES, Role.OPERATIONS, Role.PURCHASING, Role.FINANCE]
)
async def test_roles_that_see_costs_read_the_terms(role: Role) -> None:
    w = _world(AccessPolicy.for_role(role))
    row = _row(w)
    assert (await w.service.get(row.id)).rate_pct == Decimal("2.5000")


async def test_switching_basis_drops_the_old_terms_unless_resent() -> None:
    w = _world()
    row = _row(w)
    with pytest.raises(UnprocessableError) as err:
        await w.service.update(
            row.id,
            CommissionAgreementUpdate(basis=CommissionBasis.FIXED_PER_ORDER),
            expected_version=1,
        )
    assert err.value.details == {"code": "basis_fields_invalid"}
    read = await w.service.update(
        row.id,
        CommissionAgreementUpdate.model_validate(
            {"basis": "fixed_per_order", "amount": "150", "currency": "USD"}
        ),
        expected_version=1,
    )
    assert read.rate_pct is None
    assert read.amount == Decimal(150)
    assert read.version == 2
    changes = w.audit.calls[-1]["changes"]
    assert changes["rate_pct"] == {"changed": True}
    assert changes["amount"] == {"changed": True}
    assert changes["basis"] == {"from": "fob_value", "to": "fixed_per_order"}


async def test_an_update_that_changes_nothing_keeps_the_version() -> None:
    w = _world()
    row = _row(w)
    read = await w.service.update(
        row.id, CommissionAgreementUpdate(name="GCC 2027"), expected_version=1
    )
    assert read.version == 1
    assert w.audit.calls == []


async def test_archive_is_refused_while_open_orders_use_it_even_with_a_stale_version() -> None:
    w = _world()
    row = _row(w)
    w.repo.open_refs = ["SO-27-0004"]
    with pytest.raises(ConflictError) as err:
        await w.service.archive(row.id, expected_version=99)
    assert err.value.details == {"code": "agreement_in_use", "sales_orders": ["SO-27-0004"]}


async def test_unknown_agreement_is_404() -> None:
    w = _world()
    with pytest.raises(NotFoundError):
        await w.service.get(uuid.uuid4())


# ---------------------------------------------------------------- picking for an order


async def test_pick_takes_the_one_matching_agreement() -> None:
    w = _world()
    gcc = _row(w, scope_countries=["AE", "SA"])
    _row(w, scope_countries=["DE"], name="Europe")
    pick = await w.service.pick_for_order(w.agent.id, buyer_id=w.buyer.id, on=ON)
    assert pick.commission_agreement_id == gcc.id
    assert pick.warnings == []
    assert pick.agent_name == "Gulf Trade Reps Synthetic"


async def test_pick_with_several_matches_is_409_with_candidates_without_terms() -> None:
    w = _world()
    a, b = _row(w), _row(w, name="All buyers 2027")
    with pytest.raises(ConflictError) as err:
        await w.service.pick_for_order(w.agent.id, buyer_id=w.buyer.id, on=ON)
    details = err.value.details or {}
    assert details["code"] == "agreement_ambiguous"
    assert {c["id"] for c in details["candidates"]} == {str(a.id), str(b.id)}
    assert all(set(c) == {"id", "name", "valid_from", "valid_to"} for c in details["candidates"])


async def test_pick_without_a_match_sets_no_agreement_and_warns() -> None:
    w = _world()
    _row(w, scope_countries=["DE"])
    pick = await w.service.pick_for_order(w.agent.id, buyer_id=w.buyer.id, on=ON)
    assert pick.commission_agreement_id is None
    assert [x.code for x in pick.warnings] == ["no_agreement"]


async def test_explicit_pick_must_be_the_agents_and_cover_the_order() -> None:
    w = _world()
    gcc = _row(w, scope_countries=["AE"])
    later = _row(w, valid_from=date(2028, 1, 1))
    elsewhere = _row(w, scope_countries=["DE"])
    someone_else = _row(w, agent_id=uuid.uuid4())
    pick = await w.service.pick_for_order(
        w.agent.id, buyer_id=w.buyer.id, on=ON, explicit_id=gcc.id
    )
    assert pick.commission_agreement_id == gcc.id
    for bad in (later, elsewhere, someone_else):
        with pytest.raises(UnprocessableError) as err:
            await w.service.pick_for_order(
                w.agent.id, buyer_id=w.buyer.id, on=ON, explicit_id=bad.id
            )
        assert err.value.details == {"code": "agreement_not_applicable"}
    with pytest.raises(NotFoundError) as nf:
        await w.service.pick_for_order(
            w.agent.id, buyer_id=w.buyer.id, on=ON, explicit_id=uuid.uuid4()
        )
    assert nf.value.details == {"code": "agreement_not_found"}


async def test_pick_refuses_a_party_that_isnt_a_representative() -> None:
    w = _world()
    with pytest.raises(UnprocessableError) as err:
        await w.service.pick_for_order(w.buyer.id, buyer_id=w.buyer.id, on=ON)
    assert err.value.details == {"code": "party_role_mismatch"}


# ---------------------------------------------------------------- review round


async def test_pick_locks_the_agreements_it_reads_for_share() -> None:
    """An archive running at the same time waits for (or is seen by) the order's transaction."""
    w = _world()
    gcc = _row(w, scope_countries=["AE"])
    await w.service.pick_for_order(w.agent.id, buyer_id=w.buyer.id, on=ON)
    await w.service.pick_for_order(w.agent.id, buyer_id=w.buyer.id, on=ON, explicit_id=gcc.id)
    assert w.repo.reads == [("active", True), ("get_one", True)]


async def test_an_archived_buyer_keeps_its_country_for_matching() -> None:
    w = _world()
    gcc = _row(w, scope_countries=["AE"])
    w.repo.archived_parties.add(w.buyer.id)
    pick = await w.service.pick_for_order(w.agent.id, buyer_id=w.buyer.id, on=ON)
    assert pick.commission_agreement_id == gcc.id


@pytest.mark.parametrize("amount", ["0", "-5"])
async def test_a_fixed_amount_must_be_positive(amount: str) -> None:
    w = _world()
    with pytest.raises(UnprocessableError) as err:
        await w.service.create(
            _create(
                agent_id=str(w.agent.id),
                basis="fixed_per_order",
                rate_pct=None,
                amount=amount,
                currency="USD",
            )
        )
    assert err.value.details == {"code": "basis_fields_invalid"}
    assert "more than 0" in str(err.value)
    assert w.repo.added == []


@pytest.mark.parametrize("name", ["scope_buyer_ids", "scope_countries"])
def test_update_refuses_a_null_scope(name: str) -> None:
    with pytest.raises(ValidationError, match=name):
        CommissionAgreementUpdate.model_validate({name: None})
    assert CommissionAgreementUpdate.model_validate({name: []}).model_dump()[name] == []


@pytest.mark.parametrize(
    ("policy", "hidden"),
    [
        (AccessPolicy.for_role(Role.VIEWER), {FieldClass.COST, FieldClass.MARGIN}),
        (SALES_NO_COSTS, {FieldClass.COST, FieldClass.MARGIN}),
        (MARGIN_ON_ORDERS, {FieldClass.MARGIN}),
        (AccessPolicy.for_role(Role.SALES), set()),
    ],
    ids=["viewer", "sales-without-costs", "margin-hidden-on-orders", "sales"],
)
async def test_the_read_says_which_terms_are_hidden(
    policy: AccessPolicy, hidden: set[FieldClass]
) -> None:
    w = _world(policy)
    row = _row(w)
    read = await w.service.get(row.id)
    assert set(read.hidden_fields) == hidden
    assert read.costs_visible is (not hidden)
    assert (read.rate_pct is None) is bool(hidden)
