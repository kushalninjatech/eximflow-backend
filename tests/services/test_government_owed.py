"""Owed by the government (#866): the pure build over money-at-risk lines. Hermetic; synthetic."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.core.money_at_risk_constants import MoneyAtRiskKind, SuggestedActionCode
from app.core.money_constants import FxRateBasis
from app.repositories.government_owed import ClaimFact, ScripFact
from app.schemas.alerts import AlertSubject
from app.schemas.money_at_risk import MoneyAtRiskAction, MoneyAtRiskLine
from app.services.money_at_risk.government import SCRIPS_GROUP, build_government_owed
from app.services.money_figures import Figures
from app.services.payments.realised_fx import BaseRate

AS_OF = date(2026, 12, 9)
ZONE = ZoneInfo("Asia/Kolkata")
FIG = Figures("INR", {})
FIG_USD = Figures(
    "INR", {"USD": BaseRate("USD", "INR", Decimal(80), date(2026, 12, 8), FxRateBasis.STORED)}
)


def _line(
    subject_type: str,
    subject_id: uuid.UUID,
    *,
    amount: str = "100",
    currency: str = "INR",
    kind: MoneyAtRiskKind = MoneyAtRiskKind.INCENTIVE_NOT_CREDITED,
    base: str | None = "100",
    key: str | None = None,
) -> MoneyAtRiskLine:
    return MoneyAtRiskLine(
        key=key or f"{kind.value}:{subject_type}:{subject_id}",
        kind=kind,
        kind_label=kind.value,
        currency=currency,
        amount=Decimal(amount),
        base_amount=Decimal(base) if base is not None else None,
        due_on=None,
        days_left=None,
        subject=AlertSubject(type=subject_type, id=subject_id, ref=None, href="/x"),
        explanation="because",
        suggested_action=MoneyAtRiskAction(code=SuggestedActionCode.FOLLOW_UP_CLAIM, label="Go"),
        first_seen_on=AS_OF,
    )


def _claim(programme: str, since: date | None, *, pack: str = "IN") -> tuple[uuid.UUID, ClaimFact]:
    cid = uuid.uuid4()
    return cid, ClaimFact(
        cid, pack, programme, "claimed", since, datetime(2026, 11, 1, 20, 0, tzinfo=UTC)
    )


def test_dedupe_order_and_groups() -> None:
    rodtep, rodtep_f = _claim("RODTEP", date(2026, 11, 9))
    refund, refund_f = _claim("IGST_REFUND", date(2026, 9, 10))
    old, old_f = _claim("OLD_SCHEME", None)  # unknown programme; created 2026-11-02 in IST
    future, future_f = _claim("DRAWBACK", date(2027, 1, 1))
    relief, relief_f = _claim("ADVANCE_AUTHORISATION", date(2026, 1, 1))
    unpriced, unpriced_f = _claim("ROSCTL", date(2026, 11, 9))
    scrip = uuid.uuid4()
    lines = [
        _line("incentive_claim", rodtep, amount="168500", base="168500"),
        # Same claim twice: the larger amount is kept, counted once.
        _line("incentive_claim", refund, amount="10", base="10"),
        _line(
            "incentive_claim",
            refund,
            amount="2000",
            currency="USD",
            base="160000",
            kind=MoneyAtRiskKind.INCENTIVE_UNCLAIMED,
        ),
        _line("incentive_claim", old, amount="5", base="5"),
        _line("incentive_claim", future, amount="7", base="7"),
        _line("incentive_claim", relief, amount="9999", base="9999"),
        _line("incentive_claim", unpriced, amount="50", currency="EUR", base=None),
        _line("scrip", scrip, amount="25000", base="25000", kind=MoneyAtRiskKind.SCRIP_EXPIRING),
        _line("invoice", uuid.uuid4(), amount="1000000", base="1000000"),
    ]
    claims = {c.id: c for c in (rodtep_f, refund_f, old_f, future_f, relief_f, unpriced_f)}
    scrips = {scrip: ScripFact(scrip, "active", date(2024, 12, 20))}

    built = build_government_owed(lines, claims, scrips, as_of=AS_OF, fig=FIG_USD, zone=ZONE)

    assert built.count == 6  # no invoice, no relief, the refund claim once
    assert [g.group for g in built.groups] == [
        "RODTEP",  # 168500
        "IGST_REFUND",  # USD 2000 at 80 = 160000
        "SCRIPS",
        "DRAWBACK",  # 7
        "OLD_SCHEME",  # 5
        "ROSCTL",  # no base amount: last
    ]
    kinds = {g.group: g.programme_kind for g in built.groups}
    assert kinds == {
        "IGST_REFUND": "refund",
        "RODTEP": "incentive",
        "SCRIPS": "scrip",
        "OLD_SCHEME": "other",
        "DRAWBACK": "drawback",
        "ROSCTL": "incentive",
    }
    labels = {g.group: g.label for g in built.groups}
    assert labels["OLD_SCHEME"] == "OLD_SCHEME"
    assert labels["SCRIPS"] == "Unused duty-credit scrips"
    assert labels["IGST_REFUND"] == "IGST refund on exports"
    refund_item = next(i for i in built.items if i.group == "IGST_REFUND")
    assert (refund_item.currency, refund_item.amount, refund_item.kind) == (
        "USD",
        Decimal(2000),
        MoneyAtRiskKind.INCENTIVE_UNCLAIMED,
    )
    days = {i.group: i.days_waiting for i in built.items}
    assert days["SCRIPS"] == 719  # issued 2024-12-20
    assert days["DRAWBACK"] == 0  # a declaration date in the future never goes negative
    assert days["OLD_SCHEME"] == 37  # created_at 2026-11-01 20:00 UTC = 2 Nov in IST
    # Oldest first; items without a base amount after those with one on equal days.
    assert built.items[0].group == "SCRIPS"
    assert built.oldest == built.items[0]
    order = [(i.days_waiting, i.base_amount is None) for i in built.items]
    assert order == sorted(order, key=lambda t: (-t[0], t[1]))
    # Totals: INR and USD separately; EUR has no rate, so no base.
    assert built.total.base is None
    assert built.total.missing_rates == ["EUR"]
    assert {a.currency: a.count for a in built.total.amounts} == {"EUR": 1, "INR": 4, "USD": 1}


def test_tie_goes_to_the_earlier_kind_and_empty_view() -> None:
    cid, fact = _claim("RODTEP", date(2026, 11, 9))
    both = [
        _line("incentive_claim", cid, kind=MoneyAtRiskKind.INCENTIVE_NOT_CREDITED),
        _line("incentive_claim", cid, kind=MoneyAtRiskKind.INCENTIVE_UNCLAIMED),
    ]
    built = build_government_owed(both, {cid: fact}, {}, as_of=AS_OF, fig=FIG, zone=ZONE)
    assert [i.kind for i in built.items] == [MoneyAtRiskKind.INCENTIVE_UNCLAIMED]

    empty = build_government_owed([], {}, {}, as_of=AS_OF, fig=FIG, zone=ZONE)
    assert (empty.count, empty.oldest, empty.groups, empty.items, empty.truncated) == (
        0,
        None,
        [],
        [],
        False,
    )
    assert empty.total.amounts == []
    assert empty.total.base == Decimal(0)


def test_cap_keeps_totals_over_all_lines() -> None:
    claims: dict[uuid.UUID, ClaimFact] = {}
    lines = []
    for n in range(201):
        cid, fact = _claim("RODTEP", date(2026, 11, 9))
        claims[cid] = fact
        lines.append(_line("incentive_claim", cid, amount="10", base="10", key=f"k{n:03d}"))
    built = build_government_owed(lines, claims, {}, as_of=AS_OF, fig=FIG, zone=ZONE)
    assert (len(built.items), built.truncated, built.count) == (200, True, 201)
    assert built.total.base == Decimal(2010)
    assert built.groups[0].count == 201

    only = build_government_owed(
        lines, claims, {}, as_of=AS_OF, fig=FIG, zone=ZONE, groups=["SCRIPS", SCRIPS_GROUP]
    )
    assert (only.count, only.items, only.oldest) == (0, [], None)
    assert [g.group for g in only.groups] == ["RODTEP"]


def test_a_capped_collection_is_truncated() -> None:
    cid, fact = _claim("RODTEP", date(2026, 11, 9))
    lines = [_line("incentive_claim", cid)]
    plain = build_government_owed(lines, {cid: fact}, {}, as_of=AS_OF, fig=FIG, zone=ZONE)
    capped = build_government_owed(
        lines, {cid: fact}, {}, as_of=AS_OF, fig=FIG, zone=ZONE, capped=True
    )
    assert plain.truncated is False
    assert capped.truncated is True
    assert capped.count == 1
