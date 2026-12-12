"""Spreadsheets become wizard imports in an onboarding batch (#684, ADR 0724). Synthetic data."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

from sqlalchemy import func, select

from app.clients.llm.base import LLMRequest, TextPart
from app.clients.storage.fake import FakeStorage
from app.core.ai_features import AIFeature
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.integration_constants import ImportKind
from app.core.onboarding_constants import FileReason, FileStatus, SourceKind
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.imports import Import, ImportRow
from app.models.party import Party
from app.services.onboarding.handlers import FileJob, HandlerDeps
from app.services.onboarding.readers.spreadsheet import build_spreadsheet_handler
from tests.ai.conftest import Harness, MakeHarness, config, task
from tests.ai.conftest import make_harness as make_harness  # fixture
from tests.ai_switches import StubFeatures
from tests.integration.conftest import Workspace
from tests.integration.imports.helpers import csv_bytes, xlsx_bytes

PARTIES = [
    ["Company name", "Country", "Email", "Credit allowed (days)"],
    ["Rhein Chemie Synthetic GmbH", "Germany", "ap@rhein-chemie.example", "30"],
    ["Gujarat Spice Mills Synthetic", "India", "info@gsm.example", "45"],
]


def _job(ws: Workspace, filename: str, data: bytes) -> FileJob:
    return FileJob(
        ctx=TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM),
        onboarding_import_id=uuid.uuid4(),
        file_id=uuid.uuid4(),
        filename=filename,
        mime_type="application/octet-stream",
        source_kind=SourceKind.SPREADSHEET,
        data=data,
        home_country="IN",
        company_names=(),
        budget_left_usd=Decimal("5.00"),
        uploaded_by=None,
    )


def _deps(
    ws: Workspace, *, router: Any = None, features: StubFeatures | None = None
) -> tuple[HandlerDeps, FakeStorage]:
    storage = FakeStorage()
    deps = HandlerDeps(
        sessions=ws.sessions,
        storage=storage,
        router=router or MagicMock(),
        renderer=MagicMock(),
        ocr=None,
        features=features or StubFeatures(off=[AIFeature.IMPORT_MAPPING]),  # type: ignore[arg-type]
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
    )
    return deps, storage


async def _counts(ws: Workspace) -> tuple[int, int, int]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as db:
        imports = await db.scalar(select(func.count()).select_from(Import))
        rows = await db.scalar(select(func.count()).select_from(ImportRow))
        parties = await db.scalar(select(func.count()).select_from(Party))
    return imports or 0, rows or 0, parties or 0


async def _import(ws: Workspace, import_id: uuid.UUID) -> Import:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as db:
        return (await db.execute(select(Import).where(Import.id == import_id))).scalar_one()


async def test_parties_sheet_becomes_an_import(ws: Workspace) -> None:
    deps, storage = _deps(ws)
    result = await build_spreadsheet_handler(deps)(_job(ws, "customers.xlsx", xlsx_bytes(PARTIES)))

    assert result.status is FileStatus.READ
    assert result.reason is None
    assert result.proposals == ()
    assert result.facts is not None
    assert result.facts.doc_type == "sheet:parties"
    assert result.import_id is not None
    imp = await _import(ws, result.import_id)
    assert imp.kind == ImportKind.PARTIES.value
    assert imp.status == "mapping_proposed"
    assert imp.row_count == 2
    assert imp.headers == PARTIES[0]
    assert imp.created_by is None
    assert await _counts(ws) == (1, 2, 0)  # nothing created in `parties`
    assert any(key.endswith("customers.xlsx") for key in storage.objects)
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as db:
        statuses = (await db.execute(select(ImportRow.status))).scalars().all()
    assert set(statuses) == {"pending"}


async def test_unreadable_and_unclear_sheets(ws: Workspace) -> None:
    handler = build_spreadsheet_handler(_deps(ws)[0])

    broken = await handler(_job(ws, "customers.xlsx", b"not a workbook"))
    assert (broken.status, broken.reason) == (
        FileStatus.NEEDS_MANUAL,
        FileReason.SPREADSHEET_UNREADABLE,
    )
    empty = await handler(_job(ws, "customers.csv", b""))
    assert empty.reason is FileReason.SPREADSHEET_UNREADABLE
    unclear = await handler(_job(ws, "misc.csv", csv_bytes([["Foo", "Bar"], ["x", "y"]])))
    assert (unclear.status, unclear.reason) == (
        FileStatus.NEEDS_MANUAL,
        FileReason.SPREADSHEET_KIND_UNCLEAR,
    )
    tie = await handler(
        _job(
            ws,
            "people.csv",
            csv_bytes([["Contact name", "Company", "Email"], ["A", "B", "c@x.example"]]),
        )
    )
    assert tie.reason is FileReason.SPREADSHEET_KIND_UNCLEAR
    assert broken.import_id is None
    assert unclear.import_id is None
    assert await _counts(ws) == (0, 0, 0)


def _credit_days_model(request: LLMRequest) -> dict[str, Any]:
    text = "\n".join(p.text for m in request.messages for p in m.parts if isinstance(p, TextPart))
    return {
        "columns": [
            {
                "column": int(line.split("]")[0].lstrip("[")),
                "field": "payment_terms_days",
                "confidence": 0.9,
                "ambiguous": False,
                "alternatives": [],
                "reason": "credit days",
            }
            for line in text.splitlines()
            if line.startswith("[") and "credit allowed" in line.lower()
        ]
    }


def _harness(make_harness: MakeHarness) -> Harness:
    h = make_harness(
        config(
            import_column_mapping=task(output_schema="import_column_mapping.v1", max_tokens=4096)
        )
    )
    h.a.default = _credit_days_model
    return h


def _field_of(imp: Import, header: str) -> str | None:
    return next(p["field"] for p in imp.proposal if p["header"] == header)


async def test_column_mapping_switch_respected(ws: Workspace, make_harness: MakeHarness) -> None:
    data = xlsx_bytes(PARTIES)

    off = _harness(make_harness)
    deps, _ = _deps(ws, router=off.router, features=StubFeatures(off=[AIFeature.IMPORT_MAPPING]))
    result = await build_spreadsheet_handler(deps)(_job(ws, "off.xlsx", data))
    assert result.import_id is not None
    assert off.calls() == []  # no model call
    assert _field_of(await _import(ws, result.import_id), "Credit allowed (days)") is None

    on = _harness(make_harness)
    deps, _ = _deps(ws, router=on.router, features=StubFeatures())
    result = await build_spreadsheet_handler(deps)(_job(ws, "on.xlsx", data))
    assert result.status is FileStatus.READ
    assert result.import_id is not None
    assert len(on.calls()) == 1
    imp = await _import(ws, result.import_id)
    assert _field_of(imp, "Credit allowed (days)") == "payment_terms_days"
