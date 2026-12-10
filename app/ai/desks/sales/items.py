"""The sales desk's plan: rule codes over the snapshot's facts (pure, ADR 0456 "Sales desk (#83)").

Every deadline comes from a record: the requirement's creation, the time our clarifying question
went out, a quotation's validity (in the workspace's time zone), the buyer's response, the time
the buyer's PO was captured. An item without such a source has no deadline (never a guess). The
same items are the enquiry's Next steps with every AI switch off.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.ai.desks.candidates import OpenItem
from app.ai.desks.sales.snapshot import zone_of
from app.ai.desks.snapshot import Snapshot
from app.core import copy

# A sent quotation is followed up this many days before its validity ends (workspace time zone).
QUOTE_FOLLOW_UP_DAYS = 3
# Our turnaround on an enquiry: a quotation (or the clarifying question) within two days.
RESPONSE_DAYS = timedelta(days=2)
CLARIFY_REPLY_DAYS = timedelta(days=3)
COUNTER_DAYS = timedelta(days=2)
PO_COMPARE_DAYS = timedelta(days=1)

# Priorities: lower comes first.
PRIORITY = {
    "rfq_gaps": 10,
    "counter_offer_open": 15,
    "po_differences_open": 18,
    "po_received_to_compare": 20,
    "clarifying_question_unanswered": 25,
    "quotation_unsent": 30,
    "quotation_draft_ready": 35,
    "quotation_to_draft": 40,
    "quotation_expiring": 45,
}

# Before a quotation goes out: gaps, the clarifying question, drafting.
ENQUIRY_OPEN = frozenset({"new", "analysing"})
# A new quotation may still be drafted (an earlier one expired or was rejected).
QUOTABLE = frozenset({"new", "analysing", "quoted"})
CLOSED = frozenset({"lost", "cancelled"})
# Sales order statuses at which the buyer's PO can still be compared (before confirmation).
ORDER_OPEN = frozenset({"draft", "pi_issued"})
COUNTERED = frozenset({"countered", "mixed"})
_NOT_KEY = re.compile(r"[^a-z0-9_.\-]+")


def dt(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return None


def s(value: object) -> str | None:
    return value if isinstance(value, str) else None


def strs(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def count(snapshot: Snapshot, key: str) -> int:
    value = snapshot.value(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def ref_key(ref: str) -> str:
    """A record number as an item-key segment (`QT-26-114` -> `qt-26-114`)."""
    return _NOT_KEY.sub("-", ref.lower()).strip("-")[:40] or "x"


def enquiry_ref(snapshot: Snapshot) -> str:
    return s(snapshot.value("req.ref")) or str(snapshot.subject_id)


def quote_name(snapshot: Snapshot, n: int) -> str:
    ref = s(snapshot.value(f"q.{n}.ref")) or copy.DESK_SALES["no_number"]
    rev = snapshot.value(f"q.{n}.revision")
    if isinstance(rev, int) and rev > 1:
        return copy.DESK_SALES["revision"].format(ref=ref, revision=rev)
    return ref


def buyer_name(snapshot: Snapshot) -> str:
    return s(snapshot.value("party.buyer.name")) or copy.DESK_SALES["the_buyer"]


def zone(snapshot: Snapshot) -> ZoneInfo:
    return zone_of(s(snapshot.value("workspace.time_zone")))


def follow_up_at(snapshot: Snapshot, valid_until: date) -> datetime:
    """`valid_until - 3 days` at 00:00 in the workspace's time zone, as UTC."""
    day = valid_until - timedelta(days=QUOTE_FOLLOW_UP_DAYS)
    return datetime.combine(day, time(0, 0), tzinfo=zone(snapshot)).astimezone(UTC)


def validity_today(now: datetime) -> date:
    """The day a validity is compared with: the UTC date, as `Mark as sent` and the quotation
    expiry timer use (`order_support.today()`), so the desk never calls a quotation sendable
    that the send would refuse."""
    return now.astimezone(UTC).date()


