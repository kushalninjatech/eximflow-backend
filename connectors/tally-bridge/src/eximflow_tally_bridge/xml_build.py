"""Tally XML requests, built from parsed job items (pure, deterministic).

Request shapes follow TallyPrime's developer documentation (help.tallysolutions.com: "Sample XML",
"Understanding Tally XML Tags", "Integration using XML"; pages updated August 2025):

- imports use the `Import Data` envelope (`IMPORTDATA` → `REQUESTDESC` with `REPORTNAME`
  "All Masters" or "Vouchers" and `STATICVARIABLES/SVCURRENTCOMPANY`, then `REQUESTDATA` →
  `TALLYMESSAGE`);
- a voucher is `<VOUCHER VCHTYPE=… ACTION="Create" OBJVIEW="Accounting Voucher View">` with `DATE`
  as YYYYMMDD and one `ALLLEDGERENTRIES.LIST` per ledger; a debit has `ISDEEMEDPOSITIVE` Yes and a
  negative `AMOUNT`, a credit `ISDEEMEDPOSITIVE` No and a positive `AMOUNT`; a party entry carries
  `BILLALLOCATIONS.LIST` (`NAME`, `BILLTYPE` "New Ref"/"Agst Ref", `AMOUNT` with the entry's sign);
- a cancellation identifies the voucher by date, number and type (`ACTION="Cancel"`);
- master lists are exported as a collection defined inline in TDL (`TYPE` Collection, `NATIVEMETHOD`
  Name and Parent), with `SVEXPORTFORMAT` `$$SysName:XML`.

Elements are built with ElementTree, so names with `&`, `<`, `>` or quotes are escaped correctly.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from typing import Final

from eximflow_tally_bridge.jobs import (
    CancelVoucher,
    Ledger,
    LedgerAction,
    LedgerEntry,
    MasterKind,
    Side,
    Voucher,
)

ALL_MASTERS: Final = "All Masters"
VOUCHERS: Final = "Vouchers"
ACCOUNTING_VIEW: Final = "Accounting Voucher View"
_MONTHS: Final = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
TWO_PLACES: Final = Decimal("0.01")

# What each master kind is called in a TDL collection, and the collection id we export it under.
# The TDL object types are the ones a working MIT-licensed integration queries
# (dhananjay1405/tally-mcp-server: Ledger, Group, VoucherType, StockItem, Company).
EXPORT_COLLECTIONS: Final[dict[MasterKind, tuple[str, str]]] = {
    MasterKind.LEDGER: ("EximFlow Ledgers", "Ledger"),
    MasterKind.GROUP: ("EximFlow Groups", "Group"),
    MasterKind.VOUCHER_TYPE: ("EximFlow Voucher Types", "VoucherType"),
    MasterKind.STOCK_ITEM: ("EximFlow Stock Items", "StockItem"),
}
COMPANIES_COLLECTION: Final = ("EximFlow Companies", "Company")


class UnbalancedVoucherError(ValueError):
    """Debits and credits differ: never sent to Tally."""


def format_amount(amount: Decimal, side: Side) -> str:
    """Tally's sign convention: debit negative, credit positive. At least two decimals, never
    rounded (a value with more places keeps them)."""
    exponent = amount.as_tuple().exponent
    if isinstance(exponent, int) and exponent > -2:
        amount = amount.quantize(TWO_PLACES)
    text = format(amount, "f")
    return f"-{text}" if side is Side.DEBIT else text


def tally_date(value: date) -> str:
    """`DATE` element format: YYYYMMDD."""
    return value.strftime("%Y%m%d")


def tally_attribute_date(value: date) -> str:
    """The attribute form the cancellation sample uses: `01-Apr-2016`."""
    return f"{value.day:02d}-{_MONTHS[value.month - 1]}-{value.year}"


def _yes_no(flag: bool) -> str:
    return "Yes" if flag else "No"


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
    element = ET.SubElement(parent, tag, attrs)
    if text is not None:
        element.text = text
    return element


def _serialise(root: ET.Element) -> str:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode") + "\n"


def _import_envelope(report: str, company: str | None) -> tuple[ET.Element, ET.Element]:
    """The `Import Data` envelope; returns (root, TALLYMESSAGE)."""
    root = ET.Element("ENVELOPE")
    header = _sub(root, "HEADER")
    _sub(header, "TALLYREQUEST", "Import Data")
    body = _sub(root, "BODY")
    import_data = _sub(body, "IMPORTDATA")
    desc = _sub(import_data, "REQUESTDESC")
    _sub(desc, "REPORTNAME", report)
    if company:
        variables = _sub(desc, "STATICVARIABLES")
        _sub(variables, "SVCURRENTCOMPANY", company)
    data = _sub(import_data, "REQUESTDATA")
    message = _sub(data, "TALLYMESSAGE", **{"xmlns:UDF": "TallyUDF"})
    return root, message


def ledger_request(ledger: Ledger, company: str | None) -> str:
    """Create a party ledger, or alter the one with this name. On alter the name list is left
    alone (sending it could drop aliases a person added in Tally)."""
    root, message = _import_envelope(ALL_MASTERS, company)
    action = "Create" if ledger.action is LedgerAction.CREATE else "Alter"
    element = _sub(message, "LEDGER", NAME=ledger.name, ACTION=action)
    if ledger.action is LedgerAction.CREATE:
        names = _sub(element, "NAME.LIST", TYPE="String")
        _sub(names, "NAME", ledger.name)
    _sub(element, "PARENT", ledger.parent)
    if ledger.mailing_name:
        mailing = _sub(element, "MAILINGNAME.LIST", TYPE="String")
        _sub(mailing, "MAILINGNAME", ledger.mailing_name)
    if ledger.address:
        address = _sub(element, "ADDRESS.LIST", TYPE="String")
        for line in ledger.address:
            _sub(address, "ADDRESS", line)
    if ledger.country:
        _sub(element, "COUNTRYNAME", ledger.country)
    if ledger.state:
        _sub(element, "LEDSTATENAME", ledger.state)
    if ledger.pincode:
        _sub(element, "PINCODE", ledger.pincode)
    if ledger.email:
        _sub(element, "EMAIL", ledger.email)
    # TODO(verify): ISBILLWISEON ("maintain balances bill-by-bill") is not in the official ledger
    # sample; it comes from a working MIT-licensed integration and Tally's own XML exports.
    _sub(element, "ISBILLWISEON", _yes_no(ledger.bill_wise))
    return _serialise(root)


def check_balanced(voucher: Voucher) -> None:
    debit, credit = voucher.totals()
    if debit != credit:
        raise UnbalancedVoucherError(f"debits {debit} and credits {credit} don't match")


def voucher_request(voucher: Voucher, company: str | None) -> str:
    check_balanced(voucher)
    root, message = _import_envelope(VOUCHERS, company)
    element = _sub(
        message, "VOUCHER", VCHTYPE=voucher.type, ACTION="Create", OBJVIEW=ACCOUNTING_VIEW
    )
    _sub(element, "DATE", tally_date(voucher.date))
    _sub(element, "VOUCHERTYPENAME", voucher.type)
    if voucher.number:
        _sub(element, "VOUCHERNUMBER", voucher.number)
    if voucher.narration:
        _sub(element, "NARRATION", voucher.narration)
    _sub(element, "PERSISTEDVIEW", ACCOUNTING_VIEW)
    _sub(element, "ISINVOICE", "No")
    for entry in voucher.entries:
        _entry(element, entry)
    return _serialise(root)


def _entry(voucher: ET.Element, entry: LedgerEntry) -> None:
    element = _sub(voucher, "ALLLEDGERENTRIES.LIST")
    _sub(element, "LEDGERNAME", entry.ledger)
    _sub(element, "ISDEEMEDPOSITIVE", _yes_no(entry.side is Side.DEBIT))
    _sub(element, "ISPARTYLEDGER", _yes_no(entry.is_party))
    _sub(element, "AMOUNT", format_amount(entry.amount, entry.side))
    for bill in entry.bills:
        allocation = _sub(element, "BILLALLOCATIONS.LIST")
        _sub(allocation, "NAME", bill.name)
        _sub(allocation, "BILLTYPE", bill.type.value)
        _sub(allocation, "AMOUNT", format_amount(bill.amount, entry.side))


def cancel_request(cancel: CancelVoucher, company: str | None) -> str:
    """The documented cancellation form.

    TODO(verify): the documentation spells the tag name both "Voucher Number" (alteration sample)
    and "VoucherNumber" (cancellation sample); "Voucher Number" is used here.
    """
    root, message = _import_envelope(VOUCHERS, company)
    element = _sub(
        message,
        "VOUCHER",
        DATE=tally_attribute_date(cancel.date),
        TAGNAME="Voucher Number",
        TAGVALUE=cancel.number,
        ACTION="Cancel",
        VCHTYPE=cancel.type,
    )
    if cancel.narration:
        _sub(element, "NARRATION", cancel.narration)
    return _serialise(root)


def _collection_request(
    collection_id: str, tdl_type: str, company: str | None, *, parent: bool, guid: bool = False
) -> str:
    root = ET.Element("ENVELOPE")
    header = _sub(root, "HEADER")
    _sub(header, "VERSION", "1")
    _sub(header, "TALLYREQUEST", "Export")
    _sub(header, "TYPE", "Collection")
    _sub(header, "ID", collection_id)
    body = _sub(root, "BODY")
    desc = _sub(body, "DESC")
    variables = _sub(desc, "STATICVARIABLES")
    _sub(variables, "SVEXPORTFORMAT", "$$SysName:XML")
    if company:
        _sub(variables, "SVCURRENTCOMPANY", company)
    tdl = _sub(desc, "TDL")
    message = _sub(tdl, "TDLMESSAGE")
    collection = _sub(message, "COLLECTION", NAME=collection_id, ISMODIFY="No")
    _sub(collection, "TYPE", tdl_type)
    _sub(collection, "NATIVEMETHOD", "Name")
    if parent:
        _sub(collection, "NATIVEMETHOD", "Parent")
    if guid:
        # TODO(verify): TallyPrime returns GUID for Ledger and StockItem collections via
        # NATIVEMETHOD GUID (help.tallysolutions.com TDL reference, read during this ticket).
        # Register: IN-TALLY-BRIDGE-GUID.
        _sub(collection, "NATIVEMETHOD", "GUID")
    return _serialise(root)


def export_request(kind: MasterKind, company: str | None) -> str:
    """Names (and parents) of one kind of master in the company."""
    collection_id, tdl_type = EXPORT_COLLECTIONS[kind]
    guid = kind in (MasterKind.LEDGER, MasterKind.STOCK_ITEM)
    return _collection_request(collection_id, tdl_type, company, parent=True, guid=guid)


def companies_request() -> str:
    """The companies open in Tally. TODO(verify): the response shape of a Company collection."""
    collection_id, tdl_type = COMPANIES_COLLECTION
    return _collection_request(collection_id, tdl_type, None, parent=False)
