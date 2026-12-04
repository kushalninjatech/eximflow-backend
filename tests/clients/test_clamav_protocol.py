"""ClamAV adapter against an in-process fake clamd speaking the documented protocol (ADR 0431):
`zINSTREAM\\0`, chunks of a 4-byte big-endian length + data, a zero-length chunk to end, and a
NUL-terminated reply. Covers verdicts, fail-closed errors, framing, the factory and readiness."""

from __future__ import annotations

import asyncio
import contextlib
import struct
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field

import httpx
import pytest
from fastapi import FastAPI

from app.clients.scanning.base import ScannerUnavailableError, ScanResult
from app.clients.scanning.clamav import (
    CHUNK_BYTES,
    MAX_REPLY_BYTES,
    ClamAVScanner,
    parse_scan_reply,
)
from app.clients.scanning.factory import (
    get_clamav_scanner,
    get_virus_scanner,
    largest_upload_bytes,
    virus_scanner_checks,
)
from app.core.config import Settings, get_settings
from app.core.constants import DependencyName
from app.core.exceptions import ConfigError, install_error_handlers

EICAR_SIGNATURE = "Win.Test.EICAR_HDB-1"


@dataclass
class FakeClamd:
    """Records each connection's command and INSTREAM chunk lengths; answers with `reply`.

    `mode`: `reply` (answer after the stream ends), `limit` (answer "INSTREAM size limit
    exceeded" once `limit_bytes` arrived, then close), `silent` (never answer), `close` (close
    without a reply), `partial` (send `reply` without its NUL terminator, then close),
    `oversize` (a NUL-terminated `FOUND` reply longer than the client reads)."""

    reply: bytes = b"stream: OK"
    mode: str = "reply"
    limit_bytes: int = 0
    commands: list[bytes] = field(default_factory=list)
    chunks: list[list[int]] = field(default_factory=list)
    received: list[bytes] = field(default_factory=list)
    port: int = 0

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            command = await reader.readuntil(b"\0")
            self.commands.append(command)
            if self.mode == "close":
                return
            if command == b"zINSTREAM\0" and await self._read_stream(reader, writer):
                return
            if self.mode == "silent":
                await asyncio.sleep(3600)
            reply = b"PONG" if command == b"zPING\0" else self.reply
            if self.mode == "oversize":
                reply = b"stream: " + b"A" * (2 * MAX_REPLY_BYTES) + b" FOUND"
            writer.write(reply if self.mode == "partial" else reply + b"\0")
            await writer.drain()
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def _read_stream(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> bool:
        """Read chunks until the zero-length one. True when the size limit ended the stream."""
        lengths: list[int] = []
        data = bytearray()
        self.chunks.append(lengths)
        while True:
            (length,) = struct.unpack(">I", await reader.readexactly(4))
            lengths.append(length)
            if length == 0:
                self.received.append(bytes(data))
                return False
            data += await reader.readexactly(length)
            if self.mode == "limit" and len(data) > self.limit_bytes:
                writer.write(b"INSTREAM size limit exceeded. ERROR\0")
                await writer.drain()
                return True


@contextlib.asynccontextmanager
async def serve(fake: FakeClamd) -> AsyncIterator[FakeClamd]:
    server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
    fake.port = server.sockets[0].getsockname()[1]
    try:
        yield fake
    finally:
        server.close()
        # Silent connections are still open; don't wait for them.
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(1):
                await server.wait_closed()


def scanner(
    port: int, *, timeout_s: float = 5, max_bytes: int = 1 << 20, **kw: int
) -> ClamAVScanner:
    return ClamAVScanner("127.0.0.1", port, timeout_s=timeout_s, max_bytes=max_bytes, **kw)


async def closed_port() -> int:
    """A port nothing listens on (bound, then released)."""
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port: int = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    return port


# ---------------------------------------------------------------- AC1: OK → clean


async def test_ok_reply_is_clean_and_clamd_receives_the_exact_bytes() -> None:
    data = b"%PDF-1.7 synthetic certificate of origin"
    async with serve(FakeClamd(reply=b"stream: OK")) as clamd:
        result = await scanner(clamd.port).scan(data, "coo.pdf")
    assert result == ScanResult(clean=True)
    assert clamd.commands == [b"zINSTREAM\0"]
    assert clamd.received == [data]


# ---------------------------------------------------------------- AC2: FOUND → infected


async def test_found_reply_is_unclean_with_the_signature() -> None:
    reply = f"stream: {EICAR_SIGNATURE} FOUND".encode()
    async with serve(FakeClamd(reply=reply)) as clamd:
        result = await scanner(clamd.port).scan(b"%PDF-1.7 synthetic", "bl.pdf")
    assert result == ScanResult(clean=False, signature=EICAR_SIGNATURE)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("stream: OK", ScanResult(clean=True)),
        ("stream: Eicar-Signature FOUND", ScanResult(clean=False, signature="Eicar-Signature")),
        ("stream: Some Name With Spaces FOUND", ScanResult(False, "Some Name With Spaces")),
    ],
)
def test_parse_scan_reply_verdicts(reply: str, expected: ScanResult) -> None:
    assert parse_scan_reply(reply) == expected


