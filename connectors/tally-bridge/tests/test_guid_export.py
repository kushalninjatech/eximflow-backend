"""#676: the bridge asks Tally for ledger and stock item GUIDs and reports them when present."""

from __future__ import annotations

import pytest

from bridge_support import COMPANY, FIXTURES, FakeApi, contract, fixture_text
from eximflow_tally_bridge import __version__
from eximflow_tally_bridge.__main__ import main
from eximflow_tally_bridge.config import BridgeConfig
from eximflow_tally_bridge.joblog import JobLog
from eximflow_tally_bridge.jobs import MasterKind
from eximflow_tally_bridge.testing import FakeTallyServer, collection_response, import_response
from eximflow_tally_bridge.xml_build import export_request
from eximflow_tally_bridge.xml_parse import parse_collection
from test_runner import make_bridge

GUID = "0b6c1f7e-7d2a-4c55-9a8e-3f1c2b9d0e11-00000a41"


def test_ledger_and_stock_item_requests_ask_for_guid() -> None:
    assert export_request(MasterKind.LEDGER, COMPANY) == fixture_text("expected/export_ledgers.xml")
    assert export_request(MasterKind.STOCK_ITEM, COMPANY) == fixture_text(
        "expected/export_stock_items_guid.xml"
    )


@pytest.mark.parametrize("kind", [MasterKind.GROUP, MasterKind.VOUCHER_TYPE])
def test_group_request_unchanged(kind: MasterKind) -> None:
    xml = export_request(kind, COMPANY)
    assert "<NATIVEMETHOD>GUID</NATIVEMETHOD>" not in xml
    assert xml.count("<NATIVEMETHOD>") == 2


def test_parse_guid_present_missing_and_too_long() -> None:
    names = parse_collection((FIXTURES / "collection_ledgers_guid.xml").read_bytes())
    by_name = {n.name: n.guid for n in names}
    assert by_name == {
        "Acme Trading LLC": GUID,
        "Export Sales": None,
        "Empty Guid Ltd": None,
        "Long Guid Ltd": None,
        "Lower Tag Ltd": "abc-123",
    }
    assert names[0].parent == "Sundry Debtors"


async def test_result_carries_guid_only_when_present(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi(contract("lease_mixed.json"))
    fake_tally.enqueue(
        import_response(created=0, altered=1),
        import_response(last_vch_id=1002),
        import_response(created=0, cancelled=1, last_vch_id=990),
        fixture_text("collection_ledgers_guid.xml"),
        collection_response("GROUP", [("Sundry Debtors", "Current Assets")]),
        collection_response("VOUCHERTYPE", [("Sales", "Sales")]),
        fixture_text("collection_stock_items_guid.xml"),
    )
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    masters = _masters(api)
    ledgers = {m["name"]: m for m in masters["ledger"]}
    assert ledgers["Acme Trading LLC"] == {
        "name": "Acme Trading LLC",
        "parent": "Sundry Debtors",
        "guid": GUID,
    }
    assert "guid" not in ledgers["Export Sales"]
    assert "guid" not in ledgers["Long Guid Ltd"]
    for kind in ("group", "voucher_type"):
        assert masters[kind]
        assert all("guid" not in m for m in masters[kind])
    assert masters["stock_item"] == [{"name": "Steel Pipe 40mm", "parent": "Pipes", "guid": GUID}]
    await bridge.aclose()


def _masters(api: FakeApi) -> dict[str, list[dict[str, str | None]]]:
    for _job, body in api.reports:
        for item in body["items"]:
            if "masters" in item:
                masters: dict[str, list[dict[str, str | None]]] = item["masters"]
                return masters
    raise AssertionError("no masters in the report")


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert __version__ == "0.2.0"
    with pytest.raises(SystemExit):
        main(["--version"])
    assert "0.2.0" in capsys.readouterr().out
