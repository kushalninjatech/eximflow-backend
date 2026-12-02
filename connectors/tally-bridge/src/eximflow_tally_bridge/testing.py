"""A fake Tally Prime XML server for tests (this package's and EximFlow's end-to-end tests).

A real HTTP server on 127.0.0.1 (a free port) in a background thread, so the bridge talks real HTTP
to it. It records every request (decoded) and answers from a FIFO script of responses, falling back
to a responder function (by default: `CREATED 1` for imports, an empty collection for exports).

    with FakeTallyServer() as tally:
        tally.enqueue(line_error_response("Ledger 'Export Sales' does not exist!"))
        ...  # point the bridge at tally.url
        assert "VOUCHER" in tally.requests[0]

Answers are encoded like Tally's (UTF-16LE without a BOM by default).
"""

from __future__ import annotations

import itertools
import threading
from collections import deque
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Self

from eximflow_tally_bridge.xml_parse import decode

type Reply = str | bytes | int
type Responder = Callable[[str], Reply]

# Voucher ids the default responder hands out, unique across fake servers in one process.
_voucher_ids = itertools.count(1001)


def import_response(
    *,
    created: int = 1,
    altered: int = 0,
    cancelled: int = 0,
    errors: int = 0,
    last_vch_id: int | str = 0,
) -> str:
    """The documented `<RESPONSE>` answer to an Import Data request."""
    return (
        "<RESPONSE>"
        f"<CREATED>{created}</CREATED><ALTERED>{altered}</ALTERED><DELETED>0</DELETED>"
        f"<LASTVCHID>{last_vch_id}</LASTVCHID><LASTMID>0</LASTMID><COMBINED>0</COMBINED>"
        f"<IGNORED>0</IGNORED><ERRORS>{errors}</ERRORS><CANCELLED>{cancelled}</CANCELLED>"
        "</RESPONSE>"
    )


def line_error_response(*errors: str) -> str:
    """The documented failure shape (STATUS 0, LINEERROR, ERRORS n)."""
    lines = "".join(f"<LINEERROR>{_escape(e)}</LINEERROR>" for e in errors)
    return (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER><BODY><DATA>"
        f"{lines}<CREATED>0</CREATED><ALTERED>0</ALTERED><DELETED>0</DELETED>"
        "<LASTVCHID>0</LASTVCHID><LASTMID>0</LASTMID><COMBINED>0</COMBINED><IGNORED>0</IGNORED>"
        f"<ERRORS>{len(errors)}</ERRORS><CANCELLED>0</CANCELLED><DESC></DESC>"
        "</DATA></BODY></ENVELOPE>"
    )


def collection_response(tag: str, names: Iterable[tuple[str, str | None]]) -> str:
    """A collection export answer: `<TAG NAME="…"><PARENT>…</PARENT></TAG>` under COLLECTION.
    TODO(verify): the exact shape against a real TallyPrime export."""
    objects = "".join(
        f'<{tag} NAME="{_escape(name, quote=True)}">'
        + (f'<PARENT TYPE="String">{_escape(parent)}</PARENT>' if parent else "")
        + f"</{tag}>"
        for name, parent in names
    )
    return f"<ENVELOPE><BODY><DATA><COLLECTION>{objects}</COLLECTION></DATA></BODY></ENVELOPE>"


def _escape(text: str, *, quote: bool = False) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace('"', "&quot;") if quote else text


def default_responder(request: str) -> Reply:
    """Imports succeed with a new voucher id each time; exports return an empty collection."""
    if "<TALLYREQUEST>Export</TALLYREQUEST>" in request:
        return collection_response("LEDGER", [])
    if 'ACTION="Cancel"' in request:
        return import_response(created=0, cancelled=1)
    if 'ACTION="Alter"' in request:
        return import_response(created=0, altered=1)
    return import_response(created=1, last_vch_id=next(_voucher_ids))


class FakeTallyServer:
    def __init__(
        self,
        *,
        responder: Responder = default_responder,
        encoding: str = "utf-16",
        host: str = "127.0.0.1",
    ) -> None:
        self._responder = responder
        self._encoding = encoding
        self._host = host
        self._script: deque[Reply] = deque()
        self._lock = threading.Lock()
        self._requests: list[str] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ lifecycle

    def start(self) -> Self:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                request = decode(self.rfile.read(length), strip=False)
                reply = fake._reply(request)
                if isinstance(reply, int):
                    self.send_response(reply)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = reply if isinstance(reply, bytes) else fake._encode(reply)
                self.send_response(200)
                self.send_header("Content-Type", "text/xml")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return  # keep test output quiet

        self._server = ThreadingHTTPServer((self._host, 0), Handler)
        self._server.daemon_threads = True
        server = self._server
        self._thread = threading.Thread(
            target=lambda: server.serve_forever(poll_interval=0.05), daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

    # ------------------------------------------------------------ script and records

    @property
    def url(self) -> str:
        if self._server is None:
            raise RuntimeError("the fake Tally server is not running")
        host, port = self._server.server_address[:2]
        return f"http://{host!s}:{port}"

    @property
    def requests(self) -> list[str]:
        with self._lock:
            return list(self._requests)

    def enqueue(self, *replies: Reply) -> None:
        """Answer the next requests with these (a str/bytes body, or an HTTP status code)."""
        with self._lock:
            self._script.extend(replies)

    def set_responder(self, responder: Responder) -> None:
        with self._lock:
            self._responder = responder

    def clear(self) -> None:
        with self._lock:
            self._requests.clear()
            self._script.clear()

    def _reply(self, request: str) -> Reply:
        with self._lock:
            self._requests.append(request)
            if self._script:
                return self._script.popleft()
            responder = self._responder
        return responder(request)

    def _encode(self, text: str) -> bytes:
        return text.encode("utf-16-le" if self._encoding == "utf-16" else "utf-8")
