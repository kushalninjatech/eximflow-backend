"""The Composio SDK adapter against the real SDK (composio==0.34.0) with a recorded HTTP transport:
no network. Proves every tool execution carries its pinned toolkit version (ADR 0108), how files
are staged (presigned URL + PUT) and downloaded, and how failures map to retry / permanent."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import requests

from app.clients.composio.base import (
    ComposioRejectedError,
    ComposioUnavailableError,
    RemoteFile,
    Tools,
    toolkit_of,
)
from app.clients.composio.composio import ComposioSDKClient, SafeHttpTransfer
from app.core.integration_constants import DEFAULT_COMPOSIO_TOOLKIT_VERSIONS

PINS = dict(DEFAULT_COMPOSIO_TOOLKIT_VERSIONS)
ALL_SLUGS = sorted(v for k, v in vars(Tools).items() if k.isupper())


@dataclass
class Recorded:
    """Composio's REST API as recorded from the SDK's requests (shapes from composio_client)."""

    calls: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    storage_backend: str = "s3"
    fail: Callable[[httpx.Request], httpx.Response | None] | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, request.url.path, body))
        if self.fail is not None and (failed := self.fail(request)) is not None:
            return failed
        path = request.url.path
        if request.method == "GET" and path.startswith("/api/v3.1/tools/"):
            slug = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    "slug": slug,
                    "name": slug,
                    "description": "",
                    "input_parameters": {"type": "object", "properties": {}},
                    "output_parameters": {},
                    "toolkit": {"slug": slug.split("_")[0].lower(), "name": "x", "logo": ""},
                    "version": "20261120_00",
                },
            )
        if path.startswith("/api/v3.1/tools/execute/"):
            return httpx.Response(
                200,
                json={"data": {"id": "gm-1"}, "error": None, "successful": True, "log_id": "l"},
            )
        if path == "/api/v3.1/files/upload/request":
            return httpx.Response(
                200,
                json={
                    "id": "req_file_1",
                    "key": f"projects/pr_1/requests/{body['toolkit_slug']}/"
                    f"{body['tool_slug']}/{body['filename']}",
                    "metadata": {"storage_backend": self.storage_backend},
                    "newPresignedUrl": "https://storage.composio.example/up?X-Amz-Signature=s",
                    "type": "new",
                },
            )
        return httpx.Response(404, json={"error": {"message": "not recorded"}})

    def executions(self) -> list[tuple[str, dict[str, Any]]]:
        return [
            (path.rsplit("/", 1)[-1], body)
            for method, path, body in self.calls
            if method == "POST" and path.startswith("/api/v3.1/tools/execute/")
        ]

    def schema_lookups(self) -> list[str]:
        return [
            path.rsplit("/", 1)[-1]
            for method, path, _ in self.calls
            if method == "GET" and path.startswith("/api/v3.1/tools/")
        ]


@dataclass
class Transfer:
    puts: list[tuple[str, bytes, dict[str, str]]] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)
    put_error: Exception | None = None

    def put(self, url: str, data: bytes, headers: Mapping[str, str]) -> None:
        if self.put_error is not None:
            raise self.put_error
        self.puts.append((url, data, dict(headers)))

    def get(self, url: str, *, max_bytes: int) -> bytes:
        content = self.files[url]
        if len(content) > max_bytes:
            raise ComposioRejectedError("file too large")
        return content


def real_sdk(recorded: Recorded, pins: Mapping[str, str] | None = PINS) -> Any:
    from composio import Composio

    return Composio(
        api_key="ak_test",
        toolkit_versions=dict(pins) if pins is not None else None,
        http_client=httpx.Client(transport=httpx.MockTransport(recorded)),
        allow_tracking=False,
        max_retries=0,
    )


def client(
    recorded: Recorded | None = None, *, pins: Mapping[str, str] = PINS
) -> tuple[ComposioSDKClient, Recorded, Transfer]:
    recorded = recorded or Recorded()
    transfer = Transfer()
    adapter = ComposioSDKClient(
        "ak_test", toolkit_versions=pins, sdk=real_sdk(recorded, pins), transfer=transfer
    )
    return adapter, recorded, transfer


# ---------------------------------------------------------------- finding 1: pinned versions


def test_without_a_pinned_version_the_sdk_refuses_to_execute() -> None:
    """Why this ADR exists: the SDK resolves "latest" and raises before any request."""
    from composio.exceptions import ToolVersionRequiredError

    recorded = Recorded()
    sdk = real_sdk(recorded, pins=None)
    with pytest.raises(ToolVersionRequiredError):
        sdk.tools.execute(Tools.GMAIL_SEND_EMAIL, {}, connected_account_id="ca_1")
    assert recorded.executions() == []


@pytest.mark.parametrize("slug", ALL_SLUGS)
async def test_every_tool_we_call_executes_at_its_pinned_version(slug: str) -> None:
    adapter, recorded, _ = client()
    result = await adapter.execute(slug, account_id="ca_1", arguments={"x": "y"})
    assert result.successful
    [(executed, body)] = recorded.executions()
    toolkit = toolkit_of(slug)
    assert toolkit is not None
    assert executed == slug
    assert body["version"] == PINS[toolkit]
    assert body["connected_account_id"] == "ca_1"
    assert body["arguments"] == {"x": "y"}


async def test_a_pin_from_settings_overrides_the_default() -> None:
    pins = {**PINS, "gmail": "20261201_03"}
    adapter, recorded, _ = client(pins=pins)
    await adapter.execute(Tools.GMAIL_SEND_EMAIL, account_id="ca_1", arguments={})
    assert recorded.executions()[0][1]["version"] == "20261201_03"


async def test_a_toolkit_without_a_pin_is_refused_before_any_request() -> None:
    adapter, recorded, _ = client(pins={"gmail": "20261120_00"})
    with pytest.raises(ComposioRejectedError, match="no pinned toolkit version"):
        await adapter.execute(Tools.OUTLOOK_SEND_EMAIL, account_id="ca_1", arguments={})
    with pytest.raises(ComposioRejectedError):
        await adapter.execute("SLACK_SEND_MESSAGE", account_id="ca_1", arguments={})
    assert recorded.calls == []


async def test_the_schema_is_looked_up_once_per_tool() -> None:
    adapter, recorded, _ = client()
    for _ in range(3):
        await adapter.execute(Tools.GMAIL_SEND_EMAIL, account_id="ca_1", arguments={})
    assert recorded.schema_lookups() == [Tools.GMAIL_SEND_EMAIL]
    assert len(recorded.executions()) == 3


async def test_a_failed_schema_lookup_certainly_sent_nothing() -> None:
    def down(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET":
            raise httpx.ConnectError("down", request=request)
        return None

    adapter, recorded, _ = client(Recorded(fail=down))
    with pytest.raises(ComposioUnavailableError) as exc:
        await adapter.execute(Tools.GMAIL_SEND_EMAIL, account_id="ca_1", arguments={})
    assert exc.value.not_sent is True
    assert recorded.executions() == []


async def test_a_failure_during_execute_may_have_sent() -> None:
    def drop(request: httpx.Request) -> httpx.Response | None:
        if "/tools/execute/" in request.url.path:
            raise httpx.ReadTimeout("slow", request=request)
        return None

    adapter, _, _ = client(Recorded(fail=drop))
    with pytest.raises(ComposioUnavailableError) as exc:
        await adapter.execute(Tools.GMAIL_SEND_EMAIL, account_id="ca_1", arguments={})
    assert exc.value.not_sent is False


async def test_a_refused_execution_is_permanent() -> None:
    def refuse(request: httpx.Request) -> httpx.Response | None:
        if "/tools/execute/" in request.url.path:
            return httpx.Response(400, json={"error": {"message": "bad args"}})
        return None

    adapter, _, _ = client(Recorded(fail=refuse))
    with pytest.raises(ComposioRejectedError, match="400"):
        await adapter.execute(Tools.GMAIL_SEND_EMAIL, account_id="ca_1", arguments={})


def test_the_factory_builds_the_sdk_with_pins_and_no_telemetry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import composio

    from app.clients.composio import factory
    from app.core.config import Settings
    from app.core.constants import AppEnv

    seen: dict[str, Any] = {}

    class Spy:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

    monkeypatch.setattr(composio, "Composio", Spy)
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        app_env=AppEnv.TEST,
        composio_api_key="ak_test",
        composio_toolkit_versions={"outlook": "20261201_00"},
    )
    monkeypatch.setattr(factory, "get_settings", lambda: settings)
    factory.get_composio.cache_clear()
    try:
        assert isinstance(factory.get_composio(), ComposioSDKClient)
    finally:
        factory.get_composio.cache_clear()
    assert seen["toolkit_versions"] == {**PINS, "outlook": "20261201_00"}
    assert seen["allow_tracking"] is False
    assert "dangerously_allow_auto_upload_download_files" not in seen


# ---------------------------------------------------------------- finding 2: staging files


async def test_stage_file_requests_a_presigned_url_then_puts_the_bytes() -> None:
    adapter, recorded, transfer = client()
    content = b"%PDF-1.7 synthetic invoice"
    staged = await adapter.stage_file(
        tool_slug=Tools.GMAIL_SEND_EMAIL,
        filename="INV-0418.pdf",
        mimetype="application/pdf",
        content=content,
    )
    [(method, path, body)] = recorded.calls
    assert (method, path) == ("POST", "/api/v3.1/files/upload/request")
    assert body == {
        "toolkit_slug": "gmail",
        "tool_slug": "GMAIL_SEND_EMAIL",
        "filename": "INV-0418.pdf",
        "mimetype": "application/pdf",
        "md5": hashlib.md5(content, usedforsecurity=False).hexdigest(),
    }
    [(url, data, headers)] = transfer.puts
    assert url.startswith("https://storage.composio.example/up")
    assert data == content
    assert headers == {"Content-Type": "application/pdf"}
    assert staged.as_argument() == {
        "name": "INV-0418.pdf",
        "mimetype": "application/pdf",
        "s3key": "projects/pr_1/requests/gmail/GMAIL_SEND_EMAIL/INV-0418.pdf",
    }


async def test_azure_storage_gets_the_block_blob_header() -> None:
    adapter, _, transfer = client(Recorded(storage_backend="azure_blob_storage"))
    await adapter.stage_file(
        tool_slug=Tools.WHATSAPP_UPLOAD_MEDIA,
        filename="PL.pdf",
        mimetype="application/pdf",
        content=b"x",
    )
    assert transfer.puts[0][2] == {"Content-Type": "application/pdf", "x-ms-blob-type": "BlockBlob"}


async def test_a_staging_failure_is_never_a_send() -> None:
    def down(request: httpx.Request) -> httpx.Response | None:
        raise httpx.ConnectError("down", request=request)

    adapter, _, _ = client(Recorded(fail=down))
    with pytest.raises(ComposioUnavailableError) as exc:
        await adapter.stage_file(
            tool_slug=Tools.GMAIL_SEND_EMAIL, filename="a.pdf", mimetype="application/pdf",
            content=b"x",
        )  # fmt: skip
    assert exc.value.not_sent is True

    adapter, _, transfer = client()
    transfer.put_error = ComposioUnavailableError("upload 503")
    with pytest.raises(ComposioUnavailableError) as exc:
        await adapter.stage_file(
            tool_slug=Tools.GMAIL_SEND_EMAIL, filename="a.pdf", mimetype="application/pdf",
            content=b"x",
        )  # fmt: skip
    assert exc.value.not_sent is True


async def test_staging_for_an_unpinned_toolkit_is_refused() -> None:
    adapter, recorded, _ = client()
    with pytest.raises(ComposioRejectedError):
        await adapter.stage_file(
            tool_slug="SLACK_UPLOAD_FILE", filename="a", mimetype="text/plain", content=b"x"
        )
    assert recorded.calls == []


async def test_download_file_goes_through_the_transfer_with_a_cap() -> None:
    adapter, _, transfer = client()
    transfer.files["https://s3.composio.example/f"] = b"12345"
    file = RemoteFile(s3url="https://s3.composio.example/f")
    assert await adapter.download_file(file, max_bytes=5) == b"12345"
    with pytest.raises(ComposioRejectedError, match="too large"):
        await adapter.download_file(file, max_bytes=4)
    with pytest.raises(ComposioRejectedError, match="refused"):
        await adapter.download_file(RemoteFile(s3url="http://s3.composio.example/f"), max_bytes=9)


# ---------------------------------------------------------------- the HTTP side (SSRF-guarded)


class FakeResponse:
    def __init__(
        self, status: int, chunks: list[bytes] | None = None, length: str | None = None
    ) -> None:
        self.status_code = status
        self._chunks = chunks or []
        self.headers = {"Content-Length": length} if length is not None else {}
        self.closed = False

    def iter_content(self, chunk_size: int) -> Iterator[bytes]:
        yield from self._chunks

    def close(self) -> None:
        self.closed = True


def patch_request(
    monkeypatch: pytest.MonkeyPatch, outcome: FakeResponse | Exception
) -> list[tuple[str, str, dict[str, Any]]]:
    from composio.utils import url_safety

    calls: list[tuple[str, str, dict[str, Any]]] = []

    def fake(method: str, url: str, **kwargs: Any) -> FakeResponse:
        calls.append((method, url, kwargs))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(url_safety, "safe_request", fake)
    return calls


def test_put_sends_the_headers_with_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = patch_request(monkeypatch, FakeResponse(200))
    SafeHttpTransfer().put("https://up.example/x", b"data", {"Content-Type": "application/pdf"})
    [(method, url, kwargs)] = calls
    assert (method, url) == ("PUT", "https://up.example/x")
    assert kwargs["headers"] == {"Content-Type": "application/pdf"}
    assert kwargs["data"] == b"data"
    assert kwargs["timeout"] == (10.0, 60.0)


@pytest.mark.parametrize(
    ("outcome", "error", "not_sent"),
    [
        (FakeResponse(403), ComposioRejectedError, None),
        (FakeResponse(503), ComposioUnavailableError, True),
        (FakeResponse(429), ComposioUnavailableError, True),
        (requests.ConnectionError("reset"), ComposioUnavailableError, True),
    ],
)
def test_put_failures(
    monkeypatch: pytest.MonkeyPatch,
    outcome: FakeResponse | Exception,
    error: type[Exception],
    not_sent: bool | None,
) -> None:
    patch_request(monkeypatch, outcome)
    with pytest.raises(error) as exc:
        SafeHttpTransfer().put("https://up.example/x", b"d", {})
    if not_sent is not None:
        assert isinstance(exc.value, ComposioUnavailableError)
        assert exc.value.not_sent is not_sent


def test_get_streams_within_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    response = FakeResponse(200, [b"abc", b"de"], length="5")
    calls = patch_request(monkeypatch, response)
    assert SafeHttpTransfer().get("https://dl.example/f", max_bytes=5) == b"abcde"
    assert calls[0][2]["stream"] is True
    assert response.closed


@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        (FakeResponse(200, [b"x"], length="999"), ComposioRejectedError),  # declared too large
        (FakeResponse(200, [b"abc", b"def"], length=None), ComposioRejectedError),  # streamed
        (FakeResponse(200, [b"abc", b"def"], length="2"), ComposioRejectedError),  # header lied
        (FakeResponse(404), ComposioRejectedError),
        (FakeResponse(500), ComposioUnavailableError),
        (requests.ReadTimeout("slow"), ComposioUnavailableError),
    ],
)
def test_get_failures(
    monkeypatch: pytest.MonkeyPatch, outcome: FakeResponse | Exception, error: type[Exception]
) -> None:
    patch_request(monkeypatch, outcome)
    with pytest.raises(error):
        SafeHttpTransfer().get("https://dl.example/f", max_bytes=5)


@pytest.mark.parametrize("url", ["https://127.0.0.1/f", "https://169.254.169.254/latest"])
def test_internal_addresses_are_refused_without_a_request(url: str) -> None:
    with pytest.raises(ComposioRejectedError, match="refused"):
        SafeHttpTransfer().get(url, max_bytes=10)
    with pytest.raises(ComposioRejectedError, match="refused"):
        SafeHttpTransfer().put(url, b"x", {})


def test_a_host_that_does_not_resolve_is_retried_not_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    from composio.exceptions import BlockedInternalUrlError

    def unresolved() -> BlockedInternalUrlError:
        error = BlockedInternalUrlError('Could not resolve host "up.example"')
        error.__cause__ = socket.gaierror(8, "nodename nor servname provided")
        return error

    patch_request(monkeypatch, unresolved())
    with pytest.raises(ComposioUnavailableError) as put:
        SafeHttpTransfer().put("https://up.example/x", b"d", {})
    assert put.value.not_sent is True
    with pytest.raises(ComposioUnavailableError):
        SafeHttpTransfer().get("https://up.example/x", max_bytes=5)
