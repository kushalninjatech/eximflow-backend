"""Talking to Tally Prime's XML/HTTP server on this machine (default http://127.0.0.1:9000).

Tally listens only once its HTTP server is enabled (F1 Help → Settings → Advanced Configuration /
Connectivity; TallyPrime "Integration using XML", Aug 2025). Each request is one HTTP POST with the
XML as the body.

Failures are split by what they mean for an import:
- `TallyUnreachableError`: the request never reached Tally (connection refused, connect timeout); it is
  safe to send again later.
- `TallyInDoubtError`: Tally may have received it but no answer came back (read timeout, connection
  dropped mid-answer, an HTTP error status). For an import that means it might have been recorded;
  the bridge never sends it again by itself.
"""

from __future__ import annotations

import httpx

from eximflow_tally_bridge import __version__

USER_AGENT = f"eximflow-tally-bridge/{__version__}"


class TallyError(Exception):
    """Base for failures talking to Tally. The message is safe to show and log."""


class TallyUnreachableError(TallyError):
    """Not delivered: Tally isn't running, its HTTP server is off, or the port is wrong."""


class TallyInDoubtError(TallyError):
    """Possibly delivered, but no usable answer came back."""


def encode_request(xml: str, encoding: str) -> tuple[bytes, str]:
    """(body, content type). UTF-16 is sent little-endian without a BOM, as Windows writes it.

    TODO(verify): the encoding Tally expects isn't documented; UTF-16LE with `charset=utf-16` is
    what a working MIT-licensed integration sends.
    """
    if encoding == "utf-16":
        return xml.encode("utf-16-le"), "text/xml;charset=utf-16"
    return xml.encode("utf-8"), "text/xml;charset=utf-8"


class TallyClient:
    def __init__(
        self,
        url: str = "http://127.0.0.1:9000",
        *,
        encoding: str = "utf-16",
        timeout_s: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._url = url
        self._encoding = encoding
        self._timeout = httpx.Timeout(timeout_s, connect=min(10.0, timeout_s))
        self._client = client or httpx.AsyncClient(trust_env=False)
        self._owns_client = client is None

    @property
    def url(self) -> str:
        return self._url

    async def post(self, xml: str) -> bytes:
        body, content_type = encode_request(xml, self._encoding)
        try:
            response = await self._client.post(
                self._url,
                content=body,
                headers={"Content-Type": content_type, "User-Agent": USER_AGENT},
                timeout=self._timeout,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise TallyUnreachableError(
                f"Can't reach Tally at {self._url}. Is Tally running with its HTTP server on?"
            ) from exc
        except httpx.TransportError as exc:
            # Read/write timeouts, a dropped connection: the request may have been processed.
            raise TallyInDoubtError(f"Tally didn't answer ({type(exc).__name__}).") from exc
        if response.status_code != 200:
            raise TallyInDoubtError(f"Tally answered HTTP {response.status_code}.")
        return response.content

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
