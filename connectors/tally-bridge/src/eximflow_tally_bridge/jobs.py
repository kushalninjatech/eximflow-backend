"""The lease EximFlow hands the bridge, parsed strictly (docs/plans/C7-tally.md, "Bridge protocol").

Money arrives as decimal strings and stays `Decimal`; a JSON number for an amount is refused (it may
already have lost precision). An item the bridge can't read becomes a `JobItem` with a `problem`:
it is never sent to Tally and is reported back as `rejected` with that message, so a person sees
it. Unknown extra keys are ignored (a newer server may add fields).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

AMOUNT = re.compile(r"^\d{1,15}(\.\d{1,6})?$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# XML 1.0 can't carry most control characters; Tally names never contain them.
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
MAX_TEXT = 500
MAX_ENTRIES = 200
MAX_ITEMS = 100


class Op(StrEnum):
    LEDGER_UPSERT = "ledger.upsert"
    VOUCHER_CREATE = "voucher.create"
    VOUCHER_CANCEL = "voucher.cancel"
    MASTERS_EXPORT = "masters.export"


class Side(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"


class BillType(StrEnum):
    NEW_REF = "New Ref"
    AGST_REF = "Agst Ref"


class LedgerAction(StrEnum):
    CREATE = "create"
    ALTER = "alter"


class MasterKind(StrEnum):
    LEDGER = "ledger"
    GROUP = "group"
    VOUCHER_TYPE = "voucher_type"
    STOCK_ITEM = "stock_item"


class JobFormatError(ValueError):
    """The item (or the lease) doesn't follow the protocol; the message says how."""


@dataclass(frozen=True)
class BillAllocation:
    name: str
    type: BillType
    amount: Decimal


@dataclass(frozen=True)
class LedgerEntry:
    ledger: str
    side: Side
    amount: Decimal
    is_party: bool = False
    bills: tuple[BillAllocation, ...] = ()


@dataclass(frozen=True)
class Voucher:
    type: str
    number: str | None
    date: date
    narration: str | None
    entries: tuple[LedgerEntry, ...]

    def totals(self) -> tuple[Decimal, Decimal]:
        debit = sum((e.amount for e in self.entries if e.side is Side.DEBIT), Decimal(0))
        credit = sum((e.amount for e in self.entries if e.side is Side.CREDIT), Decimal(0))
        return debit, credit


@dataclass(frozen=True)
class Ledger:
    name: str
    action: LedgerAction
    parent: str
    mailing_name: str | None = None
    address: tuple[str, ...] = ()
    country: str | None = None
    state: str | None = None
    pincode: str | None = None
    email: str | None = None
    bill_wise: bool = True


@dataclass(frozen=True)
class CancelVoucher:
    type: str
    number: str
    date: date
    narration: str | None


@dataclass(frozen=True)
class MastersExport:
    kinds: tuple[MasterKind, ...]


type ItemBody = Ledger | Voucher | CancelVoucher | MastersExport


@dataclass(frozen=True)
class JobItem:
    id: str
    op: str
    body: ItemBody | None = None
    # Set when the item can't be carried out by this bridge; reported as `rejected`.
    problem: str | None = None
    # Optional `generation`: raised by EximFlow only when a person presses Retry. An item the
    # bridge marked `in_doubt` is sent again only for a higher generation (never because a lease
    # ran out). Absent → 0.
    generation: int = 0


@dataclass(frozen=True)
class Job:
    id: str
    company: str | None
    lease_expires_at: datetime | None
    items: tuple[JobItem, ...]


@dataclass(frozen=True)
class Lease:
    jobs: tuple[Job, ...]
    poll_after_s: float | None = None
    # Jobs left out because their id or shape was unreadable (their lease runs out on the server).
    skipped: int = 0


def parse_lease(data: object) -> Lease:
    """The whole `GET /bridge/tally/jobs` answer. A malformed job or item id is a format error
    for that job only (its other items can't be reported without ids, so the job is skipped and
    its lease runs out on the server)."""
    obj = _object(data, "lease")
    jobs_raw = obj.get("jobs", [])
    if not isinstance(jobs_raw, list):
        raise JobFormatError("lease.jobs must be a list")
    poll = obj.get("poll_after_s")
    poll_after: float | None = None
    if isinstance(poll, int | float) and not isinstance(poll, bool) and 0 <= poll <= 86_400:
        poll_after = float(poll)
    jobs: list[Job] = []
    skipped = 0
    for raw in jobs_raw:
        try:
            jobs.append(parse_job(raw))
        except JobFormatError:
            skipped += 1
    return Lease(jobs=tuple(jobs), poll_after_s=poll_after, skipped=skipped)


