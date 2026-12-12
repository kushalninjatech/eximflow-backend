"""Insurance declarations, hermetic (ADR 0354 "Declarations", #252): the service over an in-memory
repository. Values from the policy, the guards and their error codes, the status machine, the
late flag, the freeze after declaring, versions, audit and events. Synthetic data."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import TypeAdapter, ValidationError

from app.core import clock
from app.core.constants import ActorType
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.tenancy import TenantContext
from app.models.insurance import InsurancePolicy
from app.models.insurance_declaration import InsuranceDeclaration, InsuranceDeclarationStatus
from app.repositories.insurance_declaration import ShipmentFacts
from app.schemas.insurance_declaration import (
    InsuranceDeclarationCreate,
    InsuranceDeclarationRead,
    InsuranceDeclarationTransition,
    InsuranceDeclarationUpdate,
)
from app.services.insurance_declaration_service import (
    DeclarationRepositories,
    InsuranceDeclarationService,
)

TENANT = uuid.uuid4()
ACTOR = uuid.uuid4()
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
TRANSITION = TypeAdapter(InsuranceDeclarationTransition)


def money(amount: str, currency: str = "USD") -> dict[str, str]:
    return {"amount": amount, "currency": currency}


def marine(**kw: Any) -> dict[str, Any]:
    return {
        "clauses": ["icc_a", "war"],
        "modes": ["sea"],
        "per_shipment_limit": money("500000.00"),
        "annual_limit": None,
        "rate_pct": "0.0750",
        "min_premium": money("25.00"),
        "deductible": {"kind": "percent", "amount": None, "percent": "0.5"},
        "uplift_pct": "10",
        "declare_within_days": 0,
        "notice_days": 3,
        **kw,
    }


def policy(**kw: Any) -> InsurancePolicy:
    terms = kw.pop("marine", marine())
    return InsurancePolicy(
        id=uuid.uuid4(),
        tenant_id=TENANT,
        kind=kw.pop("kind", "marine_open"),
        policy_no="MOC-2026-001",
        insurer_name="Synthetic Marine Insurance",
        currency=kw.pop("currency", "USD"),
        valid_from=date(2026, 4, 1),
        valid_to=date(2027, 3, 31),
        marine=terms,
        version=1,
        **kw,
    )


def facts() -> ShipmentFacts:
    return ShipmentFacts(
        id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        ref="EXP-0001",
        buyer="Synthetic Buyer GmbH",
        pol="INNSA",
        place_of_receipt=None,
        pod="DEHAM",
        place_of_delivery=None,
        destination_country="DE",
        origin_country="IN",
        goods="Industrial chemicals",
    )


class FakeRepo:
    """The slice of `InsuranceDeclarationRepository` the service uses, in memory."""

    def __init__(self, pol: InsurancePolicy, shipment: ShipmentFacts) -> None:
        self.policy, self.shipment = pol, shipment
        self.rows: dict[uuid.UUID, InsuranceDeclaration] = {}

    async def policies(self, ids: Any, *, lock: bool = False) -> dict[uuid.UUID, InsurancePolicy]:
        return {self.policy.id: self.policy} if self.policy.id in set(ids) else {}

    async def shipment_facts(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        return self.shipment if shipment_id == self.shipment.id else None

    async def live_for_shipment(self, shipment_id: uuid.UUID) -> InsuranceDeclaration | None:
        return next(
            (
                r
                for r in self.rows.values()
                if r.shipment_id == shipment_id
                and r.status != "cancelled"
                and r.archived_at is None
            ),
            None,
        )

    async def add(self, obj: InsuranceDeclaration) -> InsuranceDeclaration:
        obj.created_at = obj.updated_at = clock.now()
        self.rows[obj.id] = obj
        return obj

    async def get_one(self, id_: uuid.UUID, *, lock: bool = False) -> InsuranceDeclaration | None:
        return self.rows.get(id_)

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        return None

    async def usage(self, ids: Any) -> dict[uuid.UUID, Any]:
        total = sum(
            (
                r.insured_amount
                for r in self.rows.values()
                if r.status in ("declared", "certified") and r.archived_at is None
            ),
            Decimal(0),
        )
        return {i: SimpleNamespace(declared_total=total) for i in ids}

    async def shipment_refs(self, ids: Any) -> dict[uuid.UUID, str]:
        return {self.shipment.id: self.shipment.ref}

    async def user_names(self, ids: Any) -> dict[uuid.UUID, str]:
        return {ACTOR: "Asha Synthetic"}


class Audit:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

    async def record(self, ctx: TenantContext, **kw: Any) -> None:
        self.entries.append(kw)


class Events:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def append(self, ctx: TenantContext, **kw: Any) -> None:
        self.events.append(kw)


class Tenants:
    async def get(self, tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(timezone="UTC")


class Numbering:
    def __init__(self) -> None:
        self.n = 0

    async def next(self, key: str, *, entity_id: uuid.UUID | None = None) -> str:
        assert key == "insurance_declaration_ref"
        self.n += 1
        return f"INSD/26-27/{self.n:04d}"


class World:
    def __init__(self, pol: InsurancePolicy | None = None) -> None:
        self.shipment = facts()
        self.policy = pol or policy()
        self.repo = FakeRepo(self.policy, self.shipment)
        self.audit, self.events = Audit(), Events()
        self.service = InsuranceDeclarationService(
            TenantContext(tenant_id=TENANT, actor_type=ActorType.HUMAN, actor_id=ACTOR),
            DeclarationRepositories(
                declarations=cast(Any, self.repo),
                tenants=cast(Any, Tenants()),
                audit=cast(Any, self.audit),
                events=cast(Any, self.events),
            ),
            Numbering(),
        )

    def body(self, **kw: Any) -> InsuranceDeclarationCreate:
        data: dict[str, Any] = {
            "policy_id": self.policy.id,
            "shipment_id": self.shipment.id,
            "buyer_name": "Synthetic Buyer",
            "origin": "Port A",
            "destination": "Port B",
            "mode": "sea",
            "departure_date": "2026-12-12",
            "goods_description": "Industrial chemicals",
            "incoterm": "FOB",
            "invoice_value": money("100000.00"),
            "freight": money("4000.00"),
            **kw,
        }
        return InsuranceDeclarationCreate.model_validate(
            {k: v for k, v in data.items() if v is not Ellipsis}
        )

    async def create(self, **kw: Any) -> InsuranceDeclarationRead:
        return await self.service.create(self.body(**kw))

    async def move(self, read: InsuranceDeclarationRead, **body: Any) -> InsuranceDeclarationRead:
        return await self.service.transition(
            read.id, TRANSITION.validate_python(body), expected_version=read.version
        )


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


async def code_of(awaitable: Any, error: type[Exception]) -> str:
    with pytest.raises(error) as caught:
        await awaitable
    return str(cast(Any, caught.value).details["code"])


async def test_ac1_fob_values() -> None:
    w = World()
    read = await w.create()
    assert read.cif_value.model_dump(mode="json") == money("104000.00")
    assert read.insured_value.model_dump(mode="json") == money("114400.00")
    assert read.premium.model_dump(mode="json") == money("85.80")
    assert read.invoice_value.model_dump(mode="json") == money("100000.00")
    assert read.freight is not None
    assert read.freight.model_dump(mode="json") == money("4000.00")
    assert (read.status, read.late, read.version) == (InsuranceDeclarationStatus.DRAFT, False, 1)
    assert read.ref == "INSD/26-27/0001"
    assert (read.policy_no, read.shipment_ref) == ("MOC-2026-001", "EXP-0001")
    dumped = read.model_dump(mode="json")
    assert (dumped["uplift_pct"], dumped["rate_pct"]) == ("10.0000", "0.0750")
    assert w.events.events[0]["type"] == "insurance_declaration.created"
    assert "amount" not in str(w.events.events[0]["payload"])
    assert w.audit.entries[0]["action"] == "create"


async def test_the_client_cannot_set_the_figures_and_the_uplift_can_be_overridden() -> None:
    with pytest.raises(ValidationError):
        World().body(insured_value=money("1.00"))
    read = await World().create(uplift_pct="20")
    assert read.insured_value.amount == Decimal("124800.00")
    assert read.premium.amount == Decimal("93.60")


async def test_details_default_from_the_shipment_and_shipment_ref_is_ignored() -> None:
    w = World()
    read = await w.create(
        buyer_name=Ellipsis,
        origin=Ellipsis,
        destination=Ellipsis,
        goods_description=Ellipsis,
        shipment_ref="WRONG-REF",
    )
    assert (read.buyer_name, read.origin, read.destination) == (
        "Synthetic Buyer GmbH",
        "INNSA",
        "DEHAM",
    )
    assert read.goods_description == "Industrial chemicals"
    assert read.shipment_ref == "EXP-0001"


async def test_a_shipment_without_details_and_none_given_is_a_422() -> None:
    w = World()
    bare = replace(w.shipment, goods="")
    w.repo.shipment = bare
    code = await code_of(
        w.service.create(w.body(shipment_id=bare.id, goods_description=Ellipsis)),
        UnprocessableError,
    )
    assert code == "details_required"


async def test_ac2_guards() -> None:
    w = World()
    # Not a marine policy / not valid on the sailing date / mode not covered.
    credit = World(policy(kind="credit", marine=None))
    assert await code_of(credit.create(), ConflictError) == "policy_not_marine"
    assert (
        await code_of(w.create(departure_date="2027-04-01"), ConflictError)
        == "policy_not_valid_on_date"
    )
    assert (
        await code_of(w.create(departure_date="2026-03-31"), ConflictError)
        == "policy_not_valid_on_date"
    )
    assert await code_of(w.create(mode="air"), ConflictError) == "mode_not_covered"
    # Unknown policy or shipment.
    with pytest.raises(NotFoundError):
        await w.service.create(w.body(policy_id=uuid.uuid4()))
    with pytest.raises(NotFoundError):
        await w.service.create(w.body(shipment_id=uuid.uuid4()))
    # Freight is needed for EXW, FCA, FAS and FOB, and for no other term.
    for term in ("EXW", "FCA", "FAS", "FOB"):
        assert (
            await code_of(w.create(incoterm=term, freight=Ellipsis), UnprocessableError)
            == "freight_required"
        )
    cif = await w.create(incoterm="CIF", freight=Ellipsis)
    assert cif.cif_value.amount == Decimal("100000.00")
    await w.move(cif, to="cancelled", reason="Wrong term")
    # Currency mismatch on the invoice or on the freight; amounts at the minor unit.
    assert (
        await code_of(w.create(invoice_value=money("100000.00", "EUR")), UnprocessableError)
        == "declaration_currency_mismatch"
    )
    assert (
        await code_of(w.create(freight=money("4000.00", "EUR")), UnprocessableError)
        == "declaration_currency_mismatch"
    )
    assert (
        await code_of(w.create(invoice_value=money("100000.005")), UnprocessableError)
        == "amount_precision"
    )
    # One live declaration per shipment; a cancelled one frees the shipment.
    first = await w.create()
    assert await code_of(w.create(), ConflictError) == "declaration_exists"
    await w.move(first, to="cancelled", reason="Sailing moved")
    assert (await w.create()).status is InsuranceDeclarationStatus.DRAFT


async def test_ac3_transitions_and_late() -> None:
    w = World()
    read = await w.create(departure_date="2026-12-12")
    assert not read.late
    declared = await w.move(read, to="declared")
    assert declared.status is InsuranceDeclarationStatus.DECLARED
    assert declared.declared_at == NOW
    assert declared.declared_by_name == "Asha Synthetic"
    assert declared.late is False  # declared on 2026-12-10, before sailing on the 12th
    # Certified needs the certificate number.
    assert (
        await code_of(w.move(declared, to="certified"), UnprocessableError)
        == "certificate_no_required"
    )
    assert (
        await code_of(w.move(declared, to="certified", certificate_no="  "), UnprocessableError)
        == "certificate_no_required"
    )
    certified = await w.move(declared, to="certified", certificate_no="CERT-7781")
    assert (certified.status, certified.certificate_no) == (
        InsuranceDeclarationStatus.CERTIFIED,
        "CERT-7781",
    )
    # Final: nothing leaves certified; no way back; cancelled is final too.
    for body in (
        {"to": "declared"},
        {"to": "cancelled", "reason": "Too late now"},
        {"to": "certified", "certificate_no": "X"},
    ):
        assert (
            await code_of(w.move(certified, **body), ConflictError)
            == "declaration_transition_invalid"
        )
    other = World()
    one = await other.create()
    # A draft can't skip to certified.
    assert (
        await code_of(other.move(one, to="certified", certificate_no="C-1"), ConflictError)
        == "declaration_transition_invalid"
    )
    cancelled = await other.move(one, to="cancelled", reason="Sailing moved")
    assert (cancelled.status, cancelled.cancel_reason) == (
        InsuranceDeclarationStatus.CANCELLED,
        "Sailing moved",
    )
    assert (
        await code_of(other.move(cancelled, to="declared"), ConflictError)
        == "declaration_transition_invalid"
    )
    # A reason of five characters is the least.
    with pytest.raises(ValidationError):
        TRANSITION.validate_python({"to": "cancelled", "reason": "no"})
    assert [e["type"] for e in w.events.events] == [
        "insurance_declaration.created",
        "insurance_declaration.declared",
        "insurance_declaration.certified",
    ]


async def test_late_is_after_the_sailing_date_plus_the_policys_window() -> None:
    sailing = "2026-12-08"  # two days before NOW (2026-12-10)
    # A draft whose sailing date passed is flagged late; declaring then is late too.
    w = World()
    draft = await w.create(departure_date=sailing)
    assert draft.late is True
    declared = await w.move(draft, to="declared")
    assert declared.late is True
    # A 3-day window covers a declaration made on the 10th for a sailing on the 8th.
    window = World(policy(marine=marine(declare_within_days=3)))
    in_window = await window.create(departure_date=sailing)
    assert in_window.late is False
    assert (await window.move(in_window, to="declared")).late is False
    # The decision is made when it was declared, not when it is read.
    with clock.frozen_at(datetime(2026, 12, 30, tzinfo=UTC)):
        again = await window.service.get(in_window.id)
    assert again.late is False
    # Cancelled ones are never late.
    cancelled = await w.move(declared, to="cancelled", reason="Voided")
    assert cancelled.late is False


async def test_only_a_draft_changes_and_the_figures_follow() -> None:
    w = World()
    read = await w.create()
    changed = await w.service.update(
        read.id,
        InsuranceDeclarationUpdate.model_validate({"invoice_value": money("200000.00")}),
        expected_version=read.version,
    )
    assert changed.cif_value.amount == Decimal("204000.00")
    assert changed.insured_value.amount == Decimal("224400.00")
    assert changed.premium.amount == Decimal("168.30")
    assert changed.version == read.version + 1
    # Nothing changed: no new version.
    same = await w.service.update(
        changed.id, InsuranceDeclarationUpdate.model_validate({}), expected_version=changed.version
    )
    assert same.version == changed.version
    # A term that excludes freight needs it; clearing it is refused, a CIF price drops it.
    assert (
        await code_of(
            w.service.update(
                changed.id,
                InsuranceDeclarationUpdate.model_validate({"freight": None}),
                expected_version=changed.version,
            ),
            UnprocessableError,
        )
        == "freight_required"
    )
    cif = await w.service.update(
        changed.id,
        InsuranceDeclarationUpdate.model_validate({"incoterm": "CIF", "freight": None}),
        expected_version=changed.version,
    )
    assert cif.cif_value.amount == Decimal("200000.00")
    assert cif.freight is None
    # Stale version.
    with pytest.raises(PreconditionFailedError):
        await w.service.update(
            cif.id, InsuranceDeclarationUpdate.model_validate({}), expected_version=1
        )
    # Declared: frozen.
    declared = await w.move(cif, to="declared")
    code = await code_of(
        w.service.update(
            declared.id,
            InsuranceDeclarationUpdate.model_validate({"buyer_name": "Other"}),
            expected_version=declared.version,
        ),
        ConflictError,
    )
    assert code == "declaration_not_draft"


async def test_changing_the_sailing_date_rechecks_the_policy() -> None:
    w = World()
    read = await w.create()
    code = await code_of(
        w.service.update(
            read.id,
            InsuranceDeclarationUpdate.model_validate({"departure_date": "2028-01-01"}),
            expected_version=read.version,
        ),
        ConflictError,
    )
    assert code == "policy_not_valid_on_date"


async def test_declaring_rechecks_that_the_policy_still_covers_the_date() -> None:
    w = World()
    read = await w.create()
    w.policy.valid_to = date(2026, 12, 1)  # the policy was shortened after the draft
    assert await code_of(w.move(read, to="declared"), ConflictError) == "policy_not_valid_on_date"


async def test_archive_is_for_drafts_and_cancelled_ones_only() -> None:
    w = World()
    read = await w.create()
    declared = await w.move(read, to="declared")
    assert (
        await code_of(
            w.service.archive(declared.id, expected_version=declared.version), ConflictError
        )
        == "declaration_not_archivable"
    )
    cancelled = await w.move(declared, to="cancelled", reason="Sailing moved")
    await w.service.archive(cancelled.id, expected_version=cancelled.version)
    assert w.repo.rows[cancelled.id].archived_at == NOW
    # An archived declaration is read-only until restored.
    with pytest.raises(ConflictError):
        await w.service.archive(cancelled.id, expected_version=cancelled.version + 1)
    # The shipment is free for a new draft, which can be archived too.
    fresh = await w.create()
    await w.service.archive(fresh.id, expected_version=fresh.version)


async def test_over_limit_is_flagged_never_refused() -> None:
    terms = marine(per_shipment_limit=money("114400.00"), annual_limit=money("200000.00"))
    w = World(policy(marine=terms))
    first = await w.create()  # insured 114,400.00: at the limit, not over
    assert (first.over_limit, first.over_limit_kind) == (False, None)
    # 124,800.00 passes the per-shipment limit: recorded and flagged, not refused.
    second_shipment = facts()
    w.repo.shipment = second_shipment
    over = await w.service.create(w.body(shipment_id=second_shipment.id, uplift_pct="20"))
    assert (over.over_limit, over.over_limit_kind) == (True, "per_shipment")
    # Within the per-shipment limit, but declared total + this one passes the annual limit.
    await w.move(first, to="declared")
    third = facts()
    w.repo.shipment = third
    annual = await w.service.create(w.body(shipment_id=third.id, invoice_value=money("90000.00")))
    assert annual.insured_value.amount == Decimal("103400.00")
    assert (annual.over_limit, annual.over_limit_kind) == (True, "annual")
    # A cancelled declaration is never over.
    cancelled = await w.move(annual, to="cancelled", reason="Not needed")
    assert cancelled.over_limit is False


async def test_the_declare_window_is_kept_when_declaring() -> None:
    w = World(policy(marine=marine(declare_within_days=3)))
    read = await w.create(departure_date="2026-12-08")  # NOW is 2026-12-10: inside 3 days
    declared = await w.move(read, to="declared")
    assert declared.late is False
    w.policy.marine = marine(declare_within_days=0)  # the policy is edited afterwards
    assert (await w.service.get(declared.id)).late is False
