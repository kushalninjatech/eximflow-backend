"""The fake Tally server other test suites reuse."""

from __future__ import annotations

import httpx
import pytest

from eximflow_tally_bridge.jobs import Op
from eximflow_tally_bridge.testing import (
    FakeTallyServer,
    collection_response,
    default_responder,
    import_response,
    line_error_response,
)
from eximflow_tally_bridge.xml_parse import classify, parse_collection, parse_import_response


def post(url: str, body: str, encoding: str = "utf-16-le") -> httpx.Response:
    return httpx.post(url, content=body.encode(encoding), timeout=5, trust_env=False)


def test_script_then_responder_then_status_codes() -> None:
    with FakeTallyServer(encoding="utf-8") as tally:
        tally.enqueue(line_error_response("Ledger 'X' does not exist!"), 503)
        first = post(tally.url, "<ENVELOPE>one</ENVELOPE>")
        assert parse_import_response(first.content).line_errors == ("Ledger 'X' does not exist!",)
        assert post(tally.url, "<ENVELOPE>two</ENVELOPE>").status_code == 503
        tally.set_responder(lambda request: import_response(created=0, altered=1))
        third = parse_import_response(post(tally.url, "<ENVELOPE>3</ENVELOPE>").content)
        assert classify(third, Op.LEDGER_UPSERT).outcome == "altered"
        assert tally.requests == [
            "<ENVELOPE>one</ENVELOPE>",
            "<ENVELOPE>two</ENVELOPE>",
            "<ENVELOPE>3</ENVELOPE>",
        ]
        tally.clear()
        assert tally.requests == []


def test_default_responder_by_request_kind() -> None:
    export = default_responder("<TALLYREQUEST>Export</TALLYREQUEST>")
    assert isinstance(export, str)
    assert parse_collection(export.encode()) == []
    cancelled = default_responder('<VOUCHER ACTION="Cancel">')
    assert isinstance(cancelled, str)
    assert classify(parse_import_response(cancelled.encode()), Op.VOUCHER_CANCEL).outcome == (
        "cancelled"
    )
    altered = default_responder('<LEDGER NAME="A" ACTION="Alter">')
    assert isinstance(altered, str)
    assert parse_import_response(altered.encode()).altered == 1
    one, two = default_responder("<VOUCHER/>"), default_responder("<VOUCHER/>")
    assert isinstance(one, str)
    assert isinstance(two, str)
    assert parse_import_response(one.encode()).last_vch_id != (
        parse_import_response(two.encode()).last_vch_id
    )


def test_collection_response_escapes_names() -> None:
    xml = collection_response("LEDGER", [('A & "B" <C>', "Sundry Debtors")])
    (name,) = parse_collection(xml.encode())
    assert (name.name, name.parent) == ('A & "B" <C>', "Sundry Debtors")


def test_url_needs_a_running_server() -> None:
    tally = FakeTallyServer()
    with pytest.raises(RuntimeError, match="not running"):
        _ = tally.url
    tally.stop()  # stopping a server that never started is harmless
