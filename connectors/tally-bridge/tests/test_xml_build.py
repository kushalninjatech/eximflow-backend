"""Builders against the expected request fixtures, byte for byte (tests/fixtures/expected/)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal

import pytest

from bridge_support import COMPANY, contract, fixture_text
from eximflow_tally_bridge.jobs import (
    BillAllocation,
    BillType,
    CancelVoucher,
    Ledger,
    LedgerAction,
    LedgerEntry,
    MasterKind,
    Side,
    Voucher,
    parse_lease,
)
from eximflow_tally_bridge.xml_build import (
    UnbalancedVoucherError,
    cancel_request,
    companies_request,
    export_request,
    format_amount,
    ledger_request,
    tally_attribute_date,
    tally_date,
    voucher_request,
)


def bodies(name: str) -> list[object]:
    (job,) = parse_lease(contract(name)).jobs
    return [item.body for item in job.items]


def test_ledger_create_matches_the_fixture() -> None:
    ledger = bodies("lease_sales.json")[0]
    assert isinstance(ledger, Ledger)
    assert ledger_request(ledger, COMPANY) == fixture_text("expected/ledger_create.xml")


def test_ledger_alter_matches_the_fixture_and_leaves_names_alone() -> None:
    ledger = bodies("lease_mixed.json")[0]
    assert isinstance(ledger, Ledger)
    xml = ledger_request(ledger, COMPANY)
    assert xml == fixture_text("expected/ledger_alter.xml")
    assert "<NAME.LIST" not in xml
    assert 'ACTION="Alter"' in xml


def test_sales_voucher_matches_the_fixture() -> None:
    voucher = bodies("lease_sales.json")[1]
    assert isinstance(voucher, Voucher)
    assert voucher_request(voucher, COMPANY) == fixture_text("expected/voucher_sales.xml")


def test_receipt_with_bank_charges_and_forex_matches_the_fixture() -> None:
    voucher = bodies("lease_receipt.json")[0]
    assert isinstance(voucher, Voucher)
    assert voucher_request(voucher, COMPANY) == fixture_text("expected/voucher_receipt.xml")


def test_credit_note_matches_the_fixture() -> None:
    voucher = bodies("lease_mixed.json")[1]
    assert isinstance(voucher, Voucher)
    assert voucher_request(voucher, COMPANY) == fixture_text("expected/voucher_credit_note.xml")


def test_cancel_matches_the_fixture() -> None:
    cancel = bodies("lease_mixed.json")[2]
    assert isinstance(cancel, CancelVoucher)
    assert cancel_request(cancel, COMPANY) == fixture_text("expected/voucher_cancel.xml")


def test_ledger_export_matches_the_fixture() -> None:
    assert export_request(MasterKind.LEDGER, COMPANY) == fixture_text("expected/export_ledgers.xml")


@pytest.mark.parametrize(
    ("kind", "tdl_type"),
    [
        (MasterKind.GROUP, "Group"),
        (MasterKind.VOUCHER_TYPE, "VoucherType"),
        (MasterKind.STOCK_ITEM, "StockItem"),
    ],
)
def test_every_master_kind_has_a_collection(kind: MasterKind, tdl_type: str) -> None:
    root = ET.fromstring(export_request(kind, None))
    assert root.findtext("HEADER/TYPE") == "Collection"
    collection = root.find("BODY/DESC/TDL/TDLMESSAGE/COLLECTION")
    assert collection is not None
    assert collection.findtext("TYPE") == tdl_type
    assert root.findtext("HEADER/ID") == collection.get("NAME")
    # Without a company, Tally's current company answers.
    assert root.find("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY") is None


def test_companies_request_asks_for_names_only() -> None:
    root = ET.fromstring(companies_request())
    collection = root.find("BODY/DESC/TDL/TDLMESSAGE/COLLECTION")
    assert collection is not None
    assert collection.findtext("TYPE") == "Company"
    assert [e.text for e in collection.findall("NATIVEMETHOD")] == ["Name"]


def test_names_are_escaped_and_round_trip() -> None:
    nasty = "A & B <Synthetic> \"Quoted\" 'Single' Ltd"
    entries = (
        LedgerEntry(
            nasty,
            Side.DEBIT,
            Decimal("10.00"),
            True,
            (BillAllocation("INV<1>&2", BillType.NEW_REF, Decimal("10.00")),),
        ),
        LedgerEntry("Sales & Services", Side.CREDIT, Decimal("10.00")),
    )
    voucher = Voucher("Sales", "INV<1>&2", date(2026, 11, 20), "Narration & <notes>", entries)
    xml = voucher_request(voucher, 'Co "&" Ltd')
    root = ET.fromstring(xml)
    assert (
        root.findtext("BODY/IMPORTDATA/REQUESTDESC/STATICVARIABLES/SVCURRENTCOMPANY")
        == 'Co "&" Ltd'
    )
    element = root.find("BODY/IMPORTDATA/REQUESTDATA/TALLYMESSAGE/VOUCHER")
    assert element is not None
    assert element.findtext("ALLLEDGERENTRIES.LIST/LEDGERNAME") == nasty
    assert element.findtext("ALLLEDGERENTRIES.LIST/BILLALLOCATIONS.LIST/NAME") == "INV<1>&2"
    assert element.findtext("NARRATION") == "Narration & <notes>"
    ledger = Ledger(nasty, LedgerAction.ALTER, "Sundry Debtors")
    found = ET.fromstring(ledger_request(ledger, None)).find(".//LEDGER")
    assert found is not None
    assert found.get("NAME") == nasty


def test_an_unbalanced_voucher_is_never_built() -> None:
    entries = (
        LedgerEntry("Party", Side.DEBIT, Decimal("100.00"), True),
        LedgerEntry("Sales", Side.CREDIT, Decimal("99.99")),
    )
    with pytest.raises(UnbalancedVoucherError, match="don't match"):
        voucher_request(Voucher("Sales", "1", date(2026, 11, 20), None, entries), None)


@pytest.mark.parametrize(
    ("amount", "side", "text"),
    [
        (Decimal("1036462.5"), Side.DEBIT, "-1036462.50"),
        (Decimal("1036462.50"), Side.CREDIT, "1036462.50"),
        (Decimal("100"), Side.CREDIT, "100.00"),
        (Decimal("1E+2"), Side.DEBIT, "-100.00"),
        (Decimal("0.125"), Side.CREDIT, "0.125"),
        (Decimal("12.3456"), Side.DEBIT, "-12.3456"),
    ],
)
def test_amount_format(amount: Decimal, side: Side, text: str) -> None:
    assert format_amount(amount, side) == text


def test_dates() -> None:
    assert tally_date(date(2026, 4, 1)) == "20260401"
    assert tally_attribute_date(date(2016, 4, 1)) == "01-Apr-2016"
    assert tally_attribute_date(date(2026, 12, 31)) == "31-Dec-2026"


def test_optional_parts_are_left_out() -> None:
    entries = (
        LedgerEntry("Party", Side.DEBIT, Decimal("5.00"), True),
        LedgerEntry("Sales", Side.CREDIT, Decimal("5.00")),
    )
    root = ET.fromstring(
        voucher_request(Voucher("Sales", None, date(2026, 1, 2), None, entries), None)
    )
    voucher = root.find(".//VOUCHER")
    assert voucher is not None
    assert voucher.find("VOUCHERNUMBER") is None
    assert voucher.find("NARRATION") is None
    assert root.find(".//STATICVARIABLES") is None
    cancel = ET.fromstring(
        cancel_request(CancelVoucher("Sales", "9", date(2026, 1, 2), None), None)
    )
    assert cancel.find(".//NARRATION") is None
    ledger = ET.fromstring(
        ledger_request(Ledger("P", LedgerAction.CREATE, "G", bill_wise=False), None)
    )
    assert ledger.findtext(".//ISBILLWISEON") == "No"
    assert ledger.find(".//ADDRESS.LIST") is None
