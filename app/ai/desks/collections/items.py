"""The collections desk's plan: rule codes over the snapshot's facts (pure, ADR 0456
"Collections desk (#82)").

Every deadline comes from a record or a pack: the invoice's due date and the ageing buckets
(`payments.ageing`), the realisation period of the workspace's pack (or a realisation record's
extended deadline), an incentive claim's deadline, the maturity of the bill under the LC. An item
without such a source has no deadline (never a guess). "Today" is the workspace's local date, as
the ageing report counts it. The same items are the invoice's Next steps with every AI switch
off. Amounts in titles are exact, formatted to the currency's minor unit.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.ai.desks.candidates import OpenItem
from app.ai.desks.snapshot import Snapshot
from app.core import copy
from app.core.payment_constants import AgeingBucket, InvoiceStatus
from app.packs.base import add_months
from app.services.payments.ageing import BUCKET_DAYS, bucket_for
from app.services.payments.money import digits, round_money

# A due date this close (days) raises `invoice_due_soon`.
DUE_SOON_DAYS = 7
# A short payment is settled (booked or answered by the buyer) within this long of the due date.
SHORT_PAYMENT_GRACE = timedelta(days=7)
# Realisation deadlines this close (days) move the item up.
PROCEEDS_URGENT_DAYS = 30

# Priorities: lower comes first.
PRIORITY = {
    "complaint_open": 10,
    "short_payment": 20,
    "invoice_overdue": 30,
    "lc_maturity": 35,
    "payment_advice_unmatched": 40,
    "advance_unapplied": 45,
    "invoice_due_soon": 50,
    "incentive_blocker": 55,
    "proceeds_deadline": 60,
    "proceeds_deadline_urgent": 15,
}
# --- #883 bank advice chase
PRIORITY["bank_advice_missing"] = 58
# --- end #883

OPEN = frozenset({InvoiceStatus.OPEN.value, InvoiceStatus.PARTIALLY_PAID.value})
# Nothing more to collect and nothing to realise.
CLOSED = frozenset({InvoiceStatus.CANCELLED.value, InvoiceStatus.CREDITED.value})


def _s(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _d(value: object) -> Decimal | None:
    return value if isinstance(value, Decimal) else None


def as_day(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def zone(snapshot: Snapshot) -> ZoneInfo:
    """The workspace's time zone (UTC when unknown)."""
    try:
        return ZoneInfo(_s(snapshot.value("tenant.timezone")) or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def day_start(day: date, tz: ZoneInfo) -> datetime:
    """A date deadline as a time: midnight starting that day in the workspace's zone (the same
    calendar as its "today"), in UTC."""
    return datetime.combine(day, time(0, 0), tz).astimezone(UTC)


def amount(value: Decimal, currency: str) -> str:
    """`18,355.00`: exact, to the currency's minor unit, never through a float."""
    return f"{round_money(value, currency):,.{digits(currency)}f}"


def money(value: Decimal, currency: str) -> str:
    return f"{currency} {amount(value, currency)}"


def today(snapshot: Snapshot, now: datetime) -> date:
    """The workspace's local date (the ageing report's `today`)."""
    return now.astimezone(zone(snapshot)).date()


def invoice_ref(snapshot: Snapshot) -> str:
    return _s(snapshot.value("invoice.ref")) or copy.DESK_COLLECTIONS["no_invoice_number"]


def currency(snapshot: Snapshot) -> str:
    return _s(snapshot.value("invoice.currency")) or "USD"


def outstanding(snapshot: Snapshot) -> Decimal:
    return _d(snapshot.value("invoice.outstanding")) or Decimal(0)


def is_open(snapshot: Snapshot) -> bool:
    return snapshot.value("invoice.status") in OPEN and outstanding(snapshot) > 0


def is_short_payment(snapshot: Snapshot) -> bool:
    """A receipt in the invoice's currency left a balance within the bank-charges band."""
    band = _d(snapshot.value("charges.band"))
    left = outstanding(snapshot)
    return (
        is_open(snapshot)
        and count(snapshot.value("receipt.count")) > 0
        and snapshot.value("receipt.cross_currency") is not True
        and band is not None
        and Decimal(0) < left <= band
    )


def is_converted_short(snapshot: Snapshot) -> bool:
    """A receipt converted from another currency left a balance within the band: no guess at
    bank charges across currencies; a person checks the match (`payment_advice_unmatched`)."""
    band = _d(snapshot.value("charges.band"))
    left = outstanding(snapshot)
    return (
        is_open(snapshot)
        and snapshot.value("receipt.cross_currency") is True
        and count(snapshot.value("receipt.fx.count")) > 0
        and band is not None
        and Decimal(0) < left <= band
    )


def proceeds_deadline(snapshot: Snapshot) -> date | None:
    """A realisation record's deadline (extended by the bank) wins; else the invoice date plus
    the pack's period for that date and currency."""
    recorded = as_day(snapshot.value("realisation.deadline"))
    if recorded is not None:
        return recorded
    issued = as_day(snapshot.value("invoice.issue_date"))
    months = snapshot.value("realisation.months")
    if issued is None or count(months) <= 0:
        return None
    return add_months(issued, count(months))


def needs_realisation(snapshot: Snapshot) -> bool:
    return (
        snapshot.value("realisation.rule") is True
        and snapshot.value("invoice.direction") == "export"
        and snapshot.value("invoice.status") not in CLOSED
        and snapshot.value("realisation.realised") is not True
    )


def is_done(snapshot: Snapshot) -> bool:
    """Paid (and realised where the pack asks for it), credited, or cancelled."""
    status = snapshot.value("invoice.status")
    if status in CLOSED:
        return True
    return status == InvoiceStatus.PAID.value and not needs_realisation(snapshot)


def complaint_open(snapshot: Snapshot) -> bool:
    return count(snapshot.value("complaint.count")) > 0


def next_boundary(due: date, bucket: AgeingBucket) -> date | None:
    """The day the invoice moves into the next ageing bucket (None for the last)."""
    high = BUCKET_DAYS[bucket][1]
    return due + timedelta(days=high + 1) if high is not None else None


def items_for(snapshot: Snapshot, now: datetime) -> list[OpenItem]:
    if not snapshot.facts or snapshot.value("invoice.status") in (
        InvoiceStatus.DRAFT.value,
        InvoiceStatus.CANCELLED.value,
    ):
        return []
    items: list[OpenItem] = []
    names = copy.DESK_COLLECTIONS_ITEMS
    ccy = currency(snapshot)
    ref = invoice_ref(snapshot)
    local = today(snapshot, now)
    tz = zone(snapshot)

    def item(
        code: str,
        part: str | None,
        title: str,
        facts: list[str],
        *,
        priority: str = "",
        **kw: object,
    ) -> None:
        key = f"{code}:{part}" if part else code
        present = [f for f in facts if f in snapshot.facts]
        items.append(
            OpenItem.model_validate(
                {
                    "key": key[:80],
                    "title": title[:200],
                    "priority": PRIORITY[priority or code],
                    "facts": tuple(present),
                    "provenance": snapshot.least_trusted(present),
                    **kw,
                }
            )
        )

    seen: set[str] = set()

    def unmatched(prefix: str, left_over: list[str] | None = None) -> None:
        """`payment_advice_unmatched:<payment id>` for a payment recorded as `<prefix>.*`."""
        pid = _s(snapshot.value(f"{prefix}.id"))
        value = _d(snapshot.value(f"{prefix}.amount"))
        pccy = _s(snapshot.value(f"{prefix}.currency"))
        if pid is None or value is None or pccy is None or value <= 0 or pid in seen:
            return
        seen.add(pid)
        on = as_day(snapshot.value(f"{prefix}.value_date"))
        item(
            "payment_advice_unmatched",
            pid,
            names["payment_advice_unmatched"].format(
                amount=money(value, pccy), date=on.isoformat() if on else "-"
            ),
            [
                f"{prefix}.amount",
                f"{prefix}.currency",
                f"{prefix}.value_date",
                *(left_over or []),
            ],
            waiting_on="person",
        )

    # Open complaints pause the reminder ladder.
    for n in range(count(snapshot.value("complaint.count"))):
        cid = _s(snapshot.value(f"complaint.{n}.id"))
        if cid is None:
            continue
        item(
            "complaint_open",
            cid,
            names["complaint_open"].format(
                ref=_s(snapshot.value(f"complaint.{n}.ref")) or copy.DESK_COLLECTIONS["no_ref"]
            ),
            [f"complaint.{n}.id", f"complaint.{n}.ref"],
            waiting_on="person",
        )

    due = as_day(snapshot.value("invoice.due_date"))
    left = outstanding(snapshot)
    balance = ["invoice.outstanding", "invoice.due_date", "invoice.currency"]
    if is_open(snapshot) and is_short_payment(snapshot):
        received = _d(snapshot.value("receipt.received")) or Decimal(0)
        total = _d(snapshot.value("invoice.total")) or Decimal(0)
        item(
            "short_payment",
            None,
            names["short_payment"].format(
                received=money(received, ccy),
                total=amount(total, ccy),
                short=amount(left, ccy),
            ),
            [*balance, "invoice.total", "receipt.received", "charges.band"],
            deadline=day_start(due + SHORT_PAYMENT_GRACE, tz) if due else None,
            waiting_on="person",
        )
    elif is_converted_short(snapshot):
        for n in range(count(snapshot.value("receipt.fx.count"))):
            unmatched(
                f"receipt.fx.{n}", left_over=[*balance, "receipt.cross_currency", "charges.band"]
            )
    elif is_open(snapshot) and due is not None:
        bucket = bucket_for(due, local)
        if bucket is AgeingBucket.CURRENT:
            if (due - local).days <= DUE_SOON_DAYS:
                item(
                    "invoice_due_soon",
                    None,
                    names["invoice_due_soon"].format(
                        invoice=ref, amount=money(left, ccy), date=due.isoformat()
                    ),
                    balance,
                    deadline=day_start(due, tz),
                    waiting_on="buyer",
                )
        else:
            boundary = next_boundary(due, bucket)
            item(
                "invoice_overdue",
                bucket.value,
                names["invoice_overdue"].format(
                    invoice=ref,
                    amount=money(left, ccy),
                    bucket=copy.BUCKET_LABELS[bucket.value].lower(),
                ),
                balance,
                deadline=day_start(boundary, tz) if boundary else None,
                waiting_on="buyer",
            )

    if is_open(snapshot):
        for n in range(count(snapshot.value("advice.count"))):
            unmatched(f"advice.{n}")
        for n in range(count(snapshot.value("advance.count"))):
            aid = _s(snapshot.value(f"advance.{n}.id"))
            value = _d(snapshot.value(f"advance.{n}.amount"))
            accy = _s(snapshot.value(f"advance.{n}.currency"))
            if aid is None or value is None or accy is None or value <= 0:
                continue
            item(
                "advance_unapplied",
                aid,
                names["advance_unapplied"].format(amount=money(value, accy), invoice=ref),
                [f"advance.{n}.amount", f"advance.{n}.currency"],
                waiting_on="person",
            )
        maturity = as_day(snapshot.value("lc.maturity"))
        lc_amount = _d(snapshot.value("lc.amount"))
        if snapshot.value("lc.present") is True and maturity is not None:
            item(
                "lc_maturity",
                None,
                names["lc_maturity"].format(
                    ref=_s(snapshot.value("lc.ref")) or copy.DESK_COLLECTIONS["no_ref"],
                    date=maturity.isoformat(),
                    amount=money(lc_amount, _s(snapshot.value("lc.currency")) or ccy)
                    if lc_amount is not None
                    else money(left, ccy),
                ),
                ["lc.maturity", "lc.amount", "lc.currency"],
                deadline=day_start(maturity, tz),
                waiting_on="bank",
            )

    for n in range(count(snapshot.value("incentive.count"))):
        cid = _s(snapshot.value(f"incentive.{n}.id"))
        if cid is None:
            continue
        blockers = snapshot.value(f"incentive.{n}.blockers")
        codes = [b for b in blockers if isinstance(b, str)] if isinstance(blockers, list) else []
        until = as_day(snapshot.value(f"incentive.{n}.deadline"))
        item(
            "incentive_blocker",
            cid,
            names["incentive_blocker"].format(
                programme=_s(snapshot.value(f"incentive.{n}.programme"))
                or copy.DESK_COLLECTIONS["no_ref"],
                blockers=", ".join(c.replace("_", " ") for c in codes)
                or copy.DESK_COLLECTIONS["no_blocker"],
            ),
            [f"incentive.{n}.blockers", f"incentive.{n}.deadline"],
            deadline=day_start(until, tz) if until else None,
            waiting_on="person",
        )

    if needs_realisation(snapshot):
        by = proceeds_deadline(snapshot)
        urgent = by is not None and (by - local).days <= PROCEEDS_URGENT_DAYS
        item(
            "proceeds_deadline",
            None,
            names["proceeds_deadline"].format(invoice=ref, date=by.isoformat())
            if by
            else names["proceeds_deadline_open"].format(invoice=ref),
            [
                "realisation.rule",
                "realisation.months",
                "realisation.deadline",
                "realisation.realised",
                "invoice.issue_date",
            ],
            priority="proceeds_deadline_urgent" if urgent else "proceeds_deadline",
            deadline=day_start(by, tz) if by else None,
            waiting_on="person",
        )

    # --- #883 bank advice chase
    from app.core.bank_advice_constants import BANK_ADVICE_FOLLOW_UP_DAYS, BANK_ADVICE_WAIT_DAYS

    # A payment realised against the invoice with no inward remittance mapped after the wait:
    # ask the bank, one round every follow-up period (ADR 0456 "Bank advice chase (#883)").
    if snapshot.value("bank_advice.rule") is True and not is_done(snapshot):
        document = _s(snapshot.value("bank_advice.document")) or ""
        for n in range(count(snapshot.value("bank_advice.count"))):
            pid = _s(snapshot.value(f"bank_advice.{n}.payment_id"))
            on = as_day(snapshot.value(f"bank_advice.{n}.realised_on"))
            value = _d(snapshot.value(f"bank_advice.{n}.amount"))
            pccy = _s(snapshot.value(f"bank_advice.{n}.currency")) or ccy
            if pid is None or on is None or value is None:
                continue
            days = (local - on).days
            if days < BANK_ADVICE_WAIT_DAYS:
                continue
            round_ = (days - BANK_ADVICE_WAIT_DAYS) // BANK_ADVICE_FOLLOW_UP_DAYS
            next_round = on + timedelta(
                days=BANK_ADVICE_WAIT_DAYS + (round_ + 1) * BANK_ADVICE_FOLLOW_UP_DAYS
            )
            item(
                "bank_advice_missing",
                f"{pid}:{round_}",
                names["bank_advice_missing"].format(
                    document=document,
                    amount=money(value, pccy),
                    date=on.isoformat(),
                    invoice=ref,
                ),
                [
                    "bank_advice.rule",
                    "bank_advice.document",
                    f"bank_advice.{n}.payment_id",
                    f"bank_advice.{n}.realised_on",
                    f"bank_advice.{n}.amount",
                    f"bank_advice.{n}.currency",
                    f"bank_advice.{n}.account",
                ],
                deadline=day_start(next_round, tz),
                waiting_on="bank",
            )
    # --- end #883
    return items
