"""Onboarding import tables (#663, ADR 0724): tenant isolation, bank proposals encrypted at rest,
the repositories' atomic statements, and the stub consolidation."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from app.core.constants import ActorType
from app.core.onboarding_constants import (
    FileStatus,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
    SourceKind,
)
from app.core.tenancy import TenantContext
from app.db.field_encryption import PREFIX, is_ciphertext
from app.db.session import tenant_session
from app.models.onboarding_import import (
    OnboardingImport,
    OnboardingImportFile,
    OnboardingProposal,
)
from app.repositories.onboarding_import import onboarding_repositories
from app.services.onboarding.consolidate import consolidate
from app.services.onboarding.handlers import ConsolidationSummary
from tests.integration.conftest import Workspace

BANK_VALUES = {
    "bank_name": "Example Bank",
    "iban": "DE89 3704 0044 0532 0130 00",
    "swift_bic": "EXMPDEFFXXX",
    "currency": "EUR",
}
BANK_EVIDENCE = [
    {"file_id": None, "page": 1, "field": "iban", "quote": "IBAN DE89 3704 0044 0532 0130 00"}
]
PARTY_VALUES = {
    "legal_name": "Northwind Trading GmbH",
    "roles": "customer",
    "country": "DE",
    "tax_id": "DE123456789",
}


def ctx_for(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _batch(ws: Workspace, *, files: int = 1) -> tuple[uuid.UUID, list[uuid.UUID]]:
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        batch = await repos.imports.add(
            OnboardingImport(
                tenant_id=ws.tenant_id,
                name="Old documents",
                home_country="IN",
                budget_usd=Decimal("5.00"),
                created_by=ws.owner_id,
            )
        )
        ids: list[uuid.UUID] = []
        for n in range(files):
            row = await repos.files.add(
                OnboardingImportFile(
                    tenant_id=ws.tenant_id,
                    onboarding_import_id=batch.id,
                    filename=f"invoice-{n}.pdf",
                    mime_type="application/pdf",
                    size_bytes=1024,
                    file_sha256=f"{n:064x}",
                    file_key=f"onboarding/{batch.id}/{n}.pdf",
                    source_kind=SourceKind.PDF,
                )
            )
            ids.append(row.id)
        return batch.id, ids


async def _proposal(
    ws: Workspace,
    batch_id: uuid.UUID,
    *,
    kind: ProposalKind,
    values: dict[str, str],
    evidence: list[dict[str, Any]] | None = None,
    edits: dict[str, str] | None = None,
    status: ProposalStatus = ProposalStatus.RAW,
    file_id: uuid.UUID | None = None,
) -> uuid.UUID:
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        row = OnboardingProposal(
            tenant_id=ws.tenant_id,
            onboarding_import_id=batch_id,
            file_id=file_id,
            kind=kind,
            status=status,
            source=(
                ProposalSource.RULES
                if kind is ProposalKind.COMPANY_BANK_ACCOUNT
                else ProposalSource.AI
            ),
            values=values,
            edits=edits or {},
            evidence=evidence or [],
        )
        await repos.proposals.add_many([row])
        # After the flush the object holds plaintext again (the ORM restores it).
        assert row.values == values
        return row.id


async def _raw(ws: Workspace, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        return list((await s.execute(text(sql), params)).all())


async def test_rls_hides_other_tenant_rows(ws: Workspace, other_ws: Workspace) -> None:
    batch_id, [file_id] = await _batch(ws)
    proposal_id = await _proposal(
        ws, batch_id, kind=ProposalKind.PARTY, values=PARTY_VALUES, file_id=file_id
    )
    async with onboarding_repositories(ctx_for(other_ws), other_ws.sessions) as repos:
        assert await repos.imports.get(batch_id) is None
        assert await repos.files.get(file_id) is None
        assert await repos.proposals.get(proposal_id) is None
        assert (await repos.imports.page(cursor=None, limit=50))[0] == []
        assert (await repos.files.for_batch(batch_id))[0] == []
        assert (await repos.proposals.for_batch(batch_id))[0] == []
        assert await repos.files.claim(file_id) is None
        assert await repos.imports.add_cost(batch_id, Decimal("1")) is None
    for table, row_id in (
        ("onboarding_imports", batch_id),
        ("onboarding_import_files", file_id),
        ("onboarding_proposals", proposal_id),
    ):
        assert await _raw(other_ws, f"SELECT id FROM {table} WHERE id = :i", i=row_id) == []
        updated = await _raw(
            other_ws,
            f"UPDATE {table} SET updated_at = now() WHERE id = :i RETURNING id",
            i=row_id,
        )
        assert updated == [], table
        assert len(await _raw(ws, f"SELECT id FROM {table} WHERE id = :i", i=row_id)) == 1
    # The owner's batch is untouched.
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        batch = await repos.imports.get(batch_id)
        assert batch is not None
        assert batch.cost_usd == 0
        file = await repos.files.get(file_id)
        assert file is not None
        assert file.status == FileStatus.QUEUED


async def test_bank_proposal_values_are_encrypted_at_rest(ws: Workspace) -> None:
    batch_id, _ = await _batch(ws, files=0)
    pid = await _proposal(
        ws,
        batch_id,
        kind=ProposalKind.COMPANY_BANK_ACCOUNT,
        values=BANK_VALUES,
        evidence=BANK_EVIDENCE,
        edits={"label": "EUR account"},
    )
    [row] = await _raw(
        ws,
        "SELECT values #>> '{}', edits #>> '{}', evidence #>> '{}', jsonb_typeof(values)"
        " FROM onboarding_proposals WHERE id = :i",
        i=pid,
    )
    values, edits, evidence, json_type = row
    assert json_type == "string"
    for stored in (values, edits, evidence):
        assert stored.startswith(PREFIX)
        assert is_ciphertext(stored)
        assert "DE89" not in stored
        assert "Example Bank" not in stored
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        loaded = await repos.proposals.get(pid)
        assert loaded is not None
        assert loaded.values == BANK_VALUES
        assert loaded.edits == {"label": "EUR account"}
        assert loaded.evidence == BANK_EVIDENCE
        # An update re-encrypts, and the row still reads back as plaintext.
        loaded.edits = {"label": "EUR collections"}
        await repos.proposals.flush()
        assert loaded.edits == {"label": "EUR collections"}
    [(edits_after,)] = await _raw(
        ws, "SELECT edits #>> '{}' FROM onboarding_proposals WHERE id = :i", i=pid
    )
    assert is_ciphertext(edits_after)
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        page, _ = await repos.proposals.for_batch(
            batch_id, kinds=[ProposalKind.COMPANY_BANK_ACCOUNT]
        )
        assert [p.edits for p in page] == [{"label": "EUR collections"}]


async def test_party_proposal_values_are_plain(ws: Workspace) -> None:
    batch_id, _ = await _batch(ws, files=0)
    evidence = [{"file_id": None, "page": 1, "field": "legal_name", "quote": "Northwind"}]
    pid = await _proposal(
        ws, batch_id, kind=ProposalKind.PARTY, values=PARTY_VALUES, evidence=evidence
    )
    [row] = await _raw(
        ws,
        "SELECT values ->> 'legal_name', jsonb_typeof(values), evidence -> 0 ->> 'quote'"
        " FROM onboarding_proposals WHERE id = :i",
        i=pid,
    )
    assert tuple(row) == ("Northwind Trading GmbH", "object", "Northwind")


async def test_claim_is_once_only(ws: Workspace) -> None:
    _, [file_id] = await _batch(ws)
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        claimed = await repos.files.claim(file_id)
        assert claimed is not None
        assert claimed.status == FileStatus.READING
        assert claimed.attempts == 1
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        assert await repos.files.claim(file_id) is None
        assert await repos.files.claim(uuid.uuid4()) is None
        again = await repos.files.get(file_id)
        assert again is not None
        assert again.attempts == 1
        assert again.status == FileStatus.READING

    # Two workers racing for one queued file: exactly one wins.
    _, [racing] = await _batch(ws)

    async def claim() -> bool:
        async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
            return await repos.files.claim(racing) is not None

    assert sorted(await asyncio.gather(claim(), claim())) == [False, True]


async def test_add_cost_is_atomic(ws: Workspace) -> None:
    batch_id, _ = await _batch(ws, files=0)

    async def add() -> Decimal | None:
        async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
            # Both read the batch before either adds: a read-modify-write would lose one.
            assert await repos.imports.get(batch_id) is not None
            return await repos.imports.add_cost(batch_id, Decimal("0.10"))

    totals = await asyncio.gather(add(), add())
    assert sorted(t for t in totals if t is not None) == [Decimal("0.10"), Decimal("0.20")]
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        batch = await repos.imports.get(batch_id)
        assert batch is not None
        assert batch.cost_usd == Decimal("0.20")
        assert await repos.imports.add_cost(uuid.uuid4(), Decimal("1")) is None


async def test_counts(ws: Workspace) -> None:
    batch_id, file_ids = await _batch(ws, files=3)
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        await repos.files.claim(file_ids[0])
        counts = await repos.files.counts(batch_id)
        assert counts == {
            FileStatus.QUEUED: 2,
            FileStatus.READING: 1,
            FileStatus.READ: 0,
            FileStatus.NEEDS_MANUAL: 0,
            FileStatus.FAILED: 0,
        }
        queued, _ = await repos.files.for_batch(batch_id, statuses=[FileStatus.QUEUED])
        assert [f.id for f in queued] == file_ids[1:]
        assert (await repos.files.by_sha(batch_id, f"{1:064x}")) is not None
        assert (await repos.files.by_sha(batch_id, "f" * 64)) is None
    for kind, status in (
        (ProposalKind.PARTY, ProposalStatus.RAW),
        (ProposalKind.PARTY, ProposalStatus.RAW),
        (ProposalKind.PARTY, ProposalStatus.PROPOSED),
        (ProposalKind.PRODUCT, ProposalStatus.REJECTED),
        (ProposalKind.COMPANY_BANK_ACCOUNT, ProposalStatus.PROPOSED),
    ):
        values = BANK_VALUES if kind is ProposalKind.COMPANY_BANK_ACCOUNT else {"name": "Synth"}
        await _proposal(ws, batch_id, kind=kind, values=values, status=status)
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        assert await repos.proposals.counts(batch_id) == {
            (ProposalKind.PARTY, ProposalStatus.RAW): 2,
            (ProposalKind.PARTY, ProposalStatus.PROPOSED): 1,
            (ProposalKind.PRODUCT, ProposalStatus.REJECTED): 1,
            (ProposalKind.COMPANY_BANK_ACCOUNT, ProposalStatus.PROPOSED): 1,
        }
        assert len(await repos.proposals.raw_for_batch(batch_id)) == 2
        page, cursor = await repos.proposals.for_batch(
            batch_id, statuses=[ProposalStatus.PROPOSED], limit=1
        )
        assert len(page) == 1
        assert cursor is not None
        rest, end = await repos.proposals.for_batch(
            batch_id, statuses=[ProposalStatus.PROPOSED], cursor=cursor, limit=1
        )
        assert len(rest) == 1
        assert end is None
        assert {p.kind for p in (*page, *rest)} == {"party", "company_bank_account"}


async def test_consolidate_folds_raw_rows(ws: Workspace) -> None:
    """Replaces the #663 stub test: raw rows become `merged` into new `proposed` rows (#689)."""
    batch_id, [file_id] = await _batch(ws)
    raw = [
        await _proposal(
            ws, batch_id, kind=ProposalKind.PARTY, values=PARTY_VALUES, file_id=file_id
        ),
        await _proposal(ws, batch_id, kind=ProposalKind.PRODUCT, values={"name": "Cotton towels"}),
    ]
    rejected = await _proposal(
        ws, batch_id, kind=ProposalKind.PRODUCT, values={}, status=ProposalStatus.REJECTED
    )
    other_batch, _ = await _batch(ws, files=0)
    untouched = await _proposal(ws, other_batch, kind=ProposalKind.PARTY, values=PARTY_VALUES)

    summary = await consolidate(ctx_for(ws), ws.sessions, batch_id)

    assert summary == ConsolidationSummary(proposed=2, merged=2, duplicates=0, invalid=0)
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        for pid in raw:
            row = await repos.proposals.get(pid)
            assert row is not None
            assert row.status == ProposalStatus.MERGED
            assert row.merged_into_id is not None
        row = await repos.proposals.get(rejected)
        assert row is not None
        assert row.status == ProposalStatus.REJECTED
        row = await repos.proposals.get(untouched)
        assert row is not None
        assert row.status == ProposalStatus.RAW
        batch = await repos.imports.get(batch_id)
        assert batch is not None
        assert batch.last_consolidated_at is not None
        assert await repos.proposals.raw_for_batch(batch_id) == []
    # Nothing left to fold: a second run merges nothing.
    again = await consolidate(ctx_for(ws), ws.sessions, batch_id)
    assert again.merged == 0
