from __future__ import annotations

import pytest

from bridge_support import fixture_bytes, fixture_text
from eximflow_tally_bridge.jobs import Op
from eximflow_tally_bridge.testing import collection_response, import_response, line_error_response
from eximflow_tally_bridge.xml_parse import (
    MasterName,
    TallyResponseError,
    classify,
    decode,
    parse_collection,
    parse_import_response,
)


def test_created_response() -> None:
    result = parse_import_response(fixture_bytes("import_created.xml"))
    assert result.created == 1
    assert result.errors == 0
    assert result.last_vch_id == "1001"
    assert result.last_mid is None  # "always returns 0"
    assert result.counters()["created"] == 1
    verdict = classify(result, Op.VOUCHER_CREATE)
    assert (verdict.outcome, verdict.tally_id, verdict.message) == ("created", "1001", None)


def test_altered_response_for_a_ledger() -> None:
    result = parse_import_response(fixture_bytes("import_altered.xml"))
    assert classify(result, Op.LEDGER_UPSERT).outcome == "altered"


def test_cancelled_response() -> None:
    result = parse_import_response(fixture_bytes("import_cancelled.xml"))
    assert classify(result, Op.VOUCHER_CANCEL).outcome == "cancelled"
    # A cancel that changed nothing is not a success.
    created = parse_import_response(fixture_bytes("import_created.xml"))
    assert classify(created, Op.VOUCHER_CANCEL).outcome == "rejected"


def test_documented_line_error_response() -> None:
    result = parse_import_response(fixture_bytes("import_lineerror_totals.xml"))
    assert result.status == 0
    assert result.errors == 1
    assert result.line_errors == (
        "Voucher totals do not match! Dr: 20,394.00 Dr Cr: 20,395.00 Cr Diff: 1.00 Cr",
    )
    verdict = classify(result, Op.VOUCHER_CREATE)
    assert verdict.outcome == "rejected"
    assert verdict.message == result.line_errors[0]
    assert verdict.line_errors == result.line_errors


def test_missing_ledger_line_error() -> None:
    result = parse_import_response(fixture_bytes("import_lineerror_ledger_missing.xml"))
    verdict = classify(result, Op.VOUCHER_CREATE)
    assert verdict.outcome == "rejected"
    assert verdict.message == "Ledger 'Export Sales' does not exist!"


def test_exception_response() -> None:
    result = parse_import_response(fixture_bytes("exception.xml"))
    assert result.exceptions == 1
    assert result.exception == "Could not set 'SVCurrentCompany' to 'Unknown Synthetic Co'"
    verdict = classify(result, Op.LEDGER_UPSERT)
    assert verdict.outcome == "rejected"
    assert verdict.message == result.exception


def test_failure_status_without_detail() -> None:
    result = parse_import_response(fixture_bytes("status_failure.xml"))
    assert result.status == 0
    assert classify(result, Op.VOUCHER_CREATE).message == "Tally refused the request."


def test_errors_without_line_errors() -> None:
    result = parse_import_response(import_response(created=0, errors=2).encode())
    assert classify(result, Op.VOUCHER_CREATE).message == (
        "Tally reported 2 error(s) and gave no detail."
    )


def test_nothing_recorded_is_rejected() -> None:
    xml = "<RESPONSE><CREATED>0</CREATED><IGNORED>1</IGNORED><ERRORS>0</ERRORS></RESPONSE>"
    verdict = classify(parse_import_response(xml.encode()), Op.VOUCHER_CREATE)
    assert verdict.outcome == "rejected"
    assert verdict.message == "Tally did not record it (ignored: 1)."


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be", "utf-16", "utf-8-sig", "utf-8"])
def test_every_encoding_tally_may_answer_in(encoding: str) -> None:
    raw = fixture_text("import_lineerror_ledger_missing.xml").encode(encoding)
    result = parse_import_response(raw)
    assert result.line_errors == ("Ledger 'Export Sales' does not exist!",)


def test_declaration_with_utf16_encoding_is_accepted() -> None:
    xml = '<?xml version="1.0" encoding="UTF-16"?>\n' + import_response(last_vch_id=7)
    assert parse_import_response(xml.encode("utf-16")).last_vch_id == "7"


def test_non_ascii_survives_decoding() -> None:
    raw = line_error_response("Ledger 'Rhein Chemie Köln' does not exist!").encode("utf-16-le")
    assert parse_import_response(raw).line_errors == ("Ledger 'Rhein Chemie Köln' does not exist!",)


