"""#1058: the `proceeds_caution_risk` source carries every outstanding currency, hermetic. A bill
owed USD 5,000 and EUR 2,000 gives one money-at-risk line per currency (Decimal plus ISO 4217, the
shape `proceeds_deadline` lines have), the caution kind total counts both, and the alerts feed
still gives one alert whose text names both. Synthetic data; IN pack (restriction 12 months after
the due date); today 2026-12-11."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Collection
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest

from app.core.access_policy import AccessPolicy
from app.core.alert_constants import MAX_PER_SOURCE, AlertKind
from app.core.copy.alerts_feed import ALERT_FEED
from app.core.export_proceeds_constants import ProceedsBand
from app.core.money_at_risk_constants import MoneyAtRiskKind
from app.core.money_constants import AlertSeverity
from app.core.permissions import Permission
from app.models.tenant import Tenant
from app.schemas.export_proceeds import ExportProceedsRow, ProceedsAmount
from app.services.alerts.registry import AlertContext
from app.services.alerts.sources import proceeds_caution
from app.services.alerts.sources.proceeds_caution import ProceedsCautionSource
from app.services.money_at_risk.service import (
    MoneyAtRiskParts,
    _line,
    collect,
    explanation,
    grand_total_amounts,
)
from app.services.money_figures import Figures
from tests.services.money_at_risk.test_money_at_risk_caution import _service

TODAY = date(2026, 12, 11)
NOW = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
CAUTION = MoneyAtRiskKind.PROCEEDS_CAUTION_RISK
# Due 2025-12-21: the IN restriction applies from 2026-12-21, 10 days from today (a warning).
DUE = date(2025, 12, 21)
LIMIT = date(2026, 12, 21)
SOURCE = ProceedsCautionSource()


def amount(currency: str, invoiced: str, received: str = "0") -> ProceedsAmount:
    inv, rec = Decimal(invoiced), Decimal(received)
    return ProceedsAmount(
        currency=currency,
        invoiced=inv,
        received=rec,
        outstanding=inv - rec,
        awaiting_proof=Decimal(0),
    )


def bill(
    *amounts: ProceedsAmount,
    number: str = "SB-4410021",
    due: date = DUE,
    declaration_id: uuid.UUID | None = None,
) -> ExportProceedsRow:
    days_left = (due - TODAY).days
    return ExportProceedsRow.model_construct(
        declaration_id=declaration_id or uuid.uuid4(),
        shipping_bill_number=number,
        customer_name="Rhein Chemie Synthetic GmbH",
        open=True,
        # As the countdown sorts them: by currency code.
        amounts=sorted(amounts, key=lambda a: a.currency),
        due_date=due,
        days_left=days_left,
        band=ProceedsBand.OVERDUE,
    )


def actx(*, visible: bool = True) -> AlertContext:
    tenant = Tenant(id=uuid.uuid4(), name="Synthetic", country="IN", base_currency="INR")
    return AlertContext(
        today=TODAY,
        now=NOW,
        base_currency="INR",
        amounts_visible=visible,
        tenant=tenant,
        policy=AccessPolicy.build(Permission),
        user_id=None,
    )


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[ExportProceedsRow]:
    """The countdown rows the source reads, instead of the database."""
    found: list[ExportProceedsRow] = []

    async def all_open_rows(self: object) -> list[ExportProceedsRow]:
        return list(found)

    monkeypatch.setattr(proceeds_caution.ExportProceedsService, "all_open_rows", all_open_rows)
    return found


def two_currencies() -> ExportProceedsRow:
    return bill(amount("USD", "5000"), amount("EUR", "2000"))


# ---------------------------------------------------------------- AC1


def test_ac1_one_line_per_currency(rows: list[ExportProceedsRow]) -> None:
    sb = two_currencies()
    rows.append(sb)
    got = asyncio.run(collect(cast(Any, object()), actx(), None, [CAUTION]))
    assert got.capped == frozenset()
    items = sorted(got.items, key=lambda i: i.currency)
    assert [(i.kind, i.currency, i.amount) for i in items] == [
        (CAUTION, "EUR", Decimal("2000")),
        (CAUTION, "USD", Decimal("5000")),
    ]
    assert all(isinstance(i.amount, Decimal) for i in items)
    base = f"proceeds_caution_risk:customs_declaration:{sb.declaration_id}"
    # Every line's key carries its own currency: stable whatever else the bill still owes.
    assert [i.key for i in items] == [f"{base}:EUR", f"{base}:USD"]
    for i in items:
        assert i.raw.subject_id == sb.declaration_id
        assert i.raw.due_on == LIMIT
        assert i.raw.severity is AlertSeverity.WARNING
        assert i.passed is False

    # The same line shape as `proceeds_deadline`: one currency and one Decimal amount each.
    eur, usd = (_line(i, None, TODAY, TODAY) for i in items)
    assert (eur.currency, eur.amount) == ("EUR", Decimal("2000"))
    assert (usd.currency, usd.amount) == ("USD", Decimal("5000"))
    assert str(usd.model_dump(mode="json")["amount"]) == "5000.0000"
    assert eur.subject.id == usd.subject.id == sb.declaration_id
    assert eur.days_left == usd.days_left == 10
    assert explanation(items[0], TODAY).startswith("EUR 2,000.00 from Rhein Chemie")
    assert explanation(items[1], TODAY).startswith("USD 5,000.00 from Rhein Chemie")


def test_ac1_money_lines_raw_alerts(rows: list[ExportProceedsRow]) -> None:
    sb = two_currencies()
    rows.append(sb)
    raws = asyncio.run(SOURCE.money_lines(cast(Any, object()), actx()))
    assert [r.amount for r in raws] == [("EUR", Decimal("2000")), ("USD", Decimal("5000"))]
    # Each line's text names only its own currency.
    assert [r.params["amount"] for r in raws] == ["EUR 2,000.00", "USD 5,000.00"]
    hidden = asyncio.run(SOURCE.money_lines(cast(Any, object()), actx(visible=False)))
    assert [r.params["amount"] for r in hidden] == ["an amount in EUR", "an amount in USD"]


def test_single_currency_bill_is_unchanged(rows: list[ExportProceedsRow]) -> None:
    sb = bill(amount("USD", "12000"))
    rows.append(sb)
    got = asyncio.run(collect(cast(Any, object()), actx(), None, [CAUTION]))
    (item,) = got.items
    assert item.key == f"proceeds_caution_risk:customs_declaration:{sb.declaration_id}:USD"
    assert (item.currency, item.amount) == ("USD", Decimal("12000"))
    (raw,) = asyncio.run(SOURCE.money_lines(cast(Any, object()), actx()))
    assert raw.params["amount"] == "USD 12,000.00"


class _FirstSeen:
    """The stored rows' first-seen dates, by key."""

    def __init__(self, seen: dict[str, date]) -> None:
        self.seen = seen

    async def first_seen(self, keys: Collection[str]) -> dict[str, date]:
        return {k: d for k, d in self.seen.items() if k in keys}


