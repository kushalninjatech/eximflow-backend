"""The run loop end to end: a fake EximFlow API (httpx mock transport) and a fake Tally on a real
local HTTP port."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import socket
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from bridge_support import COMPANY, FIXTURES, FakeApi, contract
from eximflow_tally_bridge.api import ApiUnavailableError, EximFlowApi
from eximflow_tally_bridge.backoff import Backoff
from eximflow_tally_bridge.config import BridgeConfig
from eximflow_tally_bridge.joblog import JobLog
from eximflow_tally_bridge.jobs import Job, JobItem, LedgerEntry, Side, Voucher
from eximflow_tally_bridge.runner import Bridge, ItemOutcome
from eximflow_tally_bridge.tally import TallyClient
from eximflow_tally_bridge.testing import (
    FakeTallyServer,
    collection_response,
    import_response,
    line_error_response,
)

SALES_JOB = "0193a9f0-1c00-7000-8000-000000000001"
LEDGER_ITEM = "0193a9f0-1c00-7000-8000-0000000000a1"
VOUCHER_ITEM = "0193a9f0-1c00-7000-8000-0000000000a2"


async def no_sleep(_: float) -> None:
    return None


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def make_bridge(
    config: BridgeConfig,
    api: FakeApi,
    tally_url: str,
    job_log: JobLog,
    *,
    clock: Clock | None = None,
) -> Bridge:
    return Bridge(
        config,
        api=EximFlowApi(
            config.api_url, config.api_key, client=api.client(), sleep=no_sleep, max_attempts=2
        ),
        tally=TallyClient(tally_url, timeout_s=5),
        job_log=job_log,
        clock=clock or Clock(),
    )


def result_fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "contract" / name).read_text(encoding="utf-8"))
    return data


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


async def test_sales_invoice_reaches_tally_and_is_reported(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi(contract("lease_sales.json"))
    fake_tally.enqueue(import_response(last_vch_id=0), import_response(last_vch_id=1001))
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    report = await bridge.run_once()
    assert (report.jobs, report.items, report.reported) == (1, 2, 1)
    assert report.outcomes == {"created": 2}
    assert report.poll_after_s == 30
    assert api.registers == [
        {
            "machine_name": "SYNTHETIC-PC",
            "bridge_version": "0.1.0",
            "tally_version": "TallyPrime 7.2 (synthetic)",
            "companies": [COMPANY],
        }
    ]
    ledger_xml, voucher_xml = fake_tally.requests
    assert ledger_xml == (FIXTURES / "expected/ledger_create.xml").read_text(encoding="utf-8")
    assert voucher_xml == (FIXTURES / "expected/voucher_sales.xml").read_text(encoding="utf-8")
    assert api.reports == [(SALES_JOB, result_fixture("result_sales_created.json"))]
    entry = job_log.lookup(VOUCHER_ITEM)
    assert entry is not None
    assert (entry.state, entry.outcome, entry.tally_id) == ("done", "created", "1001")
    await bridge.aclose()


async def test_a_line_error_is_reported_rejected_with_the_text(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi(contract("lease_sales.json"))
    fake_tally.enqueue(
        import_response(last_vch_id=0), line_error_response("Ledger 'Export Sales' does not exist!")
    )
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    assert api.reports == [(SALES_JOB, result_fixture("result_sales_rejected.json"))]
    await bridge.aclose()


async def test_a_rejected_item_is_sent_again_when_leased_again(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    lease = contract("lease_sales.json")
    api = FakeApi(lease, copy.deepcopy(lease))
    fake_tally.enqueue(
        import_response(), line_error_response("Ledger 'Export Sales' does not exist!")
    )
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    # A person fixed the ledger mapping and pressed Retry: Tally recorded nothing, so it's sent.
    await bridge.run_once()
    assert len(fake_tally.requests) == 3  # the ledger was done; only the voucher goes again
    outcomes = [i["outcome"] for i in api.reported_items()]
    assert outcomes == ["created", "rejected", "created", "created"]
    await bridge.aclose()


async def test_a_finished_item_is_never_posted_twice(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    lease = contract("lease_sales.json")
    api = FakeApi(lease, copy.deepcopy(lease))
    api.report_status = 503  # the first report never arrives; the lease runs out
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    with pytest.raises(ApiUnavailableError, match="HTTP 503"):
        await bridge.run_once()
    assert len(fake_tally.requests) == 2
    api.report_status = 200
    await bridge.run_once()
    assert len(fake_tally.requests) == 2  # answered from the job log
    first, second = api.reports[0][1]["items"], api.reports[-1][1]["items"]
    assert [i["outcome"] for i in second] == ["created", "created"]
    assert second[1]["tally_id"] == first[1]["tally_id"]
    await bridge.aclose()


async def test_a_crash_after_sending_is_reported_in_doubt_and_not_resent(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    # The previous run wrote its write-ahead mark, sent the voucher and died.
    job_log.begin(VOUCHER_ITEM, SALES_JOB, "voucher.create")
    job_log.finish(LEDGER_ITEM, job_id=SALES_JOB, op="ledger.upsert", outcome="created")
    lease = contract("lease_sales.json")
    api = FakeApi(lease, copy.deepcopy(lease))
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    assert fake_tally.requests == []
    assert api.reports[0][1] == result_fixture("result_in_doubt.json")
    # Leased again without a person's Retry: still in doubt, still not sent.
    await bridge.run_once()
    assert fake_tally.requests == []
    assert [i["outcome"] for i in api.reports[1][1]["items"]] == ["created", "in_doubt"]
    await bridge.aclose()


async def test_a_retry_with_a_higher_generation_sends_an_in_doubt_item(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    job_log.finish(
        VOUCHER_ITEM, job_id=SALES_JOB, op="voucher.create", outcome="in_doubt", generation=0
    )
    lease = contract("lease_sales.json")
    lease["jobs"][0]["items"] = [lease["jobs"][0]["items"][1]]
    lease["jobs"][0]["items"][0]["generation"] = 1
    api = FakeApi(lease)
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    assert len(fake_tally.requests) == 1
    assert api.reported_items()[0]["outcome"] == "created"
    entry = job_log.lookup(VOUCHER_ITEM)
    assert entry is not None
    assert entry.generation == 1
    await bridge.aclose()


async def test_mixed_job_with_alter_credit_note_cancel_and_masters(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi(contract("lease_mixed.json"))
    fake_tally.enqueue(
        import_response(created=0, altered=1),
        import_response(last_vch_id=1002),
        import_response(created=0, cancelled=1, last_vch_id=990),
        (FIXTURES / "collection_ledgers.xml").read_text(encoding="utf-8"),
        collection_response(
            "GROUP", [("Sundry Debtors", "Current Assets"), ("Sales Accounts", None)]
        ),
        collection_response("VOUCHERTYPE", [("Sales", "Sales"), ("Credit Note", "Credit Note")]),
        collection_response("STOCKITEM", []),
    )
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    (job_id, body) = api.reports[0]
    assert job_id == "0193a9f0-1c00-7000-8000-000000000003"
    assert body == result_fixture("result_mixed.json")
    requests = fake_tally.requests
    assert requests[2] == (FIXTURES / "expected/voucher_cancel.xml").read_text(encoding="utf-8")
    assert requests[3] == (FIXTURES / "expected/export_ledgers.xml").read_text(encoding="utf-8")
    assert len(requests) == 7
    await bridge.aclose()


async def test_an_export_that_fails_is_unreachable(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    lease = contract("lease_mixed.json")
    lease["jobs"][0]["items"] = [lease["jobs"][0]["items"][3]]
    api = FakeApi(lease)
    fake_tally.enqueue("<EXCEPTION>No company is open</EXCEPTION>")
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    (item,) = api.reported_items()
    assert item["outcome"] == "unreachable"
    assert "No company is open" in item["message"]
    await bridge.aclose()


async def test_items_the_bridge_cannot_read_are_rejected_without_calling_tally(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    lease = contract("lease_sales.json")
    items = lease["jobs"][0]["items"]
    items[0]["op"] = "voucher.delete"
    items[1]["voucher"]["entries"][0]["amount"] = 1036462.5
    api = FakeApi(lease)
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    assert fake_tally.requests == []
    first, second = api.reported_items()
    assert first == {
        "id": LEDGER_ITEM,
        "outcome": "rejected",
        "message": "This bridge version does not support voucher.delete; update the bridge.",
    }
    assert second["outcome"] == "rejected"
    assert "decimal string" in second["message"]
    await bridge.aclose()


async def test_an_unbalanced_voucher_is_never_sent(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    voucher = Voucher(
        "Sales",
        "INV-X",
        date(2026, 11, 20),
        None,
        (
            LedgerEntry("Party", Side.DEBIT, Decimal("10.00"), True),
            LedgerEntry("Sales", Side.CREDIT, Decimal("9.00")),
        ),
    )
    job = Job("job-x", COMPANY, None, (JobItem("item-x", "voucher.create", voucher),))
    bridge = make_bridge(config, FakeApi(), fake_tally.url, job_log)
    (outcome,) = await bridge.process_job(job)
    assert outcome.outcome == "rejected"
    assert outcome.message == "Not sent: debits 10.00 and credits 9.00 don't match."
    assert fake_tally.requests == []
    await bridge.aclose()


async def test_tally_not_running_is_unreachable_then_retried(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    lease = contract("lease_sales.json")
    api = FakeApi(lease, copy.deepcopy(lease))
    down = make_bridge(config, api, f"http://127.0.0.1:{free_port()}", job_log)
    await down.run_once()
    assert [i["outcome"] for i in api.reported_items()] == ["unreachable", "unreachable"]
    assert "Is Tally running" in api.reported_items()[0]["message"]
    up = make_bridge(config, api, fake_tally.url, job_log)
    await up.run_once()
    assert [i["outcome"] for i in api.reports[-1][1]["items"]] == ["created", "created"]
    assert len(fake_tally.requests) == 2
    await down.aclose()
    await up.aclose()


@pytest.mark.parametrize("reply", ["<HTML>busy</HTML>", 500])
async def test_an_unreadable_answer_is_in_doubt(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer, reply: str | int
) -> None:
    lease = contract("lease_sales.json")
    lease["jobs"][0]["items"] = [lease["jobs"][0]["items"][1]]
    api = FakeApi(lease)
    fake_tally.enqueue(reply)
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    (item,) = api.reported_items()
    assert item["outcome"] == "in_doubt"
    assert item["message"].endswith("Check Tally before retrying.")
    await bridge.aclose()


async def test_a_refused_report_does_not_stop_the_cycle(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi(contract("lease_sales.json"))
    api.report_status = 409
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    report = await bridge.run_once()
    assert (report.items, report.reported) == (2, 0)
    await bridge.aclose()


async def test_companies_come_from_tally_when_not_configured(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    config = dataclasses.replace(config, companies=())
    api = FakeApi()
    fake_tally.enqueue(
        collection_response("COMPANY", [(COMPANY, None), ("Second Synthetic Co", None)])
    )
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await bridge.run_once()
    assert api.registers[0]["companies"] == [COMPANY, "Second Synthetic Co"]
    assert "<TYPE>Company</TYPE>" in fake_tally.requests[0]
    # Tally down: registers with no companies rather than not at all.
    api2 = FakeApi()
    down = make_bridge(config, api2, f"http://127.0.0.1:{free_port()}", job_log)
    await down.run_once()
    assert api2.registers[0]["companies"] == []
    await bridge.aclose()
    await down.aclose()


async def test_registers_again_every_six_hours_and_prunes_daily(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    clock = Clock()
    old = clock.now - timedelta(days=40)
    stale = JobLog(job_log.path, clock=lambda: old)
    stale.finish("old-item", job_id="j", op="voucher.create", outcome="created")
    stale.close()
    api = FakeApi()
    bridge = make_bridge(config, api, fake_tally.url, job_log, clock=clock)
    await bridge.run_once()
    assert job_log.lookup("old-item") is None
    clock.now += timedelta(hours=5)
    await bridge.run_once()
    assert len(api.registers) == 1
    clock.now += timedelta(hours=1)
    await bridge.run_once()
    assert len(api.registers) == 2
    await bridge.aclose()


async def test_run_forever_polls_until_stopped(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi(contract("lease_sales.json"))
    stop = asyncio.Event()

    def on_lease(count: int) -> None:
        if count == 2:
            api.lease_status = 500  # an outage: backs off
        if count == 3:
            api.lease_status = 401  # the key was revoked: pauses
        if count >= 3:
            stop.set()

    api.on_lease = on_lease
    config = dataclasses.replace(config, poll_interval_s=5)
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await asyncio.wait_for(bridge.run_forever(stop, backoff=Backoff(base_s=0.01, cap_s=0.02)), 10)
    assert api.lease_count == 3
    assert len(api.reports) == 1
    await bridge.aclose()


async def test_run_forever_survives_unexpected_errors(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi({"jobs": "not a list"})
    stop = asyncio.Event()
    api.on_lease = lambda count: stop.set() if count >= 2 else None
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await asyncio.wait_for(bridge.run_forever(stop, backoff=Backoff(base_s=0.01, cap_s=0.02)), 10)
    assert api.lease_count == 2
    await bridge.aclose()


def test_outcome_json_leaves_out_empty_fields() -> None:
    assert ItemOutcome("i-1", "created").to_json() == {"id": "i-1", "outcome": "created"}
    full = ItemOutcome(
        "i-2",
        "rejected",
        tally_id="5",
        counters={"errors": 1},
        line_errors=("x",),
        message="x",
        masters={"ledger": []},
    ).to_json()
    assert set(full) == {
        "id",
        "outcome",
        "tally_id",
        "counters",
        "line_errors",
        "message",
        "masters",
    }


def test_from_config_builds_real_clients(config: BridgeConfig) -> None:
    bridge = Bridge.from_config(config)
    assert config.job_log_path.exists()
    asyncio.run(bridge.aclose())


async def test_stopping_finishes_the_current_item_and_reports_it(
    config: BridgeConfig, job_log: JobLog, fake_tally: FakeTallyServer
) -> None:
    api = FakeApi(contract("lease_sales.json"))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def responder(request: str) -> str:
        loop.call_soon_threadsafe(stop.set)  # the service manager asks to stop mid-job
        return import_response()

    fake_tally.set_responder(responder)
    bridge = make_bridge(config, api, fake_tally.url, job_log)
    await asyncio.wait_for(bridge.run_forever(stop), 10)
    assert len(fake_tally.requests) == 1
    assert [i["id"] for i in api.reported_items()] == [LEDGER_ITEM]
    assert job_log.lookup(VOUCHER_ITEM) is None  # never started: leased again later
    await bridge.aclose()