def parse_job(data: object) -> Job:
    obj = _object(data, "job")
    job_id = _id(obj.get("id"), "job.id")
    company = _optional_text(obj, "company", "job.company")
    expires = obj.get("lease_expires_at")
    lease_expires_at: datetime | None = None
    if isinstance(expires, str):
        try:
            lease_expires_at = datetime.fromisoformat(expires)
        except ValueError:
            lease_expires_at = None
    items_raw = obj.get("items", [])
    if not isinstance(items_raw, list) or len(items_raw) > MAX_ITEMS:
        raise JobFormatError(f"job.items must be a list of at most {MAX_ITEMS} items")
    return Job(
        id=job_id,
        company=company,
        lease_expires_at=lease_expires_at,
        items=tuple(parse_item(i) for i in items_raw),
    )


def parse_item(data: object) -> JobItem:
    """Never raises for a readable id: problems are carried on the item."""
    obj = _object(data, "item")
    item_id = _id(obj.get("id"), "item.id")
    raw_generation = obj.get("generation", 0)
    generation = (
        raw_generation
        if isinstance(raw_generation, int)
        and not isinstance(raw_generation, bool)
        and 0 <= raw_generation <= 1_000_000
        else 0
    )
    op = obj.get("op")
    if not isinstance(op, str):
        return JobItem(
            id=item_id, op="", problem="The job item has no operation.", generation=generation
        )
    try:
        kind = Op(op)
    except ValueError:
        return JobItem(
            id=item_id,
            op=op[:60],
            problem=f"This bridge version does not support {op[:60]}; update the bridge.",
            generation=generation,
        )
    try:
        body = _BODY_PARSERS[kind](obj)
    except JobFormatError as exc:
        return JobItem(
            id=item_id, op=op, problem=f"The job item is not valid: {exc}", generation=generation
        )
    return JobItem(id=item_id, op=op, body=body, generation=generation)


def _ledger(obj: Mapping[str, Any]) -> Ledger:
    raw = _object(obj.get("ledger"), "ledger")
    action = _enum(LedgerAction, raw.get("action"), "ledger.action must be create or alter")
    address_raw = raw.get("address") or []
    if not isinstance(address_raw, list) or len(address_raw) > 10:
        raise JobFormatError("ledger.address must be a list of at most 10 lines")
    address = tuple(_text(line, "ledger.address") for line in address_raw)
    bill_wise = raw.get("bill_wise", True)
    if not isinstance(bill_wise, bool):
        raise JobFormatError("ledger.bill_wise must be true or false")
    return Ledger(
        name=_required_text(raw, "name", "ledger.name"),
        action=action,
        parent=_required_text(raw, "parent", "ledger.parent"),
        mailing_name=_optional_text(raw, "mailing_name", "ledger.mailing_name"),
        address=address,
        country=_optional_text(raw, "country", "ledger.country"),
        state=_optional_text(raw, "state", "ledger.state"),
        pincode=_optional_text(raw, "pincode", "ledger.pincode"),
        email=_optional_text(raw, "email", "ledger.email"),
        bill_wise=bill_wise,
    )


def _voucher(obj: Mapping[str, Any]) -> Voucher:
    raw = _object(obj.get("voucher"), "voucher")
    entries_raw = raw.get("entries")
    if not isinstance(entries_raw, list) or not 2 <= len(entries_raw) <= MAX_ENTRIES:
        raise JobFormatError(f"voucher.entries must list 2 to {MAX_ENTRIES} entries")
    voucher = Voucher(
        type=_required_text(raw, "type", "voucher.type"),
        number=_optional_text(raw, "number", "voucher.number"),
        date=_date(raw.get("date"), "voucher.date"),
        narration=_optional_text(raw, "narration", "voucher.narration", limit=2000),
        entries=tuple(_entry(e) for e in entries_raw),
    )
    debit, credit = voucher.totals()
    if debit != credit:
        raise JobFormatError(f"voucher debits {debit} and credits {credit} don't match")
    return voucher