def test_first_currency_paid_off_keeps_the_other_line(rows: list[ExportProceedsRow]) -> None:
    """EUR is paid off: the USD line keeps its key, so its stored row (and first-seen date)
    carries on, and no row moves from EUR to USD."""
    sb = two_currencies()
    rows.append(sb)
    ctx = actx()
    before = asyncio.run(collect(cast(Any, object()), ctx, None, [CAUTION])).items
    usd_key = next(i.key for i in before if i.currency == "USD")
    eur_key = next(i.key for i in before if i.currency == "EUR")

    rows[0] = bill(
        amount("USD", "5000"),
        amount("EUR", "2000", received="2000"),
        declaration_id=sb.declaration_id,
    )
    (after,) = asyncio.run(collect(cast(Any, object()), ctx, None, [CAUTION])).items
    assert (after.key, after.currency, after.amount) == (usd_key, "USD", Decimal("5000"))
    assert eur_key != usd_key

    service = _service()
    seen_on = date(2026, 11, 20)
    service._items = cast(Any, _FirstSeen({usd_key: seen_on, eur_key: date(2026, 11, 1)}))
    parts = MoneyAtRiskParts(
        tenant=None, actx=ctx, items=[after], recovered=[], recovered_since=date(2026, 4, 1)
    )
    built = asyncio.run(service._build(parts, Figures("INR", {}), []))
    (line,) = built.items
    assert (line.key, line.currency, line.first_seen_on) == (usd_key, "USD", seen_on)


