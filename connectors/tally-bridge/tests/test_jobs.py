from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from bridge_support import contract
from eximflow_tally_bridge.jobs import (
    BillType,
    CancelVoucher,
    JobFormatError,
    Ledger,
    LedgerAction,
    MasterKind,
    MastersExport,
    Side,
    Voucher,
    parse_item,
    parse_job,
    parse_lease,
)


def sales_item() -> dict[str, Any]:
    item: dict[str, Any] = contract("lease_sales.json")["jobs"][0]["items"][1]
    return copy.deepcopy(item)


def test_contract_leases_parse_into_typed_items() -> None:
    lease = parse_lease(contract("lease_mixed.json"))
    assert lease.poll_after_s == 30
    assert lease.skipped == 0
    (job,) = lease.jobs
    assert job.company == "Meridian Exports Synthetic Pvt Ltd"
    assert job.lease_expires_at is not None
    ledger, note, cancel, export = (i.body for i in job.items)
    assert isinstance(ledger, Ledger)
    assert ledger.action is LedgerAction.ALTER
    assert ledger.name == 'Sharma & Sons "Synthetic" Traders'
    assert isinstance(note, Voucher)
    assert note.totals() == (Decimal("11800.00"), Decimal("11800.00"))
    assert note.entries[2].bills[0].type is BillType.AGST_REF
    assert isinstance(cancel, CancelVoucher)
    assert cancel.date == date(2026, 11, 25)
    assert isinstance(export, MastersExport)
    assert export.kinds == tuple(MasterKind)
    assert all(i.problem is None for i in job.items)


def test_amounts_stay_exact_decimals() -> None:
    item = sales_item()
    item["voucher"]["entries"][0]["amount"] = "0.10"
    item["voucher"]["entries"][0]["bills"][0]["amount"] = "0.10"
    item["voucher"]["entries"][1]["amount"] = "0.1"
    body = parse_item(item).body
    assert isinstance(body, Voucher)
    assert body.entries[0].side is Side.DEBIT
    assert body.entries[0].amount == Decimal("0.10")
    assert body.totals() == (Decimal("0.10"), Decimal("0.1"))


def mutate(path: list[str | int], value: object) -> dict[str, Any]:
    item = sales_item()
    target: Any = item
    for key in path[:-1]:
        target = target[key]
    if value is DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return item


DELETE = object()


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (["voucher", "entries", 0, "amount"], 1036462.5, "decimal string, not a number"),
        (["voucher", "entries", 0, "amount"], "-5.00", "positive decimal"),
        (["voucher", "entries", 0, "amount"], "1e3", "positive decimal"),
        (["voucher", "entries", 0, "amount"], "0.00", "more than zero"),
        (["voucher", "entries", 0, "side"], "left", "debit or credit"),
        (["voucher", "entries", 0, "side"], None, "debit or credit"),
        (["voucher", "entries", 0, "bills", 0, "type"], "On Account", "New Ref or Agst Ref"),
        (["voucher", "entries", 0, "bills", 0, "amount"], "1.00", "don't add up"),
        (["voucher", "entries", 1, "amount"], "1.00", "don't match"),
        (["voucher", "entries", 0, "is_party"], "yes", "true or false"),
        (["voucher", "entries", 0, "ledger"], "  ", "is empty"),
        (["voucher", "entries", 0, "ledger"], "Bad\x01Name", "control characters"),
        (["voucher", "entries", 0, "ledger"], "x" * 501, "longer than"),
        (["voucher", "entries", 0, "bills"], "INV-1", "must be a list"),
        (["voucher", "entries"], [], "2 to"),
        (["voucher", "date"], "20/11/2026", "date like"),
        (["voucher", "date"], "2026-02-30", "not a real date"),
        (["voucher", "type"], 7, "must be text"),
        (["voucher"], DELETE, "voucher must be an object"),
    ],
)
def test_invalid_voucher_items_carry_a_problem(
    path: list[str | int], value: object, message: str
) -> None:
    item = parse_item(mutate(path, value))
    assert item.body is None
    assert item.problem is not None
    assert message in item.problem
    assert item.problem.startswith("The job item is not valid")


