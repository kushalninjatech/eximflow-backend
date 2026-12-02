from __future__ import annotations

import socket

import httpx
import pytest

from eximflow_tally_bridge.tally import (
    TallyClient,
    TallyInDoubtError,
    TallyUnreachableError,
    encode_request,
)
from eximflow_tally_bridge.testing import FakeTallyServer, import_response
from eximflow_tally_bridge.xml_parse import decode, parse_import_response

XML = "<ENVELOPE><NAME>Rhein Chemie Köln</NAME></ENVELOPE>"


@pytest.mark.parametrize(
    ("encoding", "codec", "content_type"),
    [
        ("utf-16", "utf-16-le", "text/xml;charset=utf-16"),
        ("utf-8", "utf-8", "text/xml;charset=utf-8"),
    ],
)
async def test_request_encoding(encoding: str, codec: str, content_type: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=import_response().encode(codec))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tally = TallyClient("http://127.0.0.1:9000", encoding=encoding, client=client)
    raw = await tally.post(XML)
    assert parse_import_response(raw).created == 1
    (request,) = seen
    assert request.headers["Content-Type"] == content_type
    assert request.content == XML.encode(codec)
    assert not request.content.startswith(b"\xff\xfe")  # no BOM
    assert request.headers["User-Agent"].startswith("eximflow-tally-bridge/")
    await client.aclose()


def test_encode_request_defaults_to_utf8_for_anything_else() -> None:
    assert encode_request("<A/>", "utf-8") == (b"<A/>", "text/xml;charset=utf-8")


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (httpx.ConnectError("refused"), TallyUnreachableError),
        (httpx.ConnectTimeout("slow"), TallyUnreachableError),
        (httpx.PoolTimeout("busy"), TallyUnreachableError),
        (httpx.ReadTimeout("no answer"), TallyInDoubtError),
        (httpx.WriteTimeout("stuck"), TallyInDoubtError),
        (httpx.RemoteProtocolError("dropped"), TallyInDoubtError),
    ],
)
async def test_transport_failures_are_classified(error: Exception, kind: type[Exception]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(kind):
            await TallyClient(client=client).post(XML)


async def test_an_http_error_status_is_in_doubt() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TallyInDoubtError, match="HTTP 500"):
            await TallyClient(client=client).post(XML)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


async def test_nothing_listening_is_unreachable() -> None:
    tally = TallyClient(f"http://127.0.0.1:{free_port()}", timeout_s=2)
    with pytest.raises(TallyUnreachableError, match="Is Tally running"):
        await tally.post(XML)
    await tally.aclose()


async def test_round_trip_with_the_fake_tally(fake_tally: FakeTallyServer) -> None:
    tally = TallyClient(fake_tally.url, timeout_s=5)
    raw = await tally.post(XML)
    await tally.aclose()
    assert raw[1] == 0  # UTF-16LE without a BOM, as Tally answers
    assert parse_import_response(raw).created == 1
    assert fake_tally.requests == [XML]
    assert decode(XML.encode("utf-16-le")) == XML