# ---------------------------------------------------------------- AC3: fail closed


@pytest.mark.parametrize(
    "reply",
    [
        "INSTREAM size limit exceeded. ERROR",
        "stream: Can't allocate memory ERROR",
        "stream: lstat() failed: No such file or directory. ERROR",
        "UNKNOWN COMMAND",
        "stream: ",
        "stream: FOUND",
        "stream: OKAY",
        "",
    ],
)
def test_any_other_reply_is_scanner_unavailable_never_clean(reply: str) -> None:
    with pytest.raises(ScannerUnavailableError):
        parse_scan_reply(reply)


async def test_error_reply_raises_scanner_unavailable() -> None:
    async with serve(FakeClamd(reply=b"stream: Can't allocate memory ERROR")) as clamd:
        with pytest.raises(ScannerUnavailableError, match="ERROR"):
            await scanner(clamd.port).scan(b"%PDF-1.7", "x.pdf")


async def test_unreachable_clamd_raises_scanner_unavailable() -> None:
    port = await closed_port()
    with pytest.raises(ScannerUnavailableError, match="failed"):
        await scanner(port).scan(b"%PDF-1.7", "x.pdf")


async def test_silent_clamd_times_out_as_scanner_unavailable() -> None:
    async with serve(FakeClamd(mode="silent")) as clamd:
        with pytest.raises(ScannerUnavailableError, match="didn't answer"):
            await scanner(clamd.port, timeout_s=0.2).scan(b"%PDF-1.7", "x.pdf")


async def test_connection_closed_without_a_reply_is_scanner_unavailable() -> None:
    async with serve(FakeClamd(mode="close")) as clamd:
        with pytest.raises(ScannerUnavailableError):
            await scanner(clamd.port).scan(b"%PDF-1.7", "x.pdf")


async def test_size_limit_exceeded_mid_stream_is_scanner_unavailable() -> None:
    # clamd answers and hangs up while chunks are still coming: the reply is read and parsed
    # (not lost to the reset), and it is an ERROR, never "clean".
    async with serve(FakeClamd(mode="limit", limit_bytes=4096)) as clamd:
        with pytest.raises(ScannerUnavailableError, match=r"size limit exceeded\. ERROR") as exc:
            await scanner(clamd.port, chunk_bytes=1024).scan(b"A" * 64 * 1024, "big.pdf")
    assert exc.value.__cause__ is None


@pytest.mark.parametrize("reply", [b"stream: OK", b"stream: Eicar-Signature FOUND"])
async def test_reply_cut_off_before_its_nul_is_scanner_unavailable(reply: bytes) -> None:
    # Under `z` framing clamd always ends the record with NUL: an unterminated one is never parsed.
    async with serve(FakeClamd(reply=reply, mode="partial")) as clamd:
        with pytest.raises(ScannerUnavailableError, match="IncompleteReadError"):
            await scanner(clamd.port).scan(b"%PDF-1.7", "x.pdf")


async def test_reply_longer_than_max_reply_bytes_is_scanner_unavailable() -> None:
    async with serve(FakeClamd(mode="oversize")) as clamd:
        with pytest.raises(ScannerUnavailableError, match="LimitOverrunError"):
            await scanner(clamd.port).scan(b"%PDF-1.7", "x.pdf")


async def test_file_above_clamav_max_bytes_is_refused_without_connecting() -> None:
    async with serve(FakeClamd()) as clamd:
        with pytest.raises(ScannerUnavailableError, match="CLAMAV_MAX_BYTES"):
            await scanner(clamd.port, max_bytes=10).scan(b"A" * 11, "x.pdf")
    assert clamd.commands == []


# ---------------------------------------------------------------- AC4: chunked framing


async def test_a_file_larger_than_one_chunk_is_streamed_in_framed_chunks() -> None:
    data = bytes(range(256)) * 40  # 10,240 bytes
    async with serve(FakeClamd()) as clamd:
        result = await scanner(clamd.port, chunk_bytes=4096).scan(data, "x.pdf")
    assert result.clean
    # 4096 + 4096 + 2048, then the zero-length chunk that ends the stream.
    assert clamd.chunks == [[4096, 4096, 2048, 0]]
    assert clamd.received == [data]


async def test_default_chunk_size_frames_a_multi_chunk_file() -> None:
    data = b"B" * (CHUNK_BYTES * 2 + 1)
    async with serve(FakeClamd()) as clamd:
        await scanner(clamd.port).scan(data, "x.pdf")
    assert clamd.chunks == [[CHUNK_BYTES, CHUNK_BYTES, 1, 0]]
    assert clamd.received == [data]


async def test_empty_file_sends_only_the_end_of_stream_chunk() -> None:
    async with serve(FakeClamd()) as clamd:
        await scanner(clamd.port).scan(b"", "x.pdf")
    assert clamd.chunks == [[0]]


def test_chunk_size_must_be_positive() -> None:
    with pytest.raises(ValueError, match="chunk_bytes"):
        scanner(3310, chunk_bytes=0)


# ---------------------------------------------------------------- factory (AC4 config)


