"""Downloading list files (mocked transport, no network), the fake source and the factory."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from app.clients.screening_lists.base import ListEntry, ListName, ScreeningListError
from app.clients.screening_lists.eu_fsf import EuFinancialSanctionsFiles
from app.clients.screening_lists.factory import build_screening_list_sources
from app.clients.screening_lists.fake import FakeScreeningListSource
from app.clients.screening_lists.http import USER_AGENT, ListDownloadRefusedError, download
from app.core.config import Settings
from app.core.constants import AppEnv
from app.core.exceptions import ConfigError
from app.core.screening_constants import ListEntityType, ScreeningListCode

URL = "https://lists.example.invalid/list.xml"


def _transport(
    handler: httpx.MockTransport | None = None, **response: object
) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.headers["user-agent"] == USER_AGENT
        return httpx.Response(**response)  # type: ignore[arg-type]

    return handler or httpx.MockTransport(handle)


async def test_download_returns_bytes_and_http_metadata() -> None:
    transport = _transport(
        status_code=200,
        content=b"<x/>",
        headers={"ETag": '"abc"', "Last-Modified": "Tue, 01 Dec 2026 06:40:11 GMT"},
    )
    got = await download(URL, timeout_s=5, max_bytes=100, transport=transport)
    assert got.content == b"<x/>"
    assert got.url == URL
    assert got.etag == '"abc"'
    assert got.last_modified == datetime(2026, 12, 1, 6, 40, 11, tzinfo=UTC)


async def test_download_follows_redirects_and_keeps_the_public_url() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "lists.example.invalid":
            return httpx.Response(302, headers={"Location": "https://blob.example.invalid/x?sig=1"})
        return httpx.Response(200, content=b"ok")

    got = await download(URL, timeout_s=5, max_bytes=100, transport=httpx.MockTransport(handle))
    assert got.content == b"ok"
    assert got.url == URL  # never the signed link


async def test_download_sends_params_but_shows_the_display_url() -> None:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=b"ok")

    got = await download(
        URL,
        params={"token": "secret-token"},
        display_url=URL,
        timeout_s=5,
        max_bytes=100,
        transport=httpx.MockTransport(handle),
    )
    assert seen == [f"{URL}?token=secret-token"]
    assert "secret" not in got.url


@pytest.mark.parametrize(("status", "retryable"), [(503, True), (429, True), (404, False)])
async def test_download_errors(status: int, retryable: bool) -> None:
    with pytest.raises(ScreeningListError) as caught:
        await download(URL, timeout_s=5, max_bytes=100, transport=_transport(status_code=status))
    assert caught.value.retryable is retryable
    assert "secret" not in str(caught.value)


async def test_download_refuses_a_file_over_the_cap() -> None:
    transport = _transport(status_code=200, content=b"x" * 101)
    with pytest.raises(ListDownloadRefusedError):
        await download(URL, timeout_s=5, max_bytes=100, transport=transport)


async def test_download_network_error_is_retryable() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(ScreeningListError) as caught:
        await download(URL, timeout_s=5, max_bytes=100, transport=httpx.MockTransport(handle))
    assert caught.value.retryable


async def test_fake_source_round_trips_its_entries() -> None:
    entries = [
        ListEntry(
            source_ref="X-1",
            entity_type=ListEntityType.ENTITY,
            names=(ListName("Kolvex Orvanto"),),
            programmes=("P",),
        )
    ]
    fake = FakeScreeningListSource(entries, version_label="v7")
    snapshot = fake.parse(await fake.fetch())
    assert fake.fetches == 1
    assert snapshot.version_label == "v7"
    assert snapshot.entries == tuple(entries)
    assert snapshot.list_code is ScreeningListCode.FAKE


def _settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg, arg-type]


def test_factory_builds_the_configured_lists() -> None:
    settings = _settings(
        app_env=AppEnv.TEST,
        screening_lists="us_csl, UK_SL,un_sc,eu_fsf,ca_sema,au_dfat,ch_seco,fake",
        screening_eu_fsf_token=SecretStr("tok"),
    )
    sources = build_screening_list_sources(settings)
    assert set(sources) == set(ScreeningListCode)
    assert isinstance(sources[ScreeningListCode.EU_FSF], EuFinancialSanctionsFiles)


def test_factory_default_leaves_un_and_seco_off_and_skips_eu_without_token() -> None:
    sources = build_screening_list_sources(_settings(app_env=AppEnv.TEST))
    assert set(sources) == {
        ScreeningListCode.US_CSL,
        ScreeningListCode.UK_SL,
        ScreeningListCode.CA_SEMA,
        ScreeningListCode.AU_DFAT,
    }


def test_factory_refuses_unknown_lists() -> None:
    with pytest.raises(ConfigError):
        build_screening_list_sources(_settings(app_env=AppEnv.TEST, screening_lists="ofac_xyz"))


def test_factory_refuses_the_fake_list_in_production() -> None:
    settings = _settings(app_env=AppEnv.TEST, screening_lists="fake")
    prod = settings.model_copy(update={"app_env": AppEnv.PRODUCTION})
    with pytest.raises(ConfigError):
        build_screening_list_sources(prod)