def _entry(data: object) -> LedgerEntry:
    raw = _object(data, "entry")
    side = _enum(Side, raw.get("side"), "entry.side must be debit or credit")
    is_party = raw.get("is_party", False)
    if not isinstance(is_party, bool):
        raise JobFormatError("entry.is_party must be true or false")
    bills_raw = raw.get("bills") or []
    if not isinstance(bills_raw, list) or len(bills_raw) > MAX_ENTRIES:
        raise JobFormatError("entry.bills must be a list")
    entry = LedgerEntry(
        ledger=_required_text(raw, "ledger", "entry.ledger"),
        side=side,
        amount=_amount(raw.get("amount"), "entry.amount"),
        is_party=is_party,
        bills=tuple(_bill(b) for b in bills_raw),
    )
    if entry.bills and sum((b.amount for b in entry.bills), Decimal(0)) != entry.amount:
        raise JobFormatError(f"the bills of {entry.ledger} don't add up to its amount")
    return entry


def _bill(data: object) -> BillAllocation:
    raw = _object(data, "bill")
    kind = _enum(BillType, raw.get("type"), "bill.type must be New Ref or Agst Ref")
    return BillAllocation(
        name=_required_text(raw, "name", "bill.name"),
        type=kind,
        amount=_amount(raw.get("amount"), "bill.amount"),
    )


def _cancel(obj: Mapping[str, Any]) -> CancelVoucher:
    raw = _object(obj.get("cancel"), "cancel")
    return CancelVoucher(
        type=_required_text(raw, "type", "cancel.type"),
        number=_required_text(raw, "number", "cancel.number"),
        date=_date(raw.get("date"), "cancel.date"),
        narration=_optional_text(raw, "narration", "cancel.narration", limit=2000),
    )


def _export(obj: Mapping[str, Any]) -> MastersExport:
    raw = _object(obj.get("export"), "export")
    kinds_raw = raw.get("kinds")
    if not isinstance(kinds_raw, list) or not kinds_raw:
        raise JobFormatError("export.kinds must list what to export")
    kinds: list[MasterKind] = []
    for value in kinds_raw:
        kind = _enum(MasterKind, value, f"export.kinds: {str(value)[:40]} is not known")
        if kind not in kinds:
            kinds.append(kind)
    return MastersExport(kinds=tuple(kinds))


_BODY_PARSERS: dict[Op, Callable[[Mapping[str, Any]], ItemBody]] = {
    Op.LEDGER_UPSERT: _ledger,
    Op.VOUCHER_CREATE: _voucher,
    Op.VOUCHER_CANCEL: _cancel,
    Op.MASTERS_EXPORT: _export,
}


# ---------------------------------------------------------------- field readers


def _object(value: object, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise JobFormatError(f"{where} must be an object")
    return value


def _enum[E: StrEnum](cls: type[E], value: object, message: str) -> E:
    if not isinstance(value, str):
        raise JobFormatError(message)
    try:
        return cls(value)
    except ValueError:
        raise JobFormatError(message) from None


def _id(value: object, where: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", value):
        raise JobFormatError(f"{where} must be an id")
    return value


def _text(value: object, where: str, *, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str):
        raise JobFormatError(f"{where} must be text")
    if CONTROL.search(value):
        raise JobFormatError(f"{where} contains control characters")
    if len(value) > limit:
        raise JobFormatError(f"{where} is longer than {limit} characters")
    return value


def _required_text(obj: Mapping[str, Any], key: str, where: str) -> str:
    value = _text(obj.get(key), where)
    if not value.strip():
        raise JobFormatError(f"{where} is empty")
    return value


def _optional_text(
    obj: Mapping[str, Any], key: str, where: str, *, limit: int = MAX_TEXT
) -> str | None:
    value = obj.get(key)
    if value is None:
        return None
    text = _text(value, where, limit=limit)
    return text if text.strip() else None


def _amount(value: object, where: str) -> Decimal:
    if not isinstance(value, str):
        raise JobFormatError(f"{where} must be a decimal string, not a number")
    if not AMOUNT.fullmatch(value):
        raise JobFormatError(f"{where} must be a positive decimal like 1250.00")
    try:
        amount = Decimal(value)
    except InvalidOperation:  # pragma: no cover - the pattern already guarantees a number
        raise JobFormatError(f"{where} is not a number") from None
    if amount <= 0:
        raise JobFormatError(f"{where} must be more than zero")
    return amount


def _date(value: object, where: str) -> date:
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise JobFormatError(f"{where} must be a date like 2026-11-20")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise JobFormatError(f"{where} is not a real date") from None
