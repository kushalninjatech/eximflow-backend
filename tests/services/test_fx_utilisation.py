"""Forward utilisation, rollover and undo, hermetic (ADR 0373, #240): the gain or loss in both
directions and its single rounding, the schemas, the status rules, and the service run against an
in-memory store so balance, status, gain or loss and the maturity timer are proven without a
database. Synthetic data."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core import clock, copy
from app.core.constants import ActorType, TimerStatus
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    UnprocessableError,
)
from app.core.fx_constants import FX_CONTRACT_MATURITY_TIMER, FxContractStatus, maturity_timer_key
from app.core.tenancy import TenantContext
from app.models.fx_contract import FxContract, FxContractRollover, FxContractUtilisation
from app.models.outbox import Timer
from app.schemas.fx_contract import FxContractRollover as RolloverIn
from app.schemas.fx_contract import FxContractUtilise
from app.services.fx_contract_service import (
    FxContractRepositories,
    FxContractService,
    cancellation_gain_loss,
    maturity_due_at,
)
from app.services.numbering_service import NumberingService
from app.services.realised_fx_service import split_forward_gain

TENANT = uuid.uuid4()
NOW = datetime(2027, 1, 15, 10, 0, tzinfo=UTC)


# ---------------------------------------------------------------- an in-memory store


class Store:
    """Just enough of the contract, timer, audit and event repositories."""

    def __init__(self) -> None:
        self.contract: FxContract | None = None
        self.payments: dict[uuid.UUID, Any] = {}
        self.utilisation_rows: list[FxContractUtilisation] = []
        self.rollover_rows: list[FxContractRollover] = []
        self.timer: Timer | None = None
        self.audits: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self._tick = 0

    def _stamp(self) -> datetime:
        self._tick += 1
        return NOW + timedelta(seconds=self._tick)

    # contracts
    async def get_one(self, contract_id: uuid.UUID, *, lock: bool = False) -> FxContract | None:
        return self.contract if self.contract and self.contract.id == contract_id else None

    async def get_payment(self, payment_id: uuid.UUID, *, lock: bool = False) -> Any:
        return self.payments.get(payment_id)

    async def utilised_against_payment(self, payment_id: uuid.UUID) -> Decimal:
        return sum(
            (u.amount for u in self.utilisation_rows if u.payment_id == payment_id), Decimal(0)
        )

    async def get_utilisation(
        self, contract_id: uuid.UUID, utilisation_id: uuid.UUID
    ) -> FxContractUtilisation | None:
        return next((u for u in self.utilisation_rows if u.id == utilisation_id), None)

    async def add_utilisation(self, row: FxContractUtilisation) -> FxContractUtilisation:
        row.created_at = self._stamp()
        self.utilisation_rows.append(row)
        return row

    async def delete_utilisation(self, row: FxContractUtilisation) -> None:
        self.utilisation_rows.remove(row)

    async def add_rollover(self, row: FxContractRollover) -> FxContractRollover:
        row.created_at = self._stamp()
        self.rollover_rows.append(row)
        return row

    async def utilisations(self, ids: Any) -> dict[uuid.UUID, list[FxContractUtilisation]]:
        out: dict[uuid.UUID, list[FxContractUtilisation]] = {i: [] for i in ids}
        for u in self.utilisation_rows:
            out[u.fx_contract_id].append(u)
        return out

    async def rollovers(self, ids: Any) -> dict[uuid.UUID, list[FxContractRollover]]:
        out: dict[uuid.UUID, list[FxContractRollover]] = {i: [] for i in ids}
        for r in self.rollover_rows:
            out[r.fx_contract_id].append(r)
        return out

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        return None

    # timers
    async def schedule(self, **kw: Any) -> Timer:
        if self.timer is None:
            self.timer = Timer(
                tenant_id=kw["tenant_id"],
                kind=kw["kind"],
                subject_type=kw["subject_type"],
                subject_id=kw["subject_id"],
                due_at=kw["due_at"],
                payload=kw["payload"],
                dedupe_key=kw["dedupe_key"],
                status=TimerStatus.PENDING.value,
                attempts=0,
            )
        elif self.timer.status == TimerStatus.PENDING.value:
            self.timer.due_at = kw["due_at"]
            self.timer.payload = kw["payload"]
        return self.timer

    # audit and events
    async def record(self, ctx: Any, **kw: Any) -> None:
        self.audits.append(kw)

    async def append(self, ctx: Any, **kw: Any) -> None:
        self.events.append(kw)


def _contract(**kw: Any) -> FxContract:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "tenant_id": TENANT,
        "ref": "FWD/26-27/0001",
        "bank_name": "Synthetic Bank",
        "base": "USD",
        "quote": "INR",
        "amount": Decimal("100000.0000"),
        "rate": Decimal("84.250000"),
        "booked_on": date(2026, 12, 1),
        "maturity_date": date(2027, 3, 31),
        "utilised_amount": Decimal(0),
        "balance_amount": Decimal("100000.0000"),
        "status": FxContractStatus.BOOKED.value,
        "gain_loss": Decimal(0),
        "version": 1,
        "created_at": NOW,
    }
    return FxContract(**{**values, **kw})


def _setup(**kw: Any) -> tuple[FxContractService, Store]:
    store = Store()
    store.contract = _contract(**kw)
    # The first timer is the one creation scheduled.
    store.timer = Timer(
        tenant_id=TENANT,
        kind=FX_CONTRACT_MATURITY_TIMER,
        subject_type="fx_contract",
        subject_id=store.contract.id,
        due_at=maturity_due_at(store.contract.maturity_date),
        payload={"maturity_date": store.contract.maturity_date.isoformat()},
        dedupe_key=maturity_timer_key(store.contract.id),
        status=TimerStatus.PENDING.value,
        attempts=0,
    )
    repos = FxContractRepositories(
        contracts=cast(Any, store),
        timers=cast(Any, store),
        audit=cast(Any, store),
        events=cast(Any, store),
    )
    service = FxContractService(
        TenantContext(tenant_id=TENANT, actor_type=ActorType.SYSTEM),
        repos,
        cast(NumberingService, SimpleNamespace()),
    )
    return service, store


def _receipt(amount: str = "50000", currency: str = "USD") -> tuple[uuid.UUID, Any]:
    pid = uuid.uuid4()
    return pid, SimpleNamespace(id=pid, amount=Decimal(amount), currency=currency)


def _utilise(amount: str, spot: str = "83.90", **kw: Any) -> FxContractUtilise:
    return FxContractUtilise.model_validate({"amount": amount, "spot_rate": spot, **kw})


@pytest.fixture(autouse=True)
def frozen() -> Any:
    with clock.frozen_at(NOW):
        yield


# ---------------------------------------------------------------- gain or loss, both ways


def test_ac1_gain_is_contract_rate_minus_spot_times_amount() -> None:
    gain = cancellation_gain_loss(Decimal("84.25"), Decimal("83.90"), Decimal("40000"), "INR")
    assert gain == Decimal("14000.00")


def test_spot_above_the_contract_rate_is_a_loss() -> None:
    loss = cancellation_gain_loss(Decimal("84.25"), Decimal("84.60"), Decimal("40000"), "INR")
    assert loss == Decimal("-14000.00")


def test_one_rounding_per_utilisation() -> None:
    # 0.123456 x 1,000.55 = 123.5239... -> 123.52, rounded once in the quote currency.
    value = cancellation_gain_loss(
        Decimal("84.123456"), Decimal("84.000000"), Decimal("1000.55"), "INR"
    )
    assert value == Decimal("123.52")


# ---------------------------------------------------------------- schemas


def test_utilise_needs_a_positive_amount_and_spot_and_refuses_floats_and_extras() -> None:
    assert _utilise("40000").utilised_on is None
    for body in (
        {"amount": "0", "spot_rate": "83.9"},
        {"amount": "10", "spot_rate": "0"},
        {"amount": 10.5, "spot_rate": "83.9"},
        {"amount": "10"},
        {"amount": "10", "spot_rate": "83.9", "status": "utilised"},
        {"amount": "1.12345", "spot_rate": "83.9"},
    ):
        with pytest.raises(ValidationError):
            FxContractUtilise.model_validate(body)


def test_rollover_needs_a_date_and_a_positive_rate() -> None:
    assert (
        RolloverIn.model_validate({"to_maturity": "2027-06-30", "to_rate": "85"}).rolled_on is None
    )
    for body in (
        {"to_rate": "85"},
        {"to_maturity": "2027-06-30"},
        {"to_maturity": "x", "to_rate": "1"},
    ):
        with pytest.raises(ValidationError):
            RolloverIn.model_validate(body)
    with pytest.raises(ValidationError):
        RolloverIn.model_validate({"to_maturity": "2027-06-30", "to_rate": "0"})


def test_new_copy_has_no_banned_word() -> None:
    texts = [*copy.FX_CONTRACTS.values(), *copy.FX_CONTRACT_EVENTS.values()]
    assert not [t for t in texts if "agent" in t.lower()]
    assert {
        "fx_contract.utilised",
        "fx_contract.rolled_over",
        "fx_contract.utilisation_undone",
    } <= set(copy.FX_CONTRACT_EVENTS)


# ---------------------------------------------------------------- utilise


async def test_ac1_utilise_part_against_a_receipt() -> None:
    service, store = _setup()
    pid, receipt = _receipt("50000")
    store.payments[pid] = receipt
    read = await service.utilise(
        store.contract.id,  # type: ignore[union-attr]
        _utilise("40000", payment_id=pid, utilised_on="2027-01-15"),
        expected_version=1,
    )
    assert read.status is FxContractStatus.PARTLY_UTILISED
    assert str(read.balance_amount) == "60000.0000"
    assert read.utilised_amount == Decimal("40000")
    assert read.gain_loss == Decimal("14000.00")
    assert read.version == 2
    (u,) = read.utilisations
    assert (u.amount, u.spot_rate, u.gain_loss, u.payment_id) == (
        Decimal("40000"),
        Decimal("83.90"),
        Decimal("14000.00"),
        pid,
    )
    assert read.utilised_amount + read.balance_amount == read.amount
    # Audit and event, with no amounts in the event.
    change = store.audits[-1]["changes"]["gain_loss"]
    assert (Decimal(change["from"]), Decimal(change["to"])) == (0, Decimal("14000"))
    event = store.events[-1]
    assert event["type"] == "fx_contract.utilised"
    assert "40000" not in str(event["payload"])


async def test_a_loss_is_negative_and_totals_accumulate() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    await service.utilise(cid, _utilise("10000", "84.60"), expected_version=1)  # loss 3,500
    read = await service.utilise(cid, _utilise("10000", "83.90"), expected_version=2)  # gain 3,500
    assert read.gain_loss == Decimal("0.00")
    assert [u.gain_loss for u in read.utilisations] == [Decimal("-3500.00"), Decimal("3500.00")]


async def test_ac3_utilising_the_rest_closes_it_and_a_further_utilise_is_409() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    await service.utilise(cid, _utilise("40000"), expected_version=1)
    read = await service.utilise(cid, _utilise("60000", "84.00"), expected_version=2)
    assert read.status is FxContractStatus.UTILISED
    assert read.balance_amount == 0
    with pytest.raises(ConflictError) as raised:
        await service.utilise(cid, _utilise("1"), expected_version=3)
    assert raised.value.details["code"] == "fx_contract_closed"
    assert len(store.utilisation_rows) == 2


@pytest.mark.parametrize(
    ("status", "code"),
    [("cancelled", "fx_contract_closed"), ("expired", "fx_contract_closed")],
)
async def test_utilise_on_a_cancelled_or_expired_contract_is_409(status: str, code: str) -> None:
    service, store = _setup(status=status)
    with pytest.raises(ConflictError) as raised:
        await service.utilise(
            store.contract.id,
            _utilise("1"),
            expected_version=1,  # type: ignore[union-attr]
        )
    assert raised.value.details["code"] == code


async def test_ac2_over_the_balance_is_422_and_nothing_changes() -> None:
    service, store = _setup(balance_amount=Decimal("1000"), utilised_amount=Decimal("99000"))
    with pytest.raises(UnprocessableError) as raised:
        await service.utilise(
            store.contract.id,
            _utilise("1000.01"),
            expected_version=1,  # type: ignore[union-attr]
        )
    assert raised.value.details == {"code": "exceeds_forward_balance"}
    assert store.utilisation_rows == []
    assert store.contract.balance_amount == Decimal("1000")  # type: ignore[union-attr]
    assert store.contract.version == 1  # type: ignore[union-attr]
    assert store.audits == []
    assert store.events == []


async def test_ac2_a_receipt_in_another_currency_is_422() -> None:
    service, store = _setup()
    pid, receipt = _receipt("50000", "EUR")
    store.payments[pid] = receipt
    with pytest.raises(UnprocessableError) as raised:
        await service.utilise(
            store.contract.id,
            _utilise("100", payment_id=pid),
            expected_version=1,  # type: ignore[union-attr]
        )
    assert raised.value.details == {"code": "payment_currency_mismatch"}
    assert store.utilisation_rows == []


async def test_ac2_utilisations_over_one_receipt_are_422() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    pid, receipt = _receipt("50000")
    store.payments[pid] = receipt
    await service.utilise(cid, _utilise("30000", payment_id=pid), expected_version=1)
    with pytest.raises(UnprocessableError) as raised:
        await service.utilise(cid, _utilise("20000.01", payment_id=pid), expected_version=2)
    assert raised.value.details == {"code": "exceeds_payment"}
    # Exactly what is left is fine.
    read = await service.utilise(cid, _utilise("20000", payment_id=pid), expected_version=2)
    assert read.balance_amount == Decimal("50000")


async def test_a_receipt_that_is_not_in_the_workspace_is_404() -> None:
    service, store = _setup()
    with pytest.raises(NotFoundError):
        await service.utilise(
            store.contract.id,  # type: ignore[union-attr]
            _utilise("1", payment_id=uuid.uuid4()),
            expected_version=1,
        )
    assert store.utilisation_rows == []


async def test_utilise_checks_the_version_the_date_and_the_minor_unit() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    with pytest.raises(PreconditionFailedError) as stale:
        await service.utilise(cid, _utilise("1"), expected_version=7)
    assert getattr(stale.value, "http_status", None) == 412
    with pytest.raises(UnprocessableError) as early:
        await service.utilise(cid, _utilise("1", utilised_on="2026-11-30"), expected_version=1)
    assert early.value.details == {"code": "fx_contract_utilise_date"}
    service2, store2 = _setup(base="JPY", quote="USD")
    with pytest.raises(UnprocessableError) as precision:
        await service2.utilise(
            store2.contract.id,
            _utilise("10.5"),
            expected_version=1,  # type: ignore[union-attr]
        )
    assert precision.value.details == {"code": "amount_precision"}
    assert store.utilisation_rows == []
    assert store2.utilisation_rows == []


# ---------------------------------------------------------------- rollover


async def test_ac4_rollover_records_moves_the_dates_and_moves_the_timer() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    await service.utilise(cid, _utilise("40000"), expected_version=1)
    old_timer_due = store.timer.due_at  # type: ignore[union-attr]
    read = await service.rollover(
        cid,
        RolloverIn.model_validate({"to_maturity": "2027-06-30", "to_rate": "85.10"}),
        expected_version=2,
    )
    assert read.status is FxContractStatus.ROLLED_OVER
    assert (read.maturity_date, read.rate) == (date(2027, 6, 30), Decimal("85.10"))
    assert read.balance_amount == Decimal("60000")
    (r,) = read.rollovers
    assert (r.from_maturity, r.to_maturity) == (date(2027, 3, 31), date(2027, 6, 30))
    assert (r.from_rate, r.to_rate, r.amount) == (
        Decimal("84.25"),
        Decimal("85.10"),
        Decimal("60000"),
    )
    assert r.rolled_on == NOW.date()
    timer = store.timer
    assert timer is not None
    assert timer.due_at > old_timer_due
    assert timer.due_at == maturity_due_at(date(2027, 6, 30))
    assert timer.payload == {"maturity_date": "2027-06-30"}
    assert store.events[-1]["type"] == "fx_contract.rolled_over"
    assert store.audits[-1]["changes"]["maturity_date"]["to"] == "2027-06-30"


async def test_rollover_from_expired_rearms_the_fired_timer() -> None:
    service, store = _setup(status="expired")
    assert store.timer is not None
    store.timer.status = TimerStatus.FIRED.value
    store.timer.fired_at = NOW
    read = await service.rollover(
        store.contract.id,  # type: ignore[union-attr]
        RolloverIn.model_validate({"to_maturity": "2027-04-30", "to_rate": "85"}),
        expected_version=1,
    )
    assert read.status is FxContractStatus.ROLLED_OVER
    assert store.timer.status == TimerStatus.PENDING.value
    assert store.timer.fired_at is None
    assert store.timer.payload == {"maturity_date": "2027-04-30"}


async def test_rollover_refuses_an_earlier_date_and_closed_contracts() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    for day in ("2027-03-31", "2027-03-01"):
        with pytest.raises(UnprocessableError) as raised:
            await service.rollover(
                cid,
                RolloverIn.model_validate({"to_maturity": day, "to_rate": "85"}),
                expected_version=1,
            )
        assert raised.value.details == {"code": "rollover_date"}
    assert store.rollover_rows == []
    for status in ("utilised", "cancelled"):
        closed, s2 = _setup(
            status=status, balance_amount=Decimal(0) if status == "utilised" else Decimal(5)
        )
        with pytest.raises(ConflictError) as c:
            await closed.rollover(
                s2.contract.id,  # type: ignore[union-attr]
                RolloverIn.model_validate({"to_maturity": "2027-06-30", "to_rate": "85"}),
                expected_version=1,
            )
        assert c.value.details["code"] == "fx_contract_closed"


async def test_a_rolled_over_contract_is_still_usable_and_can_roll_again() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    await service.rollover(
        cid,
        RolloverIn.model_validate({"to_maturity": "2027-06-30", "to_rate": "85"}),
        expected_version=1,
    )
    read = await service.utilise(cid, _utilise("25000", "84.00"), expected_version=2)
    # Under the new terms: (85 - 84) x 25,000.
    assert read.utilisations[0].gain_loss == Decimal("25000.00")
    assert read.status is FxContractStatus.PARTLY_UTILISED
    again = await service.rollover(
        cid,
        RolloverIn.model_validate({"to_maturity": "2027-09-30", "to_rate": "86"}),
        expected_version=3,
    )
    assert again.status is FxContractStatus.ROLLED_OVER
    assert [x.amount for x in again.rollovers] == [Decimal("100000"), Decimal("75000")]


# ---------------------------------------------------------------- undo


async def test_ac5_undo_restores_balance_gain_and_status_exactly() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    first = await service.utilise(cid, _utilise("40000"), expected_version=1)
    second = await service.utilise(cid, _utilise("60000", "84.00"), expected_version=2)
    assert second.status is FxContractStatus.UTILISED
    back = await service.undo_utilisation(
        cid, second.utilisations[1].id, reason="Entered twice", expected_version=3
    )
    assert back.status is FxContractStatus.PARTLY_UTILISED
    assert (back.balance_amount, back.utilised_amount) == (Decimal("60000"), Decimal("40000"))
    assert back.gain_loss == first.gain_loss
    assert [u.id for u in back.utilisations] == [first.utilisations[0].id]
    assert back.version == 4
    assert store.audits[-1]["summary"].endswith("Entered twice")
    assert store.events[-1]["type"] == "fx_contract.utilisation_undone"
    last = await service.undo_utilisation(
        cid, first.utilisations[0].id, reason="Wrong receipt", expected_version=4
    )
    assert last.status is FxContractStatus.BOOKED
    assert (last.balance_amount, last.utilised_amount, last.gain_loss) == (
        Decimal("100000"),
        Decimal(0),
        Decimal(0),
    )
    assert last.utilisations == []


async def test_undo_after_a_rollover_goes_back_to_rolled_over() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    await service.rollover(
        cid,
        RolloverIn.model_validate({"to_maturity": "2027-06-30", "to_rate": "85"}),
        expected_version=1,
    )
    used = await service.utilise(cid, _utilise("100000", "84.00"), expected_version=2)
    assert used.status is FxContractStatus.UTILISED
    back = await service.undo_utilisation(
        cid, used.utilisations[0].id, reason="Mistake", expected_version=3
    )
    assert back.status is FxContractStatus.ROLLED_OVER
    assert back.balance_amount == Decimal("100000")
    assert back.gain_loss == 0


async def test_undo_of_an_unknown_utilisation_or_on_a_cancelled_contract() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    with pytest.raises(NotFoundError):
        await service.undo_utilisation(cid, uuid.uuid4(), reason="x", expected_version=1)
    cancelled, s2 = _setup(status="cancelled")
    with pytest.raises(ConflictError) as raised:
        await cancelled.undo_utilisation(
            s2.contract.id,
            uuid.uuid4(),
            reason="x",
            expected_version=1,  # type: ignore[union-attr]
        )
    assert raised.value.details["code"] == "fx_contract_closed"


# ---------------------------------------------------------------- realised FX split


def test_the_forward_gain_is_spread_pro_rata_and_adds_up_exactly() -> None:
    p1, p2, p3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    lines = [
        (p1, Decimal("100")),
        (p1, Decimal("200")),
        (p1, Decimal("200")),
        (p2, Decimal("50")),
        (p3, Decimal("10")),
    ]
    gains = {p1: Decimal("1000.0001"), p2: Decimal("-7.5000")}
    totals = {p1: Decimal("500"), p2: Decimal("50")}
    shares = split_forward_gain(lines, gains, totals)
    assert shares[3] == Decimal("-7.5000")
    assert shares[4] == 0  # no utilisation
    assert shares[0] == Decimal("200.0000")  # 1000.0001 x 100 / 500 = 200.00002
    assert sum(shares[:3], Decimal(0)) == Decimal("1000.0001")
    assert split_forward_gain([], {}, {}) == []
    # A report showing only one of the receipt's allocations gets only that allocation's share.
    only = split_forward_gain([(p1, Decimal("100"))], {p1: Decimal("1000.0001")}, totals)
    assert only == [Decimal("200.0000")]


async def test_undo_on_an_expired_contract_keeps_it_expired() -> None:
    service, store = _setup()
    cid = store.contract.id  # type: ignore[union-attr]
    used = await service.utilise(cid, _utilise("40000"), expected_version=1)
    store.contract.status = "expired"  # type: ignore[union-attr]
    back = await service.undo_utilisation(
        cid, used.utilisations[0].id, reason="Mistake", expected_version=2
    )
    assert back.status is FxContractStatus.EXPIRED
    assert back.balance_amount == Decimal("100000")