def quotation_keys(snapshot: Snapshot) -> dict[int, str]:
    """Each quotation's key segment: its number, or its id when two numbers collide."""
    out: dict[int, str] = {}
    seen: set[str] = set()
    for n in range(count(snapshot, "q.count")):
        key = ref_key(s(snapshot.value(f"q.{n}.ref")) or "")
        if key in seen or key == "x":
            key = (s(snapshot.value(f"q.{n}.id")) or str(n)).replace("-", "")[:32]
        seen.add(key)
        out[n] = key
    return out


def quotation_index(snapshot: Snapshot, part: str) -> int | None:
    return next((n for n, k in quotation_keys(snapshot).items() if k == part), None)


def sendable(snapshot: Snapshot, n: int, now: datetime) -> bool:
    """A draft that may go out as it is: lines, every price, a validity not yet passed, a named
    place for its Incoterm and no margin sign-off outstanding (the gates `Mark as sent` checks)."""
    valid = snapshot.value(f"q.{n}.valid_until")
    return (
        isinstance(valid, date)
        and valid >= validity_today(now)
        and snapshot.value(f"q.{n}.margin_blocked") is False
        and snapshot.value(f"q.{n}.place_ok") is True
    )


def total(snapshot: Snapshot, n: int) -> Decimal | None:
    value = snapshot.value(f"q.{n}.total")
    return value if isinstance(value, Decimal) and value > 0 else None


def is_done(snapshot: Snapshot) -> bool:
    """Lost or cancelled; or won and its sales order past the PO comparison (confirmed on)."""
    status = snapshot.value("req.status")
    if status in CLOSED:
        return True
    if status == "won":
        return snapshot.value("so.status") not in ORDER_OPEN
    return False


