"""The command line, against the fake Tally and a local stand-in for EximFlow's bridge routes."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from bridge_support import COMPANY, TOKEN, contract
from eximflow_tally_bridge.__main__ import main
from eximflow_tally_bridge.testing import FakeTallyServer, collection_response


class FakeEximFlow:
    """A real local HTTP server for the CLI (which builds its own clients)."""

    def __init__(self, *, status: int = 200) -> None:
        self.status = status
        self.paths: list[str] = []
        self.auth: list[str] = []
        self.lease = contract("lease_sales.json")
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                outer.paths.append(self.path)
                outer.auth.append(self.headers.get("Authorization", ""))
                length = int(self.headers.get("Content-Length", "0") or 0)
                self.rfile.read(length)
                if outer.status != 200:
                    body = b"{}"
                    self.send_response(outer.status)
                elif self.path.startswith("/api/v1/bridge/tally/jobs?"):
                    body = json.dumps(outer.lease).encode()
                    outer.lease = {"jobs": []}
                    self.send_response(200)
                else:
                    body = b'{"status": "ok"}'
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _answer  # noqa: N815
            do_POST = _answer  # noqa: N815

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.05), daemon=True
        )
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def keep_root_logging() -> Iterator[None]:
    """`main` configures logging for the process; put the test runner's handlers back."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)


@pytest.fixture
def eximflow() -> Iterator[FakeEximFlow]:
    server = FakeEximFlow()
    yield server
    server.stop()


def settings(tmp_path: Path, api_url: str, tally_url: str) -> Path:
    (tmp_path / "bridge.key").write_text(TOKEN, encoding="utf-8")
    path = tmp_path / "bridge.conf"
    path.write_text(
        f"api_url = {api_url}\napi_key_file = bridge.key\ntally_url = {tally_url}\n"
        f"companies = {COMPANY}\ndata_dir = {tmp_path / 'data'}\n",
        encoding="utf-8",
    )
    return path


def test_check_reports_both_sides_without_the_key(
    tmp_path: Path,
    eximflow: FakeEximFlow,
    fake_tally: FakeTallyServer,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EXIMFLOW_BRIDGE_KEY", raising=False)
    fake_tally.enqueue(collection_response("COMPANY", [(COMPANY, None)]))
    code = main(["--config", str(settings(tmp_path, eximflow.url, fake_tally.url)), "check"])
    out = capsys.readouterr().out
    assert code == 0
    assert "Tally at" in out
    assert "OK (1 companies open)" in out
    assert "OK (key accepted)" in out
    assert TOKEN not in out
    assert eximflow.auth == [f"Bearer {TOKEN}"]


def test_check_fails_when_the_key_is_refused(
    tmp_path: Path,
    fake_tally: FakeTallyServer,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EXIMFLOW_BRIDGE_KEY", raising=False)
    refused = FakeEximFlow(status=401)
    try:
        code = main(["--config", str(settings(tmp_path, refused.url, fake_tally.url)), "check"])
    finally:
        refused.stop()
    out = capsys.readouterr().out
    assert code == 1
    assert "refused the bridge key" in out
    assert TOKEN not in out


def test_check_fails_when_tally_is_down(
    tmp_path: Path,
    eximflow: FakeEximFlow,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EXIMFLOW_BRIDGE_KEY", raising=False)
    with FakeTallyServer() as tally:
        url = tally.url
    code = main(["--config", str(settings(tmp_path, eximflow.url, url)), "check"])
    assert code == 1
    assert "failed (Can't reach Tally" in capsys.readouterr().out


def test_once_runs_one_cycle(
    tmp_path: Path,
    eximflow: FakeEximFlow,
    fake_tally: FakeTallyServer,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EXIMFLOW_BRIDGE_KEY", raising=False)
    code = main(["--config", str(settings(tmp_path, eximflow.url, fake_tally.url)), "once"])
    assert code == 0
    assert "jobs=1 items=2 outcomes={'created': 2}" in capsys.readouterr().out
    assert len(fake_tally.requests) == 2
    assert (tmp_path / "data" / "joblog.sqlite3").exists()
    assert any(p.endswith("/result") for p in eximflow.paths)


def test_once_reports_an_api_failure(
    tmp_path: Path,
    fake_tally: FakeTallyServer,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EXIMFLOW_BRIDGE_KEY", raising=False)
    refused = FakeEximFlow(status=403)
    try:
        code = main(["--config", str(settings(tmp_path, refused.url, fake_tally.url)), "once"])
    finally:
        refused.stop()
    assert code == 1
    assert "failed:" in capsys.readouterr().out


def test_a_settings_problem_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EXIMFLOW_BRIDGE_KEY", raising=False)
    path = tmp_path / "bridge.conf"
    path.write_text("api_url = http://insecure.example\n", encoding="utf-8")
    assert main(["--config", str(path), "check"]) == 2
    assert "Settings problem" in capsys.readouterr().err
