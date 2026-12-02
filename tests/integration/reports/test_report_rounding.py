"""Report totals never drift from the engines owners compare them with (ADR 0109 §4, ADR 0103
amendment 1). The data is built so that rounding each row, or each bucket, gives a different
figure from rounding once: invoices whose base conversions end in half a minor unit (10.02 USD x
83.125 = 832.9125 INR, 10.02 EUR x 90.125 = 903.0525 INR), spread over two buckets and two currencies, and order lines whose balance
is a third of their value. Every displayed total is rounded once, half up, to the currency's
minor unit from the exact values, and the receivables-ageing report equals `GET /payments/ageing`
to the minor unit in FC and in the base currency, ungrouped, by buyer and per bucket."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import httpx
import pytest

from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.reports.support import (
    API,
    NOW,
    SO,
    fx,
    invoice,
    ok,
    order,
    party,
    product,
    report,
    so_line,
    total,
)

pytestmark = pytest.mark.asyncio
USD_RATE, EUR_RATE = Decimal("83.125"), Decimal("90.125")


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def inr(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def figure(value: str | None) -> Decimal:
    assert value is not None
    return Decimal(value)


async def _receivables(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    """Alpha: 3 USD invoices not yet due and 2 USD invoices 17 days late, 10.02 each;
    Busan: 2 EUR invoices not yet due, 10.02 each."""
    alpha = await party(client, ws, "Alpha Rounding Synthetic GmbH", ["customer"])
    busan = await party(client, ws, "Busan Rounding Synthetic Co", ["customer"], country="KR")
    item = await product(client, ws)
    plan = [
        (alpha, "USD", "10.0200", "2026-11-20"),
        (alpha, "USD", "10.0200", "2026-11-21"),
        (alpha, "USD", "10.0200", "2026-11-22"),
        (alpha, "USD", "10.0200", "2026-10-15"),
        (alpha, "USD", "10.0200", "2026-10-15"),
        (busan, "EUR", "10.0200", "2026-11-25"),
        (busan, "EUR", "10.0200", "2026-11-26"),
    ]
    for customer, currency, price, issued in plan:
        so = await order(client, ws, customer, [so_line(item, "1", price)], currency=currency)
        await invoice(client, ws, so["id"], issue_date=issued, payment_terms_days=30)
    await fx(client, ws, "USD", "INR", str(USD_RATE), "2026-11-30")
    await fx(client, ws, "EUR", "INR", str(EUR_RATE), "2026-11-30")
    return alpha, busan


def _bucket(block: dict[str, Any], code: str) -> str | None:
    found: str | None = next(b for b in block["buckets"] if b["bucket"] == code)["amount"]
    return found


async def test_ageing_report_totals_equal_the_ageing_engine(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    alpha, busan = await _receivables(client, ws)
    h = ws.headers()
    usd = [Decimal("10.02")] * 5
    eur = [Decimal("10.02")] * 2
    exact_total = sum(usd, Decimal(0)) * USD_RATE + sum(eur, Decimal(0)) * EUR_RATE
    # The drift this data creates: rows and buckets rounded first give other figures.
    rows_rounded = sum((inr(a * USD_RATE) for a in usd), Decimal(0)) + sum(
        (inr(a * EUR_RATE) for a in eur), Decimal(0)
    )
    per_bucket = (
        inr(3 * Decimal("10.02") * USD_RATE)
        + inr(2 * Decimal("10.02") * EUR_RATE)
        + inr(2 * Decimal("10.02") * USD_RATE)
    )
    assert inr(exact_total) == Decimal("5970.67")
    assert rows_rounded == Decimal("5970.65")
    assert per_bucket == Decimal("5970.68")

    data = await report(client, h, "receivables-ageing")
    engine = await ok(await client.get(f"{API}/payments/ageing?group_by=buyer", headers=h))
    # Foreign currency: the same exact sums.
    fc = {b["currency"]: b for b in engine["totals"]}
    assert total(data["totals"], "outstanding") == [
        ("EUR", "20.0400"),
        ("USD", "50.1000"),
    ]
    for code, amount in total(data["totals"], "outstanding"):
        assert figure(amount) == figure(fc[code]["total"])
    assert figure(total(data["totals"], "bucket_current")[1][1]) == figure(
        _bucket(fc["USD"], "current")
    )
    # Base currency: one rounding of the exact conversions, in both.
    [(code, base_total)] = total(data["totals"], "outstanding_base")
    assert code == "INR"
    assert figure(base_total) == inr(exact_total) == figure(engine["base"]["total"])
    # The rows still show each invoice rounded once.
    assert {r["values"]["outstanding_base"] for r in data["rows"]} == {"832.91", "903.05"}

    # By buyer: each subtotal equals the engine's group.
    grouped = await report(client, h, "receivables-ageing", group_by="customer")
    groups = {g["key"]: g for g in engine["groups"]}
    for block in grouped["groups"]:
        [(_, amount)] = total(block, "outstanding_base")
        assert figure(amount) == figure(groups[block["key"]]["base"]["total"])
    alpha_block = next(g for g in grouped["groups"] if g["key"] == alpha)
    assert total(alpha_block, "outstanding_base") == [
        ("INR", str(inr(5 * Decimal("10.02") * USD_RATE)))
    ]
    assert {g["key"] for g in grouped["groups"]} == {alpha, busan}

    # Per bucket: the report filtered to a bucket equals the engine's base bucket.
    for code in ("current", "1_30"):
        one = await report(client, h, "receivables-ageing", filters={"bucket": [code]})
        [(_, amount)] = total(one["totals"], "outstanding_base")
        assert figure(amount) == figure(_bucket(engine["base"], code))
    assert figure(_bucket(engine["base"], "current")) == inr(
        3 * Decimal("10.02") * USD_RATE + 2 * Decimal("10.02") * EUR_RATE
    )


async def test_realisation_pending_base_total_is_rounded_once(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _receivables(client, ws)
    data = await report(client, ws.headers(), "realisation-pending")
    exact = 5 * Decimal("10.02") * USD_RATE + 2 * Decimal("10.02") * EUR_RATE
    assert total(data["totals"], "outstanding_base") == [("INR", str(inr(exact)))]


async def test_order_book_balance_values_add_up_unrounded(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """Two lines worth 10.00 USD for 3 kg each, one kg of each cancelled: each balance is
    6.666…, shown as 6.67; the total is 13.33 (not 13.34), in USD and in INR."""
    h = ws.headers()
    alpha = await party(client, ws, "Alpha Thirds Synthetic GmbH", ["customer"])
    item = await product(client, ws)
    so = await order(
        client,
        ws,
        alpha,
        [so_line(item, "3", "3.3333", cost="1.1111"), so_line(item, "3", "3.3333", cost="1.1111")],
    )
    version = so["version"]
    for line in so["lines"]:
        r = await client.post(
            f"{SO}/{so['id']}/lines/{line['id']}/cancel",
            json={"qty": "1", "reason": "Synthetic: buyer reduced the order"},
            headers={**h, "If-Match": f'W/"{version}"'},
        )
        assert r.status_code == 200, r.text
        version = r.json()["version"]
    await fx(client, ws, "USD", "INR", str(USD_RATE), "2026-11-30")
    data = await report(client, h, "order-book")
    assert {r["values"]["balance_value"] for r in data["rows"]} == {"6.67"}
    assert {r["values"]["balance_value_base"] for r in data["rows"]} == {"554.17"}
    assert total(data["totals"], "balance_value") == [("USD", "13.33")]
    exact = Decimal("10.00") * 2 * 2 / 3
    assert total(data["totals"], "balance_value_base") == [("INR", str(inr(exact * USD_RATE)))]
    assert inr(exact * USD_RATE) == Decimal("1108.33")
    # Costs follow the same rule: 1.1111 x 2 kg x 2 lines = 4.4444 -> 4.44 (rows show 2.22 each).
    assert total(data["totals"], "balance_cost") == [("USD", "4.44")]
    grouped = await report(client, h, "order-book", group_by="order")
    assert total(grouped["groups"][0], "balance_value") == [("USD", "13.33")]
