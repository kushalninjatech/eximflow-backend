"""Shared fixtures. Every test is hermetic: the only network is a fake Tally on 127.0.0.1 and
httpx mock transports. All names, numbers and addresses are synthetic."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from bridge_support import COMPANY, TOKEN
from eximflow_tally_bridge.config import BridgeConfig, Secret
from eximflow_tally_bridge.joblog import JobLog
from eximflow_tally_bridge.testing import FakeTallyServer


@pytest.fixture
def config(tmp_path: Path) -> BridgeConfig:
    return BridgeConfig(
        api_url="http://127.0.0.1:8000",
        api_key=Secret(TOKEN),
        machine_name="SYNTHETIC-PC",
        data_dir=tmp_path / "bridge",
        companies=(COMPANY,),
        tally_version="TallyPrime 7.2 (synthetic)",
        poll_interval_s=5,
        max_backoff_s=60,
    )


@pytest.fixture
def job_log(tmp_path: Path) -> Iterator[JobLog]:
    log = JobLog(tmp_path / "joblog.sqlite3")
    yield log
    log.close()


@pytest.fixture
def fake_tally() -> Iterator[FakeTallyServer]:
    with FakeTallyServer() as server:
        yield server