def items_for(snapshot: Snapshot, now: datetime) -> list[OpenItem]:
    if not snapshot.facts or is_done(snapshot):
        return []
    items: list[OpenItem] = []
    names = copy.DESK_SALES_ITEMS
    ref = enquiry_ref(snapshot)
    status = s(snapshot.value("req.status"))
    created = dt(snapshot.value("req.created_at"))
    respond_by = created + RESPONSE_DAYS if created else None

    def item(code: str, part: str | None, title: str, facts: list[str], **kw: object) -> None:
        present = [f for f in facts if f in snapshot.facts]
        items.append(
            OpenItem.model_validate(
                {
                    "key": (f"{code}:{part}" if part else code)[:80],
                    "title": title[:200],
                    "priority": PRIORITY[code],
                    "facts": tuple(present),
                    "provenance": snapshot.least_trusted(present),
                    **kw,
                }
            )
        )

    # Before any quotation: the gaps in the enquiry and the question we asked about them.
    gaps = strs(snapshot.value("analysis.gaps"))
    sent = dt(snapshot.value("clarify.sent_at"))
    if status in ENQUIRY_OPEN and count(snapshot, "q.live") == 0:
        if gaps and sent is None:
            labels = ", ".join(copy.DESK_SALES_FIELDS.get(g, g) for g in gaps)
            item(
                "rfq_gaps",
                None,
                names["rfq_gaps"].format(ref=ref, fields=labels),
                ["analysis.gaps", "req.created_at", "clarify.pending"],
                deadline=respond_by,
                waiting_on="person",
            )
        elif sent is not None and snapshot.value("clarify.replied") is not True:
            item(
                "clarifying_question_unanswered",
                None,
                names["clarifying_question_unanswered"].format(ref=ref, buyer=buyer_name(snapshot)),
                ["clarify.sent_at", "clarify.replied"],
                deadline=sent + CLARIFY_REPLY_DAYS,
                waiting_on="buyer",
            )

    # No live quotation yet: one to draft (after the analysis, or once a person typed lines).
    analysed = snapshot.value("analysis.done") is True or count(snapshot, "req.lines") > 0
    if status in QUOTABLE and analysed and count(snapshot, "q.live") == 0:
        item(
            "quotation_to_draft",
            None,
            names["quotation_to_draft"].format(ref=ref),
            ["analysis.done", "req.lines", "q.live", "req.created_at"],
            deadline=respond_by,
            waiting_on="person",
        )

    keys = quotation_keys(snapshot)
    for n in range(count(snapshot, "q.count")):
        q = quote_name(snapshot, n)
        qstatus = snapshot.value(f"q.{n}.status")
        base = [f"q.{n}.status", f"q.{n}.lines", f"q.{n}.priced"]
        if qstatus == "draft":
            if count(snapshot, f"q.{n}.lines") == 0 or snapshot.value(f"q.{n}.priced") is not True:
                # Lines or prices still missing: the quotation is still being drafted.
                item(
                    "quotation_to_draft",
                    keys[n],
                    names["quotation_to_finish"].format(quotation=q),
                    [*base, "req.created_at"],
                    deadline=respond_by,
                    waiting_on="person",
                )
            elif snapshot.value(f"q.{n}.emailed") is True:
                # Emailed already (or approved and on its way): a person marks it sent.
                item(
                    "quotation_unsent",
                    keys[n],
                    names["quotation_emailed"].format(quotation=q, buyer=buyer_name(snapshot)),
                    [*base, f"q.{n}.emailed"],
                    deadline=respond_by,
                    waiting_on="person",
                )
            elif sendable(snapshot, n, now):
                item(
                    "quotation_unsent",
                    keys[n],
                    names["quotation_unsent"].format(quotation=q, buyer=buyer_name(snapshot)),
                    [
                        *base,
                        f"q.{n}.valid_until",
                        f"q.{n}.total",
                        f"q.{n}.document",
                        f"q.{n}.document_stale",
                    ],
                    deadline=respond_by,
                    waiting_on="person",
                )
            else:
                item(
                    "quotation_draft_ready",
                    keys[n],
                    names["quotation_draft_ready"].format(quotation=q),
                    [*base, f"q.{n}.valid_until", f"q.{n}.margin_blocked", f"q.{n}.place_ok"],
                    deadline=respond_by,
                    waiting_on="person",
                )
        elif qstatus == "sent":
            response = snapshot.value(f"q.{n}.response")
            answered = dt(snapshot.value(f"q.{n}.response_at"))
            valid = snapshot.value(f"q.{n}.valid_until")
            if response in COUNTERED:
                item(
                    "counter_offer_open",
                    keys[n],
                    names["counter_offer_open"].format(quotation=q, buyer=buyer_name(snapshot)),
                    [f"q.{n}.response", f"q.{n}.response_at"],
                    deadline=answered + COUNTER_DAYS if answered else None,
                    waiting_on="person",
                )
            elif (
                count(snapshot, f"q.{n}.responses") == 0
                and isinstance(valid, date)
                and valid >= validity_today(now)
            ):
                # Raised from sending (not only inside the window), so the case has a time to
                # wake at: the follow-up waits until the window opens (ADR 0456 "Sales desk").
                item(
                    "quotation_expiring",
                    keys[n],
                    names["quotation_expiring"].format(
                        quotation=q,
                        date=f"{valid.day} {valid:%b}",
                        buyer=buyer_name(snapshot),
                    ),
                    [f"q.{n}.valid_until", f"q.{n}.sent_at", f"q.{n}.responses"],
                    deadline=follow_up_at(snapshot, valid),
                    waiting_on="buyer",
                )

    # The buyer's PO against the order the enquiry became.
    if snapshot.value("po.present") is True and snapshot.value("so.status") in ORDER_OPEN:
        rev = snapshot.value("po.revision")
        part = f"r{rev}" if isinstance(rev, int) else None
        order = s(snapshot.value("so.ref")) or copy.DESK_SALES["no_number"]
        received = dt(snapshot.value("po.received_at"))
        if snapshot.value("po.reviewed") is not True:
            item(
                "po_received_to_compare",
                part,
                names["po_received_to_compare"].format(order=order),
                ["po.reviewed", "po.received_at"],
                deadline=received + PO_COMPARE_DAYS if received else None,
                waiting_on="person",
            )
        diffs = strs(snapshot.value("po.diffs"))
        if diffs:
            item(
                "po_differences_open",
                part,
                names["po_differences_open"].format(order=order, count=len(diffs)),
                ["po.diffs", "po.rejected"],
                waiting_on="person",
            )
    return items