@pytest.mark.parametrize(
    "xml",
    [
        '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "boom">]><RESPONSE><CREATED>&x;</CREATED></RESPONSE>',
        '<!DOCTYPE RESPONSE SYSTEM "file:///etc/passwd"><RESPONSE/>',
        '<RESPONSE><!ENTITY a "b"></RESPONSE>',
    ],
)
def test_dtds_and_entities_are_refused(xml: str) -> None:
    with pytest.raises(TallyResponseError, match="DTD"):
        parse_import_response(xml.encode())


@pytest.mark.parametrize("raw", [b"", b"   ", b"<HTML>Tally is busy</HTML>", b"\x00\x00"])
def test_garbage_is_not_an_import_result(raw: bytes) -> None:
    with pytest.raises(TallyResponseError):
        parse_import_response(raw)


def test_malformed_xml_falls_back_to_reading_the_tags() -> None:
    # An unescaped ampersand makes it invalid XML; the counters are still readable.
    raw = b"<RESPONSE><CREATED>1</CREATED><LASTVCHID>55</LASTVCHID><X>A & B</X></RESPONSE>"
    result = parse_import_response(raw)
    assert (result.created, result.last_vch_id) == (1, "55")
    raw = b"<ENVELOPE><LINEERROR>Bad & wrong</LINEERROR><ERRORS>1</ERRORS><STATUS>0</ENVELOPE>"
    result = parse_import_response(raw)
    assert result.line_errors == ("Bad & wrong",)
    assert result.errors == 1
    raw = b"<EXCEPTION>Busy & tired</EXCEPTION><broken"
    assert parse_import_response(raw).exception == "Busy & tired"


def test_line_errors_are_trimmed_and_capped() -> None:
    errors = [f"Error number {n}" for n in range(15)] + ["Error number 1", "x" * 400]
    result = parse_import_response(line_error_response(*errors).encode())
    assert len(result.line_errors) == 10
    long = parse_import_response(line_error_response("y" * 400).encode()).line_errors[0]
    assert len(long) == 300


def test_invalid_character_references_are_dropped() -> None:
    raw = b"<RESPONSE><LINEERROR>&#4;Ledger &#x1F;X&#65;</LINEERROR><ERRORS>1</ERRORS></RESPONSE>"
    assert parse_import_response(raw).line_errors == ("Ledger XA",)


def test_collection_export() -> None:
    names = parse_collection(fixture_bytes("collection_ledgers.xml"))
    assert names == [
        MasterName("Cash", "Cash-in-Hand"),
        MasterName("Profit & Loss A/c", "Primary"),
        MasterName("Export Sales", "Sales Accounts"),
        MasterName("Rhein Chemie Synthetic GmbH", "Sundry Debtors"),
    ]


def test_collection_with_name_children_and_name_lists() -> None:
    xml = (
        "<ENVELOPE><BODY><DATA><COLLECTION>"
        '<OBJECT><NAME TYPE="String">Sales</NAME></OBJECT>'
        "<GROUP><NAME.LIST><NAME>Sundry Debtors</NAME></NAME.LIST><PARENT/></GROUP>"
        "<GROUP><PARENT>No name</PARENT></GROUP>"
        "</COLLECTION></DATA></BODY></ENVELOPE>"
    )
    assert parse_collection(xml.encode("utf-16-le")) == [
        MasterName("Sales"),
        MasterName("Sundry Debtors"),
    ]


def test_collection_without_a_collection_element() -> None:
    xml = '<ENVELOPE><LEDGER NAME="Cash"><PARENT>Cash-in-Hand</PARENT></LEDGER></ENVELOPE>'
    assert parse_collection(xml.encode()) == [MasterName("Cash", "Cash-in-Hand")]


def test_collection_is_capped() -> None:
    xml = collection_response("LEDGER", ((f"Ledger {n}", None) for n in range(20_050)))
    assert len(parse_collection(xml.encode())) == 20_000


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"", "empty"),
        (b"<ENVELOPE><broken", "not readable"),
        (b"<EXCEPTION>No company open</EXCEPTION>", "No company open"),
        (b"<ENVELOPE><HEADER><STATUS>0</STATUS></HEADER></ENVELOPE>", "refused the export"),
    ],
)
def test_collection_failures(raw: bytes, message: str) -> None:
    with pytest.raises(TallyResponseError, match=message):
        parse_collection(raw)


def test_decode_strips_nul_padding() -> None:
    assert decode(b"<A/>\x00\x00") == "<A/>"
    assert decode("<A/>".encode("utf-16-le") + b"\x00\x00") == "<A/>"
