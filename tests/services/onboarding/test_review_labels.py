"""Onboarding review labels (#1044), hermetic: the service asks the repository for every label of
a page at once and fills `duplicate_of.label` / `created_record.label`; a record the repository
does not name (gone, another workspace) has a null label. The repository reads them in one
statement. Real-database behaviour (RLS, query counts) is in
tests/integration/onboarding/test_review_labels.py."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy.dialects import postgresql

from app.core.constants import ActorType
from app.core.onboarding_constants import ProposalKind, ProposalSource, ProposalStatus
from app.core.tenancy import TenantContext
from app.models.onboarding_import import OnboardingImport, OnboardingProposal
from app.repositories.onboarding_import import OnboardingProposalRepository
from app.services.onboarding_review_service import OnboardingReviewService

BATCH = uuid.uuid4()
PARTY_ID = uuid.uuid4()
PRODUCT_ID = uuid.uuid4()
GONE_ID = uuid.uuid4()
CREATED_ID = uuid.uuid4()
NAMES = {
    ("party", PARTY_ID): "Northwind Trading Synthetic GmbH",
    ("product", PRODUCT_ID): "Synthetic acetic acid",
    ("product", CREATED_ID): "Synthetic citric acid",
}


def proposal(
    kind: ProposalKind,
    *,
    status: ProposalStatus = ProposalStatus.PROPOSED,
    duplicate_of: tuple[str, uuid.UUID] | None = None,
    created: tuple[str, uuid.UUID] | None = None,
) -> OnboardingProposal:
    return OnboardingProposal(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        onboarding_import_id=BATCH,
        kind=kind.value,
        status=status.value,
        source=ProposalSource.AI.value,
        values={"name": "x"},
        edits={},
        evidence=[],
        field_confidence={},
        confidence=None,
        errors=[],
        warnings=[],
        occurrences=1,
        duplicate_of_type=duplicate_of[0] if duplicate_of else None,
        duplicate_of_id=duplicate_of[1] if duplicate_of else None,
        duplicate_reason=None,
        created_record_type=created[0] if created else None,
        created_record_id=created[1] if created else None,
        edited_fields=[],
        decided_by=None,
        decided_at=None,
        version=1,
        updated_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


class FakeProposals:
    def __init__(self, rows: list[OnboardingProposal]) -> None:
        self.rows = rows
        self.label_calls: list[set[tuple[str, uuid.UUID]]] = []

    async def for_batch(self, _batch: uuid.UUID, **_: Any) -> tuple[list[OnboardingProposal], None]:
        return list(self.rows), None

    async def get(self, id: uuid.UUID) -> OnboardingProposal | None:
        return next((r for r in self.rows if r.id == id), None)

    async def record_labels(
        self, refs: Collection[tuple[str, uuid.UUID]]
    ) -> dict[tuple[str, uuid.UUID], str]:
        self.label_calls.append(set(refs))
        return {ref: NAMES[ref] for ref in refs if ref in NAMES}


class FakeImports:
    async def get(self, _id: uuid.UUID) -> OnboardingImport:
        return OnboardingImport(id=BATCH, home_country="IN")


class FakeFiles:
    async def for_batch(self, _batch: uuid.UUID, **_: Any) -> tuple[list[Any], None]:
        return [], None


def service(rows: list[OnboardingProposal]) -> tuple[OnboardingReviewService, FakeProposals]:
    proposals = FakeProposals(rows)
    repos = SimpleNamespace(imports=FakeImports(), files=FakeFiles(), proposals=proposals)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    svc = OnboardingReviewService(
        ctx,
        cast(Any, None),
        cast(Any, repos),
        cast(Any, None),
        permissions=frozenset(),
        reveal_bank=False,
    )
    return svc, proposals


async def test_list_fills_labels_with_one_lookup_per_page() -> None:
    dup_party = proposal(ProposalKind.PARTY, duplicate_of=("party", PARTY_ID))
    dup_product = proposal(ProposalKind.PRODUCT, duplicate_of=("product", PRODUCT_ID))
    gone = proposal(ProposalKind.PRODUCT, duplicate_of=("product", GONE_ID))
    created = proposal(
        ProposalKind.PRODUCT, status=ProposalStatus.CREATED, created=("product", CREATED_ID)
    )
    plain = proposal(ProposalKind.PARTY)
    svc, fake = service([dup_party, dup_product, gone, created, plain])

    page = await svc.list(BATCH)

    by_id = {item.id: item for item in page.items}
    dp = by_id[dup_party.id].duplicate_of
    assert dp is not None
    assert dp.label == "Northwind Trading Synthetic GmbH"
    dpr = by_id[dup_product.id].duplicate_of
    assert dpr is not None
    assert dpr.label == "Synthetic acetic acid"
    # Gone or another workspace's: no label, no error.
    g = by_id[gone.id].duplicate_of
    assert g is not None
    assert (g.id, g.label) == (GONE_ID, None)
    c = by_id[created.id].created_record
    assert c is not None
    assert (c.type, c.id, c.label) == (
        "product",
        CREATED_ID,
        "Synthetic citric acid",
    )
    assert by_id[plain.id].duplicate_of is None
    # One lookup for the whole page, with every reference in it.
    assert fake.label_calls == [
        {
            ("party", PARTY_ID),
            ("product", PRODUCT_ID),
            ("product", GONE_ID),
            ("product", CREATED_ID),
        }
    ]


async def test_get_fills_created_record_label() -> None:
    created = proposal(
        ProposalKind.PRODUCT, status=ProposalStatus.LINKED, created=("product", CREATED_ID)
    )
    svc, fake = service([created])
    read = await svc.get(BATCH, created.id)
    assert read.created_record is not None
    assert read.created_record.label == "Synthetic citric acid"
    assert len(fake.label_calls) == 1


async def test_no_references_no_lookup() -> None:
    svc, fake = service([proposal(ProposalKind.PARTY), proposal(ProposalKind.PRODUCT)])
    page = await svc.list(BATCH)
    assert len(page.items) == 2
    assert fake.label_calls == []


class _Result:
    def __init__(self, rows: list[tuple[str, uuid.UUID, str | None]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[str, uuid.UUID, str | None]]:
        return self._rows


class RecordingSession:
    def __init__(self, rows: list[tuple[str, uuid.UUID, str | None]]) -> None:
        self.rows = rows
        self.statements: list[str] = []

    async def execute(self, stmt: Any) -> _Result:
        self.statements.append(
            str(stmt.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]
        )
        return _Result(self.rows)


async def test_repository_reads_every_type_in_one_statement() -> None:
    reg_id, bank_id, series_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    session = RecordingSession([("party", PARTY_ID, "Northwind"), ("product", PRODUCT_ID, None)])
    repo = OnboardingProposalRepository(cast(Any, session))
    labels = await repo.record_labels(
        [
            ("party", PARTY_ID),
            ("product", PRODUCT_ID),
            ("company_registration", reg_id),
            ("company_bank_account", bank_id),
            ("numbering_series", series_id),
            ("spaceship", uuid.uuid4()),
        ]
    )
    assert labels == {("party", PARTY_ID): "Northwind"}
    assert len(session.statements) == 1
    sql = session.statements[0]
    for table in (
        "parties",
        "products",
        "company_registrations",
        "company_bank_accounts",
        "numbering_series",
    ):
        assert f"FROM {table}" in sql
    assert sql.count("UNION ALL") == 4


@pytest.mark.parametrize("refs", [[], [("spaceship", uuid.uuid4())]])
async def test_repository_skips_the_query_when_nothing_to_name(refs: list[Any]) -> None:
    session = RecordingSession([])
    repo = OnboardingProposalRepository(cast(Any, session))
    assert await repo.record_labels(refs) == {}
    assert session.statements == []
