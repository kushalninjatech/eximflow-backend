"""The EximFlow API, as the bridge sees it (three routes under `/api/v1/bridge/tally`).

Every request carries the bridge key as `Authorization: Bearer eftb_…`; nothing else identifies
the workspace. The key and request/response bodies are never logged: logs carry routes, status
codes, job and item counts only.

- 401/403 → `AuthRejectedError`: the key was revoked, rotated past its overlap or mistyped. The bridge
  stops polling for a long while and says so in its log.
- 429 → `RateLimitedError` (honours `Retry-After`).
- 5xx and network errors → `ApiUnavailableError`; calls that are safe to repeat (register, report) are
  retried here with exponential backoff and jitter.
- other 4xx → `ApiRejectedError` with the problem's `code`, never retried.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import httpx

from eximflow_tally_bridge import __version__
from eximflow_tally_bridge.backoff import Backoff
from eximflow_tally_bridge.config import Secret
from eximflow_tally_bridge.jobs import Lease, parse_lease

log = logging.getLogger("eximflow_tally_bridge.api")

USER_AGENT = f"eximflow-tally-bridge/{__version__}"
PREFIX = "/api/v1/bridge/tally"
DEFAULT_RETRY_AFTER_S = 60.0

type Sleep = Callable[[float], Awaitable[None]]


class ApiError(Exception):
    """A call to EximFlow failed; the message is safe to log."""


class AuthRejectedError(ApiError):
    pass


class RateLimitedError(ApiError):
    def __init__(self, message: str, retry_after_s: float) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class ApiUnavailableError(ApiError):
    pass


class ApiRejectedError(ApiError):
    def __init__(self, message: str, status: int, code: str | None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class EximFlowApi:
    def __init__(
        self,
        api_url: str,
        api_key: Secret,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_s: float = 30.0,
        max_backoff_s: float = 900.0,
        max_attempts: int = 5,
        sleep: Sleep = asyncio.sleep,
        backoff: Backoff | None = None,
    ) -> None:
        self._base = api_url.rstrip("/") + PREFIX
        self._key = api_key
        self._client = client or httpx.AsyncClient(timeout=timeout_s)
        self._owns_client = client is None
        self._timeout = timeout_s
        self._max_attempts = max(1, max_attempts)
        self._max_backoff_s = max_backoff_s
        self._sleep = sleep
        self._backoff = backoff

    async def register(
        self,
        *,
        machine_name: str,
        tally_version: str | None,
        companies: Sequence[str],
    ) -> dict[str, Any]:
        body = {
            "machine_name": machine_name,
            "bridge_version": __version__,
            "tally_version": tally_version,
            "companies": list(companies),
        }
        return await self._call("POST", "/register", json=body, retry=True)

    async def lease(self, limit: int) -> Lease:
        """Lease work. Not retried here: the run loop backs off and polls again."""
        data = await self._call("GET", "/jobs", params={"limit": str(limit)}, retry=False)
        return parse_lease(data)

    async def report(self, job_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """Post a job's outcomes. Safe to repeat: the same result posted twice answers the same."""
        return await self._call("POST", f"/jobs/{job_id}/result", json=dict(body), retry=True)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # ------------------------------------------------------------ transport

    async def _call(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        retry: bool,
    ) -> dict[str, Any]:
        route = "/jobs/{id}/result" if path.endswith("/result") else path
        backoff = self._backoff or Backoff(base_s=2.0, cap_s=self._max_backoff_s)
        attempts = self._max_attempts if retry else 1
        for attempt in range(1, attempts + 1):
            try:
                return await self._once(method, path, json=json, params=params, route=route)
            except RateLimitedError as exc:
                if attempt == attempts:
                    raise
                delay = min(exc.retry_after_s, self._max_backoff_s)
            except ApiUnavailableError:
                if attempt == attempts:
                    raise
                delay = backoff.next_delay()
            log.info("api_retry route=%s attempt=%d delay_s=%.1f", route, attempt, delay)
            await self._sleep(delay)
        raise ApiUnavailableError(
            "EximFlow didn't answer."
        )  # pragma: no cover - loop always returns

    async def _once(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None,
        params: dict[str, str] | None,
        route: str,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._key.reveal()}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }
        try:
            response = await self._client.request(
                method,
                self._base + path,
                json=json,
                params=params,
                headers=headers,
                timeout=self._timeout,
            )
        except httpx.TransportError as exc:
            log.warning("api_unreachable route=%s error=%s", route, type(exc).__name__)
            raise ApiUnavailableError(f"Can't reach EximFlow ({type(exc).__name__}).") from None
        status = response.status_code
        log.debug("api_call route=%s status=%d", route, status)
        if status in (401, 403):
            log.error(
                "api_key_rejected status=%d: the bridge key was revoked, rotated or mistyped. "
                "Create or copy a key in EximFlow (Integrations → Tally).",
                status,
            )
            raise AuthRejectedError("EximFlow refused the bridge key (revoked or invalid).")
        if status == 429:
            retry_after = _retry_after(response.headers.get("Retry-After"))
            log.warning("api_rate_limited route=%s retry_after_s=%.0f", route, retry_after)
            raise RateLimitedError("Too many requests to EximFlow.", retry_after)
        if status >= 500:
            log.warning("api_unavailable route=%s status=%d", route, status)
            raise ApiUnavailableError(f"EximFlow answered HTTP {status}.")
        if status >= 400:
            code = _problem_code(response)
            log.warning("api_rejected route=%s status=%d code=%s", route, status, code)
            raise ApiRejectedError(f"EximFlow refused the request (HTTP {status}).", status, code)
        if not response.content:
            return {}
        try:
            data = response.json()
        except ValueError:
            raise ApiUnavailableError("EximFlow sent an answer that isn't JSON.") from None
        if not isinstance(data, dict):
            raise ApiUnavailableError("EximFlow sent an unexpected answer.")
        return data


def _retry_after(value: str | None) -> float:
    try:
        seconds = float(value) if value is not None else DEFAULT_RETRY_AFTER_S
    except ValueError:
        return DEFAULT_RETRY_AFTER_S
    return seconds if 0 <= seconds <= 86_400 else DEFAULT_RETRY_AFTER_S


def _problem_code(response: httpx.Response) -> str | None:
    """`code` or `details.code` of an RFC 9457 problem, for the log (never the body itself)."""
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    code = data.get("code")
    details = data.get("details")
    if code is None and isinstance(details, dict):
        code = details.get("code")
    return str(code)[:60] if code is not None else None