@pytest.fixture
def clamav_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    monkeypatch.setenv("VIRUS_SCANNER", "clamav")
    monkeypatch.setenv("CLAMAV_HOST", "127.0.0.1")
    caches = (get_settings, get_virus_scanner, get_clamav_scanner)
    for cached in caches:
        cached.cache_clear()
    yield monkeypatch
    for cached in caches:
        cached.cache_clear()


def point_at(env: pytest.MonkeyPatch, port: int) -> None:
    env.setenv("CLAMAV_PORT", str(port))
    for cached in (get_settings, get_virus_scanner, get_clamav_scanner):
        cached.cache_clear()


def test_settings_defaults() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.virus_scanner == "none"
    assert (settings.clamav_host, settings.clamav_port) == ("localhost", 3310)
    assert settings.clamav_timeout_s == 30
    assert settings.clamav_max_bytes >= largest_upload_bytes(settings)[1]


def test_factory_builds_clamav_scanner(clamav_env: pytest.MonkeyPatch) -> None:
    assert isinstance(get_virus_scanner(), ClamAVScanner)
    assert get_virus_scanner() is get_clamav_scanner()


def test_clamav_max_bytes_below_the_document_limit_is_a_config_error(
    clamav_env: pytest.MonkeyPatch,
) -> None:
    clamav_env.setenv("DOCUMENT_MAX_BYTES", str(25 * 1024 * 1024))
    clamav_env.setenv("CLAMAV_MAX_BYTES", str(25 * 1024 * 1024 - 1))
    with pytest.raises(ConfigError, match="DOCUMENT_MAX_BYTES"):
        get_virus_scanner()


def test_clamav_max_bytes_below_any_upload_limit_is_a_config_error(
    clamav_env: pytest.MonkeyPatch,
) -> None:
    clamav_env.setenv("DOCUMENT_MAX_BYTES", str(1024))
    clamav_env.setenv("STATEMENT_MAX_BYTES", str(64 * 1024 * 1024))
    clamav_env.setenv("CLAMAV_MAX_BYTES", str(32 * 1024 * 1024))
    with pytest.raises(ConfigError, match="STATEMENT_MAX_BYTES"):
        get_virus_scanner()


def test_clamav_max_bytes_equal_to_the_largest_limit_is_accepted(
    clamav_env: pytest.MonkeyPatch,
) -> None:
    clamav_env.setenv("CLAMAV_MAX_BYTES", str(25 * 1024 * 1024))
    assert isinstance(get_virus_scanner(), ClamAVScanner)


def test_unknown_scanner_is_still_a_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRUS_SCANNER", "cloud")
    get_settings.cache_clear()
    get_virus_scanner.cache_clear()
    try:
        with pytest.raises(ConfigError, match="cloud"):
            get_virus_scanner()
    finally:
        get_settings.cache_clear()
        get_virus_scanner.cache_clear()


# ---------------------------------------------------------------- AC5: readiness


async def test_ping_is_pong() -> None:
    async with serve(FakeClamd()) as clamd:
        await scanner(clamd.port).ping()
    assert clamd.commands == [b"zPING\0"]


async def test_ping_without_pong_raises() -> None:
    async with serve(FakeClamd(mode="close")) as clamd:
        with pytest.raises(ScannerUnavailableError):
            await scanner(clamd.port).ping()


async def test_no_scanner_check_unless_clamav(
    monkeypatch: pytest.MonkeyPatch, client: httpx.AsyncClient
) -> None:
    monkeypatch.setenv("VIRUS_SCANNER", "none")
    get_settings.cache_clear()
    try:
        assert DependencyName.CLAMAV not in virus_scanner_checks()
        body = (await client.get("/api/v1/readyz")).json()
        assert "clamav" not in body["dependencies"]
        assert "postgres" in body["dependencies"]  # the other checks still ran
    finally:
        get_settings.cache_clear()


async def test_readyz_reports_clamd_pong(
    clamav_env: pytest.MonkeyPatch, client: httpx.AsyncClient
) -> None:
    async with serve(FakeClamd()) as clamd:
        point_at(clamav_env, clamd.port)
        body = (await client.get("/api/v1/readyz")).json()
    assert body["dependencies"]["clamav"]["status"] == "ok"
    assert clamd.commands == [b"zPING\0"]


async def test_readyz_reports_unreachable_clamd_as_failing(
    clamav_env: pytest.MonkeyPatch, client: httpx.AsyncClient
) -> None:
    point_at(clamav_env, await closed_port())
    r = await client.get("/api/v1/readyz")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["dependencies"]["clamav"]["status"] == "error"
    assert body["dependencies"]["clamav"]["error"] == "ScannerUnavailableError"


# ---------------------------------------------------------------- AC3: the API's 503


async def test_scanner_unavailable_renders_503_problem() -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.post("/upload")
    async def upload() -> None:
        raise ScannerUnavailableError("clamd at 127.0.0.1:1 failed: ConnectionRefusedError")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post("/upload")
    assert r.status_code == 503
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["details"] == {"code": "scanner_unavailable"}
    assert body["type"].endswith("/unavailable")
    assert "127.0.0.1" not in r.text  # the scanner's message stays in the logs
