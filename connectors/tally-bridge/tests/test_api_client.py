from __future__ import annotations

import json
import logging

import httpx
import pytest

from bridge_support import TOKEN, contract
from eximflow_tally_bridge import __version__
from eximflow_tally_bridge.api import (
    ApiRejectedError,
    ApiUnavailableError,
    AuthRejectedError,
    EximFlowApi,
    RateLimitedError,
)
from eximflow_tally_bridge.backoff import Backoff
from eximflow_tally_bridge.config import Secret


class Recorder:
    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def make_api(recorder: Recorder, sleeps: list[float], *, max_attempts: int = 5) -> EximFlowApi:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(recorder))
    return EximFlowApi(
        "https://app.eximflow.example/",
        Secret(TOKEN),
        client=client,
        sleep=sleep,
        backoff=Backoff(base_s=2, cap_s=60, rand=lambda: 0.5),
        max_attempts=max_attempts,
    )


def ok(body: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body)


async def test_register_sends_who_we_are() -> None:
    recorder, sleeps = Recorder(ok({"bridge_id": "b-1"})), []
    api = make_api(recorder, sleeps)
    answer = await api.register(
        machine_name="SYNTHETIC-PC", tally_version=None, companies=["Synthetic Co"]
    )
    assert answer == {"bridge_id": "b-1"}
    (request,) = recorder.requests
    assert request.method == "POST"
    assert str(request.url) == "https://app.eximflow.example/api/v1/bridge/tally/register"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["User-Agent"] == f"eximflow-tally-bridge/{__version__}"
    assert json.loads(request.content) == {
        "machine_name": "SYNTHETIC-PC",
        "bridge_version": __version__,
        "tally_version": None,
        "companies": ["Synthetic Co"],
    }


async def test_lease_parses_the_contract() -> None:
    recorder, sleeps = Recorder(ok(contract("lease_sales.json"))), []
    lease = await make_api(recorder, sleeps).lease(10)
    assert len(lease.jobs) == 1
    assert len(lease.jobs[0].items) == 2
    (request,) = recorder.requests
    assert request.method == "GET"
    assert request.url.path == "/api/v1/bridge/tally/jobs"
    assert request.url.params["limit"] == "10"


async def test_report_posts_the_outcomes() -> None:
    recorder, sleeps = Recorder(ok({"status": "completed"})), []
    body = {"items": [{"id": "i-1", "outcome": "created"}]}
    assert await make_api(recorder, sleeps).report("job-1", body) == {"status": "completed"}
    (request,) = recorder.requests
    assert request.url.path == "/api/v1/bridge/tally/jobs/job-1/result"
    assert json.loads(request.content) == body


async def test_server_errors_are_retried_with_backoff() -> None:
    recorder = Recorder(httpx.Response(503), httpx.ConnectError("x"), ok({"status": "completed"}))
    sleeps: list[float] = []
    assert await make_api(recorder, sleeps).report("job-1", {"items": []}) == {
        "status": "completed"
    }
    assert len(recorder.requests) == 3
    assert sleeps == [1.5, 3.0]  # equal jitter with rand=0.5: 2 -> 1.5, 4 -> 3.0


async def test_server_errors_give_up_after_max_attempts() -> None:
    recorder, sleeps = Recorder(httpx.Response(500)), []
    with pytest.raises(ApiUnavailableError, match="HTTP 500"):
        await make_api(recorder, sleeps, max_attempts=3).report("job-1", {"items": []})
    assert len(recorder.requests) == 3
    assert len(sleeps) == 2


async def test_lease_is_not_retried_here() -> None:
    recorder, sleeps = Recorder(httpx.Response(502)), []
    with pytest.raises(ApiUnavailableError):
        await make_api(recorder, sleeps).lease(5)
    assert len(recorder.requests) == 1
    assert sleeps == []


async def test_rate_limit_honours_retry_after() -> None:
    recorder = Recorder(httpx.Response(429, headers={"Retry-After": "7"}), ok({}))
    sleeps: list[float] = []
    await make_api(recorder, sleeps).register(machine_name="M", tally_version=None, companies=[])
    assert sleeps == [7.0]


async def test_rate_limit_on_lease_is_raised_with_the_wait() -> None:
    recorder, sleeps = Recorder(httpx.Response(429, headers={"Retry-After": "soon"})), []
    with pytest.raises(RateLimitedError) as err:
        await make_api(recorder, sleeps).lease(5)
    assert err.value.retry_after_s == 60


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refused_key_stops_without_retry(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    recorder, sleeps = Recorder(httpx.Response(status)), []
    caplog.set_level(logging.DEBUG)
    with pytest.raises(AuthRejectedError):
        await make_api(recorder, sleeps).report("job-1", {"items": []})
    assert len(recorder.requests) == 1
    assert sleeps == []
    assert "revoked" in caplog.text


async def test_other_client_errors_carry_the_problem_code() -> None:
    problem = {"title": "Conflict", "details": {"code": "job_already_reported"}}
    recorder, sleeps = Recorder(httpx.Response(409, json=problem)), []
    with pytest.raises(ApiRejectedError) as err:
        await make_api(recorder, sleeps).report("job-1", {"items": []})
    assert (err.value.status, err.value.code) == (409, "job_already_reported")
    recorder = Recorder(httpx.Response(422, json={"code": "unknown_item"}))
    with pytest.raises(ApiRejectedError) as err:
        await make_api(recorder, sleeps).report("job-1", {"items": []})
    assert err.value.code == "unknown_item"
    recorder = Recorder(httpx.Response(400, text="plain"))
    with pytest.raises(ApiRejectedError) as err:
        await make_api(recorder, sleeps).report("job-1", {"items": []})
    assert err.value.code is None


async def test_unexpected_answers() -> None:
    sleeps: list[float] = []
    with pytest.raises(ApiUnavailableError, match="isn't JSON"):
        await make_api(Recorder(httpx.Response(200, text="<html>")), sleeps).lease(1)
    with pytest.raises(ApiUnavailableError, match="unexpected"):
        await make_api(Recorder(ok([1, 2])), sleeps).lease(1)
    assert await make_api(Recorder(httpx.Response(204)), sleeps).report("j", {"items": []}) == {}


async def test_the_key_and_bodies_never_reach_the_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    recorder = Recorder(
        httpx.Response(500),
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(409, json={"code": "x"}),
    )
    with pytest.raises(ApiRejectedError):
        await make_api(recorder, []).report(
            "job-1", {"items": [{"id": "i", "outcome": "rejected", "message": "Rhein Chemie"}]}
        )
    assert TOKEN not in caplog.text
    assert "Synthetic-Secret" not in caplog.text
    assert "Rhein Chemie" not in caplog.text
    assert "/jobs/{id}/result" in caplog.text


async def test_owned_client_is_closed() -> None:
    api = EximFlowApi("https://app.eximflow.example", Secret(TOKEN))
    await api.aclose()
