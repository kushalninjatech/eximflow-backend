"""Downloading a list file over HTTPS (ADR 0234 §1).

Plain GET with redirects followed (the UN list answers with a short-lived signed link; it is never
stored), a size cap, and no credentials except the EU token, which only travels in the URL the
Commission defines and is never logged. 5xx and timeouts are retryable; other 4xx are not.
"""

from __future__ import annotations

from email.utils import parsedate_to_datetime
from typing import Final

import httpx

from app.clients.screening_lists.base import FetchedList, ScreeningListError
from app.core import clock

USER_AGENT: Final = "EximFlow-screening/1.0 (+https://eximflow.online)"


class ListDownloadRefusedError(ScreeningListError):
    retryable = False


async def download(
    url: str,
    *,
    timeout_s: float,
    max_bytes: int,
    params: dict[str, str] | None = None,
    display_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FetchedList:
    """GET `url` and return its bytes; `display_url` is what is stored and logged (no token)."""
    shown = display_url or url
    try:
        async with (
            httpx.AsyncClient(
                timeout=timeout_s,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
                transport=transport,
            ) as client,
            client.stream("GET", url, params=params) as response,
        ):
            if response.status_code >= 500 or response.status_code == 429:
                raise ScreeningListError(f"{shown}: HTTP {response.status_code}")
            if response.status_code >= 400:
                raise ListDownloadRefusedError(f"{shown}: HTTP {response.status_code}")
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise ListDownloadRefusedError(f"{shown}: larger than {max_bytes} bytes")
                chunks.append(chunk)
            last_modified = None
            if header := response.headers.get("last-modified"):
                try:
                    last_modified = parsedate_to_datetime(header)
                except (TypeError, ValueError):
                    last_modified = None
            return FetchedList(
                content=b"".join(chunks),
                url=shown,
                fetched_at=clock.now(),
                etag=response.headers.get("etag"),
                last_modified=last_modified,
            )
    except httpx.HTTPError as exc:
        raise ScreeningListError(f"{shown}: {type(exc).__name__}") from exc
