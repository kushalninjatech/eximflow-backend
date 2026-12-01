"""Smart inbox / AI analysis endpoints without a database: services replaced via overrides."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import (
    get_current_user,
    get_inbox_ai_service,
    get_requirement_analysis_service,
)
from app.core.constants import Role
from app.core.exceptions import ConflictError, UpstreamUnavailableError
from app.core.intake_constants import RequirementAnalysisStatus
from app.core.integration_constants import LinkStatus
from app.core.permissions import permissions_for
from app.schemas.auth import CurrentUser
from app.schemas.intake import RequirementAnalysisRead, ThreadAnalysis

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def user(role: Role) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="someone@example.test",
        permissions=permissions_for(role),
    )


def analysis(requirement_id: uuid.UUID) -> RequirementAnalysisRead:
    return RequirementAnalysisRead(
        requirement_id=requirement_id,
        status=RequirementAnalysisStatus.COMPLETED,
        reason=None,
        runs=1,
        analysed_at=NOW,
        fields={},
        gaps=["packing"],
        gap_labels=["the packing you prefer"],
        product_matches=[],
        required_documents=[],
        compliance_notes=[],
        credit=None,
        term_deviations=[],
        clarifying_question=None,
        clarifying_approval_id=None,
        quotation_id=None,
        quotation_approval_id=None,
        notes=[],
        model="m",
        prompt_version="v1",
    )


class Fake:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.error: Exception | None = None

    async def analysis(self, thread_id: uuid.UUID) -> ThreadAnalysis:
        self.calls.append(("analysis", thread_id))
        return ThreadAnalysis(
            thread_id=thread_id,
            summary="s",
            held=False,
            hold_reason=None,
            risk_flags=[],
            link_status=LinkStatus.NEEDS_LINKING,
            party_id=None,
            shipment_id=None,
            order_id=None,
            latest=None,
            messages=[],
            commitments=[],
        )

    async def reply_draft(self, thread_id: uuid.UUID, instruction: str) -> Any:
        self.calls.append(("reply_draft", instruction))
        if self.error:
            raise self.error
        raise ConflictError("x")

    async def analyse(self, ctx: Any, requirement_id: uuid.UUID) -> RequirementAnalysisRead:
        self.calls.append(("analyse", requirement_id))
        return analysis(requirement_id)

    async def get(self, ctx: Any, requirement_id: uuid.UUID) -> RequirementAnalysisRead:
        self.calls.append(("get", requirement_id))
        return analysis(requirement_id)


@pytest.fixture
def fake(app: FastAPI) -> Fake:
    service = Fake()
    app.dependency_overrides[get_current_user] = lambda: user(Role.OPS)
    app.dependency_overrides[get_inbox_ai_service] = lambda: service
    app.dependency_overrides[get_requirement_analysis_service] = lambda: service
    return service


async def test_thread_analysis(client: httpx.AsyncClient, fake: Fake) -> None:
    tid = uuid.uuid4()
    r = await client.get(f"/api/v1/inbox/threads/{tid}/analysis")
    assert r.status_code == 200
    assert r.json()["thread_id"] == str(tid)
    assert fake.calls == [("analysis", tid)]


@pytest.mark.parametrize(
    ("error", "status"),
    [(ConflictError("held"), 409), (UpstreamUnavailableError("busy"), 503)],
)
async def test_reply_draft_errors(
    client: httpx.AsyncClient, fake: Fake, error: Exception, status: int
) -> None:
    fake.error = error
    r = await client.post(
        f"/api/v1/inbox/threads/{uuid.uuid4()}/draft-reply", json={"instruction": "  Thank them "}
    )
    assert r.status_code == status
    assert fake.calls == [("reply_draft", "Thank them")]


@pytest.mark.parametrize(
    "body", [{}, {"instruction": ""}, {"instruction": "x" * 1001}, {"instruction": "x", "to": "a"}]
)
async def test_reply_draft_validation(
    client: httpx.AsyncClient, fake: Fake, body: dict[str, Any]
) -> None:
    r = await client.post(f"/api/v1/inbox/threads/{uuid.uuid4()}/draft-reply", json=body)
    assert r.status_code == 422
    assert fake.calls == []


async def test_requirement_analysis_endpoints(client: httpx.AsyncClient, fake: Fake) -> None:
    rid = uuid.uuid4()
    r = await client.post(f"/api/v1/orders/requirements/{rid}/analyse")
    assert r.status_code == 200
    assert r.json()["gap_labels"] == ["the packing you prefer"]
    r = await client.get(f"/api/v1/orders/requirements/{rid}/analysis")
    assert r.status_code == 200
    assert [c[0] for c in fake.calls] == ["analyse", "get"]


async def test_viewers_read_but_do_not_write(
    app: FastAPI, client: httpx.AsyncClient, fake: Fake
) -> None:
    app.dependency_overrides[get_current_user] = lambda: user(Role.VIEWER)
    rid, tid = uuid.uuid4(), uuid.uuid4()
    assert (await client.get(f"/api/v1/orders/requirements/{rid}/analysis")).status_code == 200
    assert (await client.get(f"/api/v1/inbox/threads/{tid}/analysis")).status_code == 200
    assert (await client.post(f"/api/v1/orders/requirements/{rid}/analyse")).status_code == 403
    r = await client.post(f"/api/v1/inbox/threads/{tid}/draft-reply", json={"instruction": "x"})
    assert r.status_code == 403
