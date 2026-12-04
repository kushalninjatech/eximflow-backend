"""ClamAV adapter (ADR 0431): each upload is streamed from memory to the ClamAV daemon (`clamd`)
over TCP with `INSTREAM`. No temporary files, no new dependency: the protocol is a few bytes.

Protocol, as documented in "ClamD protocol" (https://docs.clamav.net/manual/Usage/ClamdProtocol.html,
read 2026-12-05):

- A command starting with `z` ends with a NUL byte (`zINSTREAM\\0`) and clamd ends its reply
  record with a NUL too (`n` uses newlines). We use `z`: a reply can't be cut short by a newline.
- `PING` checks clamd is responding; a healthy daemon replies `PONG`.
- `INSTREAM` sends the file on the same socket in chunks: a 4-byte unsigned length in network
  byte order (big-endian), then that many bytes; a zero-length chunk (`00 00 00 00`) ends the
  stream. The total must not exceed clamd's `StreamMaxLength`, or clamd answers
  `INSTREAM size limit exceeded` (an `ERROR` reply) and closes the connection.
- Replies: `stream: OK`, `stream: <signature> FOUND`, or a message ending in `ERROR`.

Fail closed: anything other than a clear `OK` or `FOUND` (unreachable, timeout, `ERROR`, a reply we
don't understand) raises `ScannerUnavailableError`, never a clean result. The signature goes to
the logs only (the caller logs it), never to users.
"""

from __future__ import annotations

import asyncio
import struct
from contextlib import suppress

from app.clients.scanning.base import ScannerUnavailableError, ScanResult

# Bytes per INSTREAM chunk. clamd's own client (clamdscan) streams in chunks of this order.
CHUNK_BYTES = 64 * 1024
TERMINATOR = b"\0"
END_OF_STREAM = struct.pack(">I", 0)
# Longest reply we read; a real one is a signature name and a few words.
MAX_REPLY_BYTES = 4096

_STREAM_PREFIX = "stream: "
_FOUND = " FOUND"


class ClamAVScanner:
    """`VirusScanner` backed by clamd. One TCP connection per call; safe to share."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        timeout_s: float,
        max_bytes: int,
        chunk_bytes: int = CHUNK_BYTES,
    ) -> None:
        if chunk_bytes < 1:
            raise ValueError("chunk_bytes must be positive")
        self._host = host
        self._port = port
        self._timeout_s = timeout_s
        self._max_bytes = max_bytes
        self._chunk_bytes = chunk_bytes

    async def scan(self, data: bytes, filename: str) -> ScanResult:
        if len(data) > self._max_bytes:
            # Upload limits are never above CLAMAV_MAX_BYTES (the factory checks), so this only
            # guards a caller that skipped its limit. Refuse rather than pass it unscanned.
            raise ScannerUnavailableError(
                f"{len(data)} bytes is more than CLAMAV_MAX_BYTES ({self._max_bytes})"
            )
        reply = await self._call(b"zINSTREAM" + TERMINATOR, data)
        return parse_scan_reply(reply)

    async def ping(self) -> None:
        """Readiness: raises `ScannerUnavailableError` unless clamd answers `PONG`."""
        reply = await self._call(b"zPING" + TERMINATOR, None)
        if reply != "PONG":
            raise ScannerUnavailableError(f"clamd answered PING with {reply!r}")

    async def _call(self, command: bytes, stream: bytes | None) -> str:
        try:
            async with asyncio.timeout(self._timeout_s):
                return await self._exchange(command, stream)
        except TimeoutError as exc:
            raise ScannerUnavailableError(
                f"clamd at {self._host}:{self._port} didn't answer within {self._timeout_s}s"
            ) from exc
        except (OSError, EOFError, asyncio.LimitOverrunError, UnicodeDecodeError) as exc:
            raise ScannerUnavailableError(
                f"clamd at {self._host}:{self._port} failed: {type(exc).__name__}"
            ) from exc

    async def _exchange(self, command: bytes, stream: bytes | None) -> str:
        reader, writer = await asyncio.open_connection(
            self._host, self._port, limit=MAX_REPLY_BYTES
        )
        try:
            writer.write(command)
            if stream is not None:
                try:
                    await self._send_stream(writer, stream)
                except (BrokenPipeError, ConnectionResetError):
                    # clamd stops reading when the stream breaks a limit and says why in its
                    # reply; read it below (a lost reply still ends in ScannerUnavailableError).
                    pass
            else:
                await writer.drain()
            raw = await _read_reply(reader)
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
        return raw.decode("utf-8").strip()

    async def _send_stream(self, writer: asyncio.StreamWriter, data: bytes) -> None:
        view = memoryview(data)
        for start in range(0, len(view), self._chunk_bytes):
            chunk = view[start : start + self._chunk_bytes]
            writer.write(struct.pack(">I", len(chunk)))
            writer.write(chunk)
            await writer.drain()
        writer.write(END_OF_STREAM)
        await writer.drain()


async def _read_reply(reader: asyncio.StreamReader) -> bytes:
    """One NUL-terminated reply record. clamd closes the connection after it; a reply cut short
    by the close is still read (an empty one is an error)."""
    try:
        return (await reader.readuntil(TERMINATOR))[:-1]
    except asyncio.IncompleteReadError as exc:
        if not exc.partial:
            raise
        return exc.partial


def parse_scan_reply(reply: str) -> ScanResult:
    """`stream: OK` → clean; `stream: <signature> FOUND` → infected; anything else (an `ERROR`,
    `INSTREAM size limit exceeded`, an unknown reply) → `ScannerUnavailableError`."""
    if reply.endswith("ERROR") or not reply.startswith(_STREAM_PREFIX):
        raise ScannerUnavailableError(f"clamd answered INSTREAM with {reply!r}")
    verdict = reply.removeprefix(_STREAM_PREFIX)
    if verdict == "OK":
        return ScanResult(clean=True)
    if verdict.endswith(_FOUND):
        signature = verdict.removesuffix(_FOUND).strip()
        if signature:
            return ScanResult(clean=False, signature=signature)
    raise ScannerUnavailableError(f"clamd answered INSTREAM with {reply!r}")
