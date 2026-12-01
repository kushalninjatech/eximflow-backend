"""Document reading endpoints with stubbed services: permissions, status codes, If-Match/ETag and
path validation. The real flow runs in tests/integration/extraction."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_check_workflow_service, get_current_user, get_extraction_service
from app.core.constants import Role
from app.core.exceptions import NotFoundError
from app.core.permissions import permissions_for
from app.core.rules_constants import CheckRunTrigger
from app.core.tenancy import TenantContext
from app.schemas.auth import CurrentUser
from app.schemas.check import CheckRunRead
from app.schemas.extraction import (
    CalibrationRequest,
    CalibrationResult,
    CheckWorkflowRead,
    ExtractionRunRead,
    ThresholdRead,
    ThresholdSet,
)

NOW = datetime(2026, 12, 1, tzinfo=UTC)
DOC = uuid.uuid4()


def run_read() -> ExtractionRunRead:
    return ExtractionRunRead(
        id=uuid.uuid4(),
        document_id=DOC,
        status="queued",  # type: ignore[arg-type]
        trigger="manual",  # type: ignore[arg-type]
        document_type_code=None,
        type_method=None,
        type_confidence=None,
        text_mode=None,
        current_step=None,
        fields_written=0,
        auto_accepted=0,
        needs_review=0,
        cost_usd=Decimal(0),
        ai_run_ids=[],
        attempts=0,
        reason=None,
        error=None,
        started_at=None,
        finished_at=None,
        created_at=NOW,
    )


def threshold(version: int = 1) -> ThresholdRead:
    return ThresholdRead(
        id=uuid.uuid4(),
        field_key="goods.hs_code",
        threshold=Decimal("0.97"),
        method="manual",  # type: ignore[arg-type]
        calibrated_precision=None,
        coverage=None,
        support=None,
        calibrated_at=None,
        note=None,
        version=version,
        updated_at=NOW,
    )


class StubExtraction:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.missing = False

    async def request(self, document_id: uuid.UUID) -> ExtractionRunRead:
        self.calls.append(("request", document_id))
        return run_read()

    async def latest(self, document_id: uuid.UUID) -> ExtractionRunRead:
        if self.missing:
            raise NotFoundError("This document hasn't been read yet.")
        return run_read()

    async def list_thresholds(self) -> list[ThresholdRead]:
        return [threshold()]

    async def set_threshold(
        self, key: str, body: ThresholdSet, *, expected_version: int | None
    ) -> ThresholdRead:
        self.calls.append(("set", (key, body.threshold, expected_version)))
        return threshold(4)

    async def delete_threshold(self, key: str) -> None:
        self.calls.append(("delete", key))

    async def calibrate(self, body: CalibrationRequest) -> CalibrationResult:
        self.calls.append(("calibrate", body))
        return CalibrationResult(applied=[], skipped={"goods.hs_code": "target_not_reached"})


class StubCheck:
    def __init__(self) -> None:
        self.calls: list[tuple[TenantContext, uuid.UUID, CheckRunTrigger]] = []

    async def run(
        self, ctx: TenantContext, shipment_id: uuid.UUID, *, trigger: CheckRunTrigger
    ) -> CheckWorkflowRead:
        self.calls.append((ctx, shipment_id, trigger))
        return CheckWorkflowRead(
            shipment_id=shipment_id,
            check_run=CheckRunRead(
                id=uuid.uuid4(),
                shipment_id=shipment_id,
                lc_id=None,
                trigger=trigger,
                as_of=NOW.date(),
                started_at=NOW,
                finished_at=NOW,
                rules_source="starter",
                rules_evaluated=30,
                blocking_count=0,
                warning_count=0,
                info_count=0,
                discrepancies=[],
            ),
            ai_reviews=[],
            corrections=[],
            ai_run_ids=[],
            cost_usd=Decimal(0),
        )


@pytest.fixture
def role() -> Role:
    return Role.ADMIN


@pytest.fixture
def stubs(app: FastAPI, role: Role) -> tuple[StubExtraction, StubCheck]:
    extraction, check = StubExtraction(), StubCheck()
    user = CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=role,
        email="admin@example.test",
        permissions=permissions_for(role),
    )
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_extraction_service] = lambda: extraction
    app.dependency_overrides[get_check_workflow_service] = lambda: check
    return extraction, check


async def test_endpoints_need_a_token(client: httpx.AsyncClient) -> None:
    assert (await client.post(f"/api/v1/documents/{DOC}/extract")).status_code == 401
    assert (await client.get("/api/v1/extraction/thresholds")).status_code == 401


async def test_extract_is_accepted(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    r = await client.post(f"/api/v1/documents/{DOC}/extract")
    assert r.status_code == 202
    assert r.json()["status"] == "queued"
    assert stubs[0].calls == [("request", DOC)]


async def test_extraction_status_and_404(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    r = await client.get(f"/api/v1/documents/{DOC}/extraction")
    assert r.status_code == 200
    assert r.json()["fields"] == []
    stubs[0].missing = True
    r = await client.get(f"/api/v1/documents/{DOC}/extraction")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")


@pytest.mark.parametrize("role", [Role.VIEWER])
async def test_viewers_can_read_status_but_not_rerun(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    assert (await client.get(f"/api/v1/documents/{DOC}/extraction")).status_code == 200
    assert (await client.post(f"/api/v1/documents/{DOC}/extract")).status_code == 403
    assert (await client.post(f"/api/v1/shipments/{uuid.uuid4()}/ai-check")).status_code == 403


@pytest.mark.parametrize("role", [Role.OPS, Role.FINANCE, Role.VIEWER])
async def test_only_admins_manage_thresholds(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    assert (await client.get("/api/v1/extraction/thresholds")).status_code == 403
    r = await client.put("/api/v1/extraction/thresholds/goods.hs_code", json={"threshold": "0.9"})
    assert r.status_code == 403


async def test_set_threshold_passes_if_match_and_returns_an_etag(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    r = await client.put(
        "/api/v1/extraction/thresholds/goods.hs_code",
        json={"threshold": "0.97"},
        headers={"If-Match": 'W/"3"'},
    )
    assert r.status_code == 200
    assert r.headers["ETag"] == 'W/"4"'
    assert stubs[0].calls[-1] == ("set", ("goods.hs_code", Decimal("0.97"), 3))
    r = await client.put("/api/v1/extraction/thresholds/goods.hs_code", json={"threshold": "0.97"})
    assert stubs[0].calls[-1][1][2] is None


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("goods.hs_code", {"threshold": "0.3"}),  # below the floor: would accept guesses
        ("goods.hs_code", {"threshold": "1.5"}),
        ("goods.hs_code", {"threshold": "0.9", "extra": 1}),
        ("Not A Key", {"threshold": "0.9"}),
    ],
)
async def test_threshold_validation(
    client: httpx.AsyncClient,
    stubs: tuple[StubExtraction, StubCheck],
    path: str,
    body: dict[str, Any],
) -> None:
    r = await client.put(f"/api/v1/extraction/thresholds/{path}", json=body)
    assert r.status_code == 422


async def test_bad_if_match_is_412(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    r = await client.put(
        "/api/v1/extraction/thresholds/goods.hs_code",
        json={"threshold": "0.97"},
        headers={"If-Match": "garbage"},
    )
    assert r.status_code == 412


async def test_list_delete_and_calibrate(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    assert len((await client.get("/api/v1/extraction/thresholds")).json()) == 1
    assert (await client.delete("/api/v1/extraction/thresholds/goods.hs_code")).status_code == 204
    r = await client.post(
        "/api/v1/extraction/thresholds/calibrate",
        json={"examples": {"goods.hs_code": [{"score": 0.9, "correct": True}]}, "min_support": 10},
    )
    assert r.status_code == 200
    assert r.json()["skipped"] == {"goods.hs_code": "target_not_reached"}
    bad = await client.post("/api/v1/extraction/thresholds/calibrate", json={"examples": {}})
    assert bad.status_code == 422


@pytest.mark.parametrize("role", [Role.OPS])
async def test_run_check_now(
    client: httpx.AsyncClient, stubs: tuple[StubExtraction, StubCheck]
) -> None:
    shipment = uuid.uuid4()
    r = await client.post(f"/api/v1/shipments/{shipment}/ai-check")
    assert r.status_code == 200
    ctx, sid, trigger = stubs[1].calls[0]
    assert sid == shipment
    assert trigger is CheckRunTrigger.MANUAL
    assert ctx.actor_id is not None