def test_unknown_operation_asks_for_an_update() -> None:
    item = parse_item({"id": "abc-1", "op": "voucher.delete"})
    assert item.problem == "This bridge version does not support voucher.delete; update the bridge."
    assert parse_item({"id": "abc-1"}).problem == "The job item has no operation."


@pytest.mark.parametrize(
    ("ledger", "message"),
    [
        ({"name": "A", "action": "rename", "parent": "Sundry Debtors"}, "create or alter"),
        ({"name": "A", "action": "create"}, "ledger.parent must be text"),
        ({"name": "A", "action": "create", "parent": "P", "address": "one line"}, "address"),
        ({"name": "A", "action": "create", "parent": "P", "bill_wise": "Yes"}, "true or false"),
    ],
)
def test_invalid_ledgers(ledger: dict[str, Any], message: str) -> None:
    item = parse_item({"id": "abc-1", "op": "ledger.upsert", "ledger": ledger})
    assert item.problem is not None
    assert message in item.problem


def test_ledger_defaults() -> None:
    body = parse_item(
        {
            "id": "abc-1",
            "op": "ledger.upsert",
            "ledger": {"name": "A", "action": "create", "parent": "P", "email": " "},
        }
    ).body
    assert body == Ledger(name="A", action=LedgerAction.CREATE, parent="P", bill_wise=True)


@pytest.mark.parametrize(
    ("export", "message"),
    [({"kinds": []}, "list what to export"), ({"kinds": ["ledger", "cost_centre"]}, "not known")],
)
def test_invalid_exports(export: dict[str, Any], message: str) -> None:
    item = parse_item({"id": "abc-1", "op": "masters.export", "export": export})
    assert item.problem is not None
    assert message in item.problem


def test_export_kinds_are_deduplicated() -> None:
    body = parse_item(
        {"id": "abc-1", "op": "masters.export", "export": {"kinds": ["group", "group", "ledger"]}}
    ).body
    assert body == MastersExport(kinds=(MasterKind.GROUP, MasterKind.LEDGER))


def test_cancel_needs_a_number() -> None:
    item = parse_item(
        {"id": "abc-1", "op": "voucher.cancel", "cancel": {"type": "Sales", "date": "2026-11-25"}}
    )
    assert item.problem is not None
    assert "cancel.number" in item.problem


@pytest.mark.parametrize("generation", [3, 0])
def test_generation_is_read(generation: int) -> None:
    item = sales_item()
    item["generation"] = generation
    assert parse_item(item).generation == generation


@pytest.mark.parametrize("generation", [-1, "2", True, 1.5])
def test_unreadable_generation_counts_as_zero(generation: object) -> None:
    item = sales_item()
    item["generation"] = generation
    assert parse_item(item).generation == 0


@pytest.mark.parametrize("bad_id", [None, "", "x" * 65, "has space", 12])
def test_an_item_without_a_usable_id_is_a_format_error(bad_id: object) -> None:
    with pytest.raises(JobFormatError):
        parse_item({"id": bad_id, "op": "voucher.create"})


def test_a_job_with_a_bad_item_id_is_skipped_but_others_stay() -> None:
    data = contract("lease_sales.json")
    broken = copy.deepcopy(data["jobs"][0])
    broken["id"] = "0193a9f0-1c00-7000-8000-00000000000f"
    broken["items"][0]["id"] = "not ok!"
    data["jobs"].append(broken)
    lease = parse_lease(data)
    assert len(lease.jobs) == 1
    assert lease.skipped == 1


def test_lease_shape_errors() -> None:
    with pytest.raises(JobFormatError):
        parse_lease([])
    with pytest.raises(JobFormatError):
        parse_lease({"jobs": {}})
    assert parse_lease({"jobs": [], "poll_after_s": True}).poll_after_s is None
    assert parse_lease({}).jobs == ()


def test_job_fields() -> None:
    job = parse_job({"id": "job-1", "lease_expires_at": "not a time", "items": []})
    assert job.company is None
    assert job.lease_expires_at is None
    with pytest.raises(JobFormatError):
        parse_job({"id": "job-1", "items": [{}] * 101})