def test_paid_currency_gives_no_line(rows: list[ExportProceedsRow]) -> None:
    rows.append(bill(amount("USD", "5000", received="5000"), amount("EUR", "2000", "500")))
    got = asyncio.run(collect(cast(Any, object()), actx(), None, [CAUTION]))
    assert [(i.currency, i.amount) for i in got.items] == [("EUR", Decimal("1500"))]


# ---------------------------------------------------------------- AC2


def test_ac2_kind_total_counts_both_currencies(rows: list[ExportProceedsRow]) -> None:
    rows.append(two_currencies())
    ctx = actx()
    items = asyncio.run(collect(cast(Any, object()), ctx, None, [CAUTION])).items
    parts = MoneyAtRiskParts(
        tenant=None, actx=ctx, items=items, recovered=[], recovered_since=date(2026, 4, 1)
    )
    built = asyncio.run(_service()._build(parts, Figures("INR", {}), []))
    kinds = {k.kind: k for k in built.kinds}
    total = kinds[CAUTION]
    assert total.count == 2
    assert [(a.currency, a.amount, a.count) for a in total.total.amounts] == [
        ("EUR", Decimal("2000"), 1),
        ("USD", Decimal("5000"), 1),
    ]
    assert total.in_grand_total is False
    assert sorted((i.currency, i.amount) for i in built.items) == [
        ("EUR", Decimal("2000")),
        ("USD", Decimal("5000")),
    ]
    # The grand total still leaves the kind out (its money is listed under `proceeds_deadline`).
    assert grand_total_amounts(items) == []
    assert built.total.amounts == []


def test_cap_counts_bills_not_lines(rows: list[ExportProceedsRow]) -> None:
    """Bills owed in two currencies give two lines each; the kind is capped only when the source
    read `MAX_PER_SOURCE` bills."""
    half = MAX_PER_SOURCE // 2 + 1
    rows.extend(
        bill(amount("USD", "100"), amount("EUR", "50"), number=f"SB-{n:05d}") for n in range(half)
    )
    got = asyncio.run(collect(cast(Any, object()), actx(), None, [CAUTION]))
    assert len(got.items) == 2 * half
    assert len({i.key for i in got.items}) == 2 * half
    assert got.capped == frozenset()

    rows.extend(
        bill(amount("USD", "100"), number=f"SB-9{n:05d}") for n in range(MAX_PER_SOURCE - half)
    )
    capped = asyncio.run(collect(cast(Any, object()), actx(), None, [CAUTION]))
    assert capped.capped == frozenset({CAUTION})


# ---------------------------------------------------------------- AC3


def test_ac3_feed_one_alert_naming_both(rows: list[ExportProceedsRow]) -> None:
    sb = two_currencies()
    rows.append(sb)
    (alert,) = asyncio.run(SOURCE.collect(cast(Any, object()), actx()))
    assert alert.kind is AlertKind.PROCEEDS_CAUTION_RISK
    assert alert.subject_id == sb.declaration_id
    assert alert.params["amount"] == "EUR 2,000.00 and USD 5,000.00"
    message = ALERT_FEED["proceeds_caution_risk"]["message"].format_map(alert.params)
    assert message == "Rhein Chemie Synthetic GmbH · EUR 2,000.00 and USD 5,000.00 not yet realised"
    # The feed's one amount: the first currency owed.
    assert alert.amount == ("EUR", Decimal("2000"))

    hidden = asyncio.run(SOURCE.collect(cast(Any, object()), actx(visible=False)))
    assert hidden[0].params["amount"] == "an amount in EUR and an amount in USD"


def test_feed_and_lines_agree_on_order_and_cap(rows: list[ExportProceedsRow]) -> None:
    later = bill(amount("USD", "10"), number="SB-B", due=DUE + timedelta(days=5))
    sooner = bill(amount("USD", "10"), amount("GBP", "20"), number="SB-A")
    rows.extend([later, sooner])
    feed = asyncio.run(SOURCE.collect(cast(Any, object()), actx()))
    lines = asyncio.run(SOURCE.money_lines(cast(Any, object()), actx()))
    assert [a.subject_id for a in feed] == [sooner.declaration_id, later.declaration_id]
    assert [(r.subject_id, r.amount) for r in lines] == [
        (sooner.declaration_id, ("GBP", Decimal("20"))),
        (sooner.declaration_id, ("USD", Decimal("10"))),
        (later.declaration_id, ("USD", Decimal("10"))),
    ]
