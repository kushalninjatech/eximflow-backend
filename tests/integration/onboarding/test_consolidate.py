"""Consolidation of an onboarding batch (#689, ADR 0724): merging across files, incremental runs,
decided groups, inferred values, numbering series, the batch summary and tenant isolation.
Synthetic data only; raw proposals are inserted through the models (no reader needed)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.core.constants import ActorType
from app.core.onboarding_constants import (
    FileStatus,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
    SourceKind,
)
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.numbering import NumberingSeries
from app.models.onboarding_import import (
    OnboardingImport,
    OnboardingImportFile,
    OnboardingProposal,
)
from app.models.party import Party
from app.models.product import Product
from app.repositories.onboarding_import import onboarding_repositories
from app.services.onboarding.consolidate import consolidate
from app.services.onboarding.handlers import ConsolidationSummary
from tests.integration.conftest import Workspace

GSTIN = "27AAPFU0939F1ZV"


def ctx_for(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


async def _batch(ws: Workspace, *, home: str = "IN") -> uuid.UUID:
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        batch = await repos.imports.add(
            OnboardingImport(
                tenant_id=ws.tenant_id,
                name="Old documents",
                home_country=home,
                budget_usd=Decimal("5.00"),
                created_by=ws.owner_id,
            )
        )
        return batch.id


async def _file(
    ws: Workspace,
    batch_id: uuid.UUID,
    *,
    facts: dict[str, str] | None = None,
    doc_type: str | None = None,
    status: FileStatus = FileStatus.READ,
) -> uuid.UUID:
    n = uuid.uuid4().hex
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        row = await repos.files.add(
            OnboardingImportFile(
                tenant_id=ws.tenant_id,
                onboarding_import_id=batch_id,
                filename=f"{n[:8]}.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                file_sha256=n.ljust(64, "0"),
                file_key=f"onboarding/{batch_id}/{n}.pdf",
                source_kind=SourceKind.PDF,
                status=status,
                facts=facts or {},
                doc_type=doc_type,
            )
        )
        return row.id


async def _raw(
    ws: Workspace,
    batch_id: uuid.UUID,
    kind: ProposalKind,
    values: dict[str, str],
    *,
    confidence: dict[str, float] | None = None,
    file_id: uuid.UUID | None = None,
    status: ProposalStatus = ProposalStatus.RAW,
    group_key: str | None = None,
    edits: dict[str, str] | None = None,
    source: ProposalSource = ProposalSource.AI,
) -> uuid.UUID:
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        row = OnboardingProposal(
            tenant_id=ws.tenant_id,
            onboarding_import_id=batch_id,
            file_id=file_id,
            kind=kind,
            status=status,
            source=source,
            values=values,
            edits=edits or {},
            field_confidence=confidence if confidence is not None else dict.fromkeys(values, 0.9),
            evidence=[
                {"file_id": str(file_id) if file_id else None, "page": 1, "field": k, "quote": v}
                for k, v in values.items()
            ],
            group_key=group_key,
        )
        await repos.proposals.add_many([row])
        return row.id


@dataclass(frozen=True)
class Snap:
    id: uuid.UUID
    kind: str
    status: str
    values: dict[str, str]
    edits: dict[str, str]
    field_confidence: dict[str, float]
    confidence: Decimal | None
    evidence: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    occurrences: int
    merged_into_id: uuid.UUID | None
    duplicate_of_id: uuid.UUID | None
    group_key: str | None
    updated_at: Any

    def codes(self, which: str) -> set[str]:
        return {i["code"] for i in getattr(self, which)}


async def _snap(ws: Workspace, batch_id: uuid.UUID) -> list[Snap]:
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        rows, _ = await repos.proposals.for_batch(batch_id, limit=200)
        return [
            Snap(
                r.id,
                r.kind,
                r.status,
                dict(r.values),
                dict(r.edits),
                dict(r.field_confidence),
                r.confidence,
                list(r.evidence),
                list(r.errors),
                list(r.warnings),
                r.occurrences,
                r.merged_into_id,
                r.duplicate_of_id,
                r.group_key,
                r.updated_at,
            )
            for r in rows
        ]


def _only(rows: list[Snap], status: ProposalStatus, kind: ProposalKind | None = None) -> list[Snap]:
    return [r for r in rows if r.status == status and (kind is None or r.kind == kind)]


async def _run(ws: Workspace, batch_id: uuid.UUID) -> ConsolidationSummary:
    return await consolidate(ctx_for(ws), ws.sessions, batch_id)


def _party(name: str, country: str = "DE", **extra: str) -> dict[str, str]:
    return {"legal_name": name, "roles": "customer", "country": country, **extra}


P = ProposalKind.PARTY


async def test_same_buyer_merges(ws: Workspace) -> None:
    batch = await _batch(ws)
    f1, f2, f3 = [await _file(ws, batch) for _ in range(3)]
    await _raw(
        ws,
        batch,
        P,
        _party("Northwind Trading GmbH", tax_id="DE123456789"),
        confidence={"legal_name": 0.97, "country": 0.9, "tax_id": 0.92},
        file_id=f1,
    )
    await _raw(
        ws,
        batch,
        P,
        _party("NORTHWIND TRADING GMBH", tax_id="DE 123 456 789", city="Hamburg"),
        confidence={"legal_name": 0.9, "country": 0.95, "tax_id": 0.95, "city": 0.96},
        file_id=f2,
    )
    # No tax id on the third document: the same name in the same country joins the group.
    await _raw(ws, batch, P, _party("Northwind Trading GmbH"), file_id=f3)

    summary = await _run(ws, batch)

    assert summary.proposed == 1
    assert summary.merged == 3
    rows = await _snap(ws, batch)
    [proposed] = _only(rows, ProposalStatus.PROPOSED)
    assert proposed.values == {
        "legal_name": "Northwind Trading GmbH",
        "roles": "customer",
        "country": "DE",
        "tax_id": "DE 123 456 789",
        "city": "Hamburg",
    }
    assert proposed.occurrences == 3
    assert proposed.group_key == "tax:DE:DE123456789"
    assert {e["file_id"] for e in proposed.evidence} == {str(f1), str(f2), str(f3)}
    for field in {e["field"] for e in proposed.evidence}:
        assert sum(1 for e in proposed.evidence if e["field"] == field) <= 3
    merged = _only(rows, ProposalStatus.MERGED)
    assert len(merged) == 3
    assert {m.merged_into_id for m in merged} == {proposed.id}
    assert not _only(rows, ProposalStatus.RAW)


async def test_same_name_other_country_stays_apart(ws: Workspace) -> None:
    batch = await _batch(ws)
    await _raw(ws, batch, P, _party("Global Trading LLC", "AE"))
    await _raw(ws, batch, P, _party("Global Trading LLC", "IN"))
    await _raw(ws, batch, P, _party("GLOBAL TRADING L.L.C.", "AE"))

    summary = await _run(ws, batch)

    assert summary.proposed == 2
    proposed = _only(await _snap(ws, batch), ProposalStatus.PROPOSED)
    assert sorted((p.values["country"], p.occurrences) for p in proposed) == [("AE", 2), ("IN", 1)]


async def _party_proposals(ws: Workspace, batch: uuid.UUID) -> list[Snap]:
    return _only(await _snap(ws, batch), ProposalStatus.PROPOSED, P)


async def test_name_only_row_first_never_joins_two_tax_ids(ws: Workspace) -> None:
    for order in ("name_first", "taxed_first"):
        batch = await _batch(ws)
        rows = [
            _party("Northwind Trading GmbH"),
            _party("Northwind Trading GmbH", tax_id="DE111111111"),
            _party("Northwind Trading GmbH", tax_id="DE222222222"),
        ]
        if order == "taxed_first":
            rows = [rows[1], rows[2], rows[0]]
        for values in rows:
            await _raw(ws, batch, P, values)
        await _run(ws, batch)
        proposed = await _party_proposals(ws, batch)
        taxes = [p.values.get("tax_id") for p in proposed]
        # Never two tax ids in one proposal; the two companies are two proposals.
        assert sorted(t for t in taxes if t) == ["DE111111111", "DE222222222"], order
        assert all("tax_id" not in p.values or p.occurrences >= 1 for p in proposed)


async def test_ambiguous_name_only_row_stays_on_its_own(ws: Workspace) -> None:
    batch = await _batch(ws)
    await _raw(ws, batch, P, _party("Northwind Trading GmbH", tax_id="DE111111111"))
    await _raw(ws, batch, P, _party("Northwind Trading GmbH", tax_id="DE222222222"))
    await _raw(ws, batch, P, _party("Northwind Trading GmbH"))
    await _run(ws, batch)
    proposed = await _party_proposals(ws, batch)
    assert len(proposed) == 3
    assert sorted(p.occurrences for p in proposed) == [1, 1, 1]
    assert sorted(p.values.get("tax_id", "") for p in proposed) == [
        "",
        "DE111111111",
        "DE222222222",
    ]


async def test_incremental_runs(ws: Workspace) -> None:
    batch = await _batch(ws)
    await _raw(ws, batch, P, _party("Northwind Trading GmbH", tax_id="DE123456789"))
    await _raw(ws, batch, P, _party("Northwind Trading GmbH", tax_id="DE123456789"))
    first = await _run(ws, batch)
    assert (first.proposed, first.merged) == (1, 2)
    [before] = _only(await _snap(ws, batch), ProposalStatus.PROPOSED)
    assert before.occurrences == 2

    # New files finish: the new raw rows fold into the same proposed row.
    await _raw(
        ws,
        batch,
        P,
        _party("Northwind Trading GmbH", tax_id="DE123456789", city="Hamburg"),
        confidence={"legal_name": 0.9, "country": 0.9, "tax_id": 0.9, "city": 0.95, "roles": 0.9},
    )
    await _raw(ws, batch, P, _party("Contoso Imports SA", "MX"))
    second = await _run(ws, batch)
    assert (second.proposed, second.merged) == (2, 2)
    rows = await _snap(ws, batch)
    northwind = next(r for r in _only(rows, ProposalStatus.PROPOSED) if r.values["country"] == "DE")
    assert northwind.id == before.id
    assert northwind.occurrences == 3
    assert northwind.values["city"] == "Hamburg"
    assert len(_only(rows, ProposalStatus.MERGED)) == 4

    # Nothing new: no proposal changes at all.
    settled = await _snap(ws, batch)
    third = await _run(ws, batch)
    assert (third.proposed, third.merged) == (2, 0)
    assert await _snap(ws, batch) == settled
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        loaded = await repos.imports.get(batch)
        assert loaded is not None
        assert loaded.last_consolidated_at is not None


async def test_decided_groups_are_not_changed(ws: Workspace) -> None:
    batch = await _batch(ws)
    decided: dict[ProposalStatus, uuid.UUID] = {}
    for status, tax in (
        (ProposalStatus.CREATED, "DE111111111"),
        (ProposalStatus.LINKED, "DE222222222"),
        (ProposalStatus.REJECTED, "DE333333333"),
    ):
        decided[status] = await _raw(
            ws,
            batch,
            P,
            _party("Decided GmbH", tax_id=tax),
            status=status,
            group_key=f"tax:DE:{tax}",
        )
        await _raw(ws, batch, P, _party("Decided GmbH", tax_id=tax, city="Berlin"))
    before = {s.id: s for s in await _snap(ws, batch)}

    summary = await _run(ws, batch)

    assert (summary.proposed, summary.merged) == (0, 3)
    after = {s.id: s for s in await _snap(ws, batch)}
    for status, pid in decided.items():
        was, now = before[pid], after[pid]
        assert (now.status, now.values, now.edits) == (status.value, was.values, was.edits)
        assert now.occurrences == 2
        assert now.updated_at is not None
    merged = _only(list(after.values()), ProposalStatus.MERGED)
    assert {m.merged_into_id for m in merged} == set(decided.values())
    assert not _only(list(after.values()), ProposalStatus.PROPOSED)


async def test_edits_survive(ws: Workspace) -> None:
    batch = await _batch(ws)
    await _raw(ws, batch, P, _party("Northwind Trading GmbH", tax_id="DE123456789", city="Kiel"))
    await _run(ws, batch)
    [proposed] = _only(await _snap(ws, batch), ProposalStatus.PROPOSED)
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        row = await repos.proposals.get(proposed.id)
        assert row is not None
        row.edits = {"city": "Bremen", "website": ""}
    await _raw(
        ws,
        batch,
        P,
        _party("Northwind Trading GmbH", tax_id="DE123456789", city="Hamburg"),
        confidence={"legal_name": 0.9, "country": 0.9, "tax_id": 0.9, "city": 0.99, "roles": 0.9},
    )

    await _run(ws, batch)

    [after] = _only(await _snap(ws, batch), ProposalStatus.PROPOSED)
    assert after.id == proposed.id
    assert after.edits == {"city": "Bremen", "website": ""}
    assert after.values["city"] == "Hamburg"  # recomputed; the edit still wins on review
    assert after.occurrences == 2


async def test_generated_sku_unique(ws: Workspace) -> None:
    batch = await _batch(ws)
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        s.add(Product(tenant_id=ws.tenant_id, sku="CUMIN-SEEDS-99", name="Old cumin", unit="KGM"))
    prod = ProposalKind.PRODUCT
    await _raw(ws, batch, prod, {"name": "Cumin Seeds 99%", "unit": "KGM"})
    await _raw(ws, batch, prod, {"name": "Cumin Seeds 99%", "hs_code": "09093129"})
    await _raw(ws, batch, prod, {"name": "Turmeric", "sku": "TUR 01"})

    await _run(ws, batch)

    rows = _only(await _snap(ws, batch), ProposalStatus.PROPOSED, prod)
    by_name = {r.values["name"]: r for r in rows}
    skus = sorted(r.values["sku"] for r in rows if r.values["name"].startswith("Cumin"))
    assert skus == ["CUMIN-SEEDS-99-2", "CUMIN-SEEDS-99-3"]
    for r in rows:
        if r.values["name"].startswith("Cumin"):
            assert r.field_confidence["sku"] == 0.5
            assert "sku_generated" in r.codes("warnings")
    # A printed SKU is kept as printed and not flagged.
    assert by_name["Turmeric"].values["sku"] == "TUR 01"
    assert "sku_generated" not in by_name["Turmeric"].codes("warnings")
    # The generated SKUs are stable across runs.
    again = {r.values["name"] + r.values.get("hs_code", ""): r.values["sku"] for r in rows}
    await _run(ws, batch)
    later = _only(await _snap(ws, batch), ProposalStatus.PROPOSED, prod)
    assert {r.values["name"] + r.values.get("hs_code", ""): r.values["sku"] for r in later} == again


async def test_terms_only_with_one_customer(ws: Workspace) -> None:
    batch = await _batch(ws)
    terms = {
        "currency": "usd",
        "payment_terms": "Net 30 days from B/L",
        "incoterm": "CIF",
        "incoterm_place": "Hamburg",
    }
    one = await _file(ws, batch, facts=terms, doc_type="CI")
    two = await _file(ws, batch, facts=terms, doc_type="CI")
    await _raw(ws, batch, P, _party("Solo Buyer GmbH"), file_id=one)
    await _raw(ws, batch, P, _party("First Buyer SA", "FR"), file_id=two)
    await _raw(ws, batch, P, _party("Second Buyer SA", "FR"), file_id=two)
    await _run(ws, batch)

    parties = {
        r.values["legal_name"]: r for r in _only(await _snap(ws, batch), ProposalStatus.PROPOSED)
    }
    solo = parties["Solo Buyer GmbH"]
    assert solo.values["default_currency"] == "USD"
    assert solo.values["payment_terms_days"] == "30"
    assert solo.values["default_incoterm"] == "CIF"
    assert solo.values["default_incoterm_place"] == "Hamburg"
    assert {"default_currency", "payment_terms_days", "default_incoterm"} <= {
        w["field"] for w in solo.warnings if w["code"] == "from_document_terms"
    }
    assert solo.field_confidence["default_currency"] == 0.5
    assert solo.confidence == Decimal("0.5")
    for name in ("First Buyer SA", "Second Buyer SA"):
        assert not {"default_currency", "payment_terms_days", "default_incoterm"} & set(
            parties[name].values
        )
        assert "from_document_terms" not in parties[name].codes("warnings")


async def test_registration_type_inferred(ws: Workspace) -> None:
    batch = await _batch(ws)
    reg = ProposalKind.COMPANY_REGISTRATION
    await _raw(ws, batch, reg, {"number": GSTIN, "country": "IN"})
    await _raw(ws, batch, reg, {"number": "AAPFU0939F", "country": "IN"})
    await _run(ws, batch)
    rows = {r.values["number"]: r for r in _only(await _snap(ws, batch), ProposalStatus.PROPOSED)}
    assert rows[GSTIN].values["type_code"] == "GSTIN"
    assert "type_code_inferred" in rows[GSTIN].codes("warnings")
    assert not rows[GSTIN].errors
    # Two types fit: the person picks; nothing is filled.
    assert "type_code" not in rows["AAPFU0939F"].values
    assert "registration_type_unclear" in rows["AAPFU0939F"].codes("warnings")


async def test_numbering_and_summary(ws: Workspace) -> None:
    batch = await _batch(ws)
    for number, port, term in (
        ("EXP/25-26/118", "Nhava Sheva", "FOB"),
        ("EXP/25-26/119", "NHAVA SHEVA", "cif"),
        ("EXP/25-26/121", "Mundra", "CIF"),
        ("EXP/24-25/402", "Mundra", "CIF"),
    ):
        await _file(
            ws,
            batch,
            doc_type="CI",
            facts={
                "number": number,
                "port_of_loading": port,
                "port_of_discharge": "Hamburg",
                "incoterm": term,
                "currency": "USD",
            },
        )
    for number in ("PI/25-26/7", "PI/25-26/8"):
        await _file(ws, batch, doc_type="proforma invoice", facts={"number": number})
    await _file(
        ws, batch, doc_type="CI", facts={"number": "EXP/25-26/999"}, status=FileStatus.FAILED
    )

    await _run(ws, batch)

    series = _only(await _snap(ws, batch), ProposalStatus.PROPOSED, ProposalKind.NUMBERING_SERIES)
    assert [s.values for s in series] == [
        {
            "key": "invoice",
            "template": "EXP/{fy}/{seq:3}",
            "reset": "fiscal_year",
            "next_value": "122",
        }
    ]
    assert not series[0].errors
    assert len(series[0].evidence) == 3
    async with onboarding_repositories(ctx_for(ws), ws.sessions) as repos:
        loaded = await repos.imports.get(batch)
        assert loaded is not None
        assert loaded.summary["ports_of_loading"] == [
            {"value": "Mundra", "files": 2},
            {"value": "Nhava Sheva", "files": 2},
        ]
        assert loaded.summary["ports_of_discharge"] == [{"value": "Hamburg", "files": 4}]
        assert loaded.summary["incoterms"] == [
            {"value": "cif", "files": 3},
            {"value": "FOB", "files": 1},
        ]
        assert loaded.summary["currencies"] == [{"value": "USD", "files": 4}]
    # A second run changes nothing.
    settled = await _snap(ws, batch)
    await _run(ws, batch)
    assert await _snap(ws, batch) == settled


async def test_existing_workspace_series_is_not_proposed(ws: Workspace) -> None:
    batch = await _batch(ws)
    # Provisioning already made the workspace's invoice series: give it the printed template.
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        series = (
            await s.execute(
                select(NumberingSeries).where(
                    NumberingSeries.key == "invoice", NumberingSeries.entity_id.is_(None)
                )
            )
        ).scalar_one()
        series.template = "EXP/{fy}/{seq:3}"
    for number in ("EXP/25-26/001", "EXP/25-26/002", "EXP/25-26/003"):
        await _file(ws, batch, doc_type="CI", facts={"number": number})
    await _run(ws, batch)
    assert not _only(await _snap(ws, batch), ProposalStatus.PROPOSED)


async def test_other_tenant_records_not_matched(ws: Workspace, other_ws: Workspace) -> None:
    async with tenant_session(ctx_for(other_ws), other_ws.sessions) as s:
        s.add(
            Party(
                tenant_id=other_ws.tenant_id,
                legal_name="Northwind Trading GmbH",
                roles=["customer"],
                country="DE",
                tax_ids=[{"type": "TAX", "value": "DE123456789"}],
            )
        )
        s.add(Product(tenant_id=other_ws.tenant_id, sku="CUMIN-SEEDS-99", name="Cumin", unit="KGM"))
    batch = await _batch(ws)
    await _raw(ws, batch, P, _party("Northwind Trading GmbH", tax_id="DE123456789"))
    await _raw(ws, batch, ProposalKind.PRODUCT, {"name": "Cumin Seeds 99%"})

    summary = await _run(ws, batch)

    assert summary.duplicates == 0
    rows = _only(await _snap(ws, batch), ProposalStatus.PROPOSED)
    assert all(r.duplicate_of_id is None for r in rows)
    # The other workspace's SKU does not make ours "taken".
    product = next(r for r in rows if r.kind == ProposalKind.PRODUCT)
    assert product.values["sku"] == "CUMIN-SEEDS-99"
    # And the other workspace's batch is not reachable from here.
    other_batch = await _batch(other_ws, home="DE")
    await _raw(other_ws, other_batch, P, _party("Other Only GmbH"))
    assert len(await _snap(ws, batch)) == 4
