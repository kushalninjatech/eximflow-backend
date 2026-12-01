"""End to end: the real bridge package against a fake Tally Prime (a local HTTP server speaking
the documented XML) and this API on the test database (ADR 0116, 0118).

invoice → timer → sync item → lease → voucher XML → Tally answers → result → sync log; a Tally
LINEERROR → a failed entry with a readable message → retry → in Tally. All data is synthetic."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from eximflow_tally_bridge.api import EximFlowApi
from eximflow_tally_bridge.config import BridgeConfig, Secret
from eximflow_tally_bridge.joblog import JobLog
from eximflow_tally_bridge.runner import Bridge
from eximflow_tally_bridge.tally import TallyClient
from eximflow_tally_bridge.testing import (
    FakeTallyServer,
    Reply,
    default_responder,
    line_error_response,
)
from fastapi import FastAPI

from tests.integration.conftest import Workspace
from tests.integration.payments.support import FX, customer, invoice, post, sales_order
from tests.integration.tally.support import (
    COMPANY,
    SYNC_LOG,
    new_key,
    reconcile,
    set_mapping,
    sync_log,
)


@pytest.fixture
def fake_tally() -> Iterator[FakeTallyServer]:
    with FakeTallyServer() as server:
        yield server


@pytest.fixture
async def api_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _no_sleep(_: float) -> None:
    return None


def _bridge(token: str, api: httpx.AsyncClient, tally: FakeTallyServer, data: Path) -> Bridge:
    config = BridgeConfig(
        api_url="http://test",
        api_key=Secret(token),
        machine_name="SYNTH-TALLY-PC",
        data_dir=data,
        companies=(COMPANY,),
        tally_version="TallyPrime 7.2",
    )
    return Bridge(
        config,
        api=EximFlowApi("http://test", Secret(token), client=api, max_attempts=1, sleep=_no_sleep),
        tally=TallyClient(tally.url, timeout_s=10),
        job_log=JobLog(data / "joblog.sqlite3"),
    )


async def _invoice(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    await post(
        client,
        FX,
        {"base": "USD", "quote": "INR", "rate_date": "2026-11-19", "rate": "84.25"},
        ws.headers(),
    )
    cust = await customer(client, ws)
    so = await sales_order(client, ws, cust)
    return await invoice(client, ws, so["id"], issue_date="2026-11-20")


async def test_invoice_reaches_tally_and_the_sync_log_says_so(
    client: httpx.AsyncClient,
    api_client: httpx.AsyncClient,
    ws: Workspace,
    fake_tally: FakeTallyServer,
    tmp_path: Path,
) -> None:
    await set_mapping(client, ws)
    token = str((await new_key(client, ws))["token"])
    inv = await _invoice(client, ws)
    await reconcile(ws)

    bridge = _bridge(token, api_client, fake_tally, tmp_path)
    try:
        report = await bridge.run_once()
    finally:
        await bridge.aclose()

    assert report.jobs == 1
    assert report.reported == 1
    vouchers = [r for r in fake_tally.requests if "<VOUCHER " in r]
    [sales_xml] = vouchers
    assert f"<SVCURRENTCOMPANY>{COMPANY}</SVCURRENTCOMPANY>" in sales_xml
    assert 'VCHTYPE="Sales" ACTION="Create"' in sales_xml
    assert f"<VOUCHERNUMBER>{inv['ref']}</VOUCHERNUMBER>" in sales_xml
    assert "<DATE>20261120</DATE>" in sales_xml
    assert "<AMOUNT>-1048912.50</AMOUNT>" in sales_xml
    assert "<AMOUNT>1048912.50</AMOUNT>" in sales_xml
    assert f"<NAME>{inv['ref']}</NAME>" in sales_xml
    assert "<BILLTYPE>New Ref</BILLTYPE>" in sales_xml
    assert any("<LEDGER " in r and 'ACTION="Create"' in r for r in fake_tally.requests)

    log = {i["kind"]: i for i in await sync_log(client, ws)}
    assert log["sales_voucher"]["status"] == "succeeded"
    assert log["sales_voucher"]["status_label"] == "In Tally"
    assert log["sales_voucher"]["tally_id"]
    assert log["ledger"]["status"] == "succeeded"
    assert log["export_masters"]["status"] == "succeeded"
    status = (await client.get("/api/v1/integrations/tally", headers=ws.headers())).json()
    assert status["connection"] == "online"
    assert status["bridges"][0]["company_open"] is True
    assert status["counts"]["succeeded"] == 3
    assert status["last_success_at"] is not None


async def test_a_tally_line_error_fails_readably_and_retry_sends_it_again(
    client: httpx.AsyncClient,
    api_client: httpx.AsyncClient,
    ws: Workspace,
    fake_tally: FakeTallyServer,
    tmp_path: Path,
) -> None:
    await set_mapping(client, ws)
    token = str((await new_key(client, ws))["token"])
    inv = await _invoice(client, ws)
    await reconcile(ws)

    broken = {"sales": True}

    def tally(request: str) -> Reply:
        if 'VCHTYPE="Sales"' in request and broken["sales"]:
            return line_error_response("Ledger 'Export Sales' does not exist!")
        return default_responder(request)

    fake_tally.set_responder(tally)
    bridge = _bridge(token, api_client, fake_tally, tmp_path)
    try:
        await bridge.run_once()
        [sales] = await sync_log(client, ws, kind="sales_voucher")
        assert sales["status"] == "failed"
        assert sales["error_code"] == "ledger_missing"
        assert sales["error_message"] == (
            "Tally has no ledger named “Export Sales”. Create it in Tally or choose another one "
            "in Tally settings, then retry."
        )
        assert sales["tally_errors"] == ["Ledger 'Export Sales' does not exist!"]
        assert sales["can_retry"] is True
        # A rejection isn't retried by itself: nothing is leased again.
        assert (await bridge.run_once()).jobs == 0

        broken["sales"] = False  # the accountant created the ledger in Tally
        r = await client.post(f"{SYNC_LOG}/{sales['id']}/retry", headers=ws.headers())
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "pending"
        report = await bridge.run_once()
    finally:
        await bridge.aclose()

    assert report.outcomes["created"] == 1
    [sales] = await sync_log(client, ws, kind="sales_voucher")
    assert sales["status"] == "succeeded"
    assert sales["generation"] == 1
    assert sales["voucher_number"] == inv["ref"]
    sent = [r for r in fake_tally.requests if 'VCHTYPE="Sales"' in r]
    assert len(sent) == 2  # refused once, accepted after the retry
