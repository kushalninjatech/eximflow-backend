"""Template candidates from stored file metadata (#692, ADR 0724): types and picking rules."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.services.onboarding.templates import (
    CANDIDATE_TYPES,
    CandidateFile,
    canonical_doc_type,
    pick_candidates,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Commercial Invoice", "commercial_invoice"),
        ("  commercial   INVOICE ", "commercial_invoice"),
        ("invoice", "commercial_invoice"),
        ("CI", "commercial_invoice"),
        ("Proforma Invoice", "proforma_invoice"),
        ("PRO FORMA INVOICE", "proforma_invoice"),
        ("pro-forma invoice", "proforma_invoice"),
        ("proforma", "proforma_invoice"),
        ("PI", "proforma_invoice"),
        ("Packing List", "packing_list"),
        ("packing", "packing_list"),
        ("PL", "packing_list"),
        ("Quotation", "quotation"),
        ("quote", "quotation"),
        ("Offer", "quotation"),
        ("Certificate of Origin", "certificate_of_origin"),
        ("COO", "certificate_of_origin"),
        ("COO_PREF", "certificate_of_origin"),
        ("EUR.1", "certificate_of_origin"),
        ("CO", "certificate_of_origin"),
        ("Shipping Bill", None),
        ("BL", None),
        ("Bill of Lading", None),
        ("Freight Invoice", None),
        ("FREIGHT_INV", None),
        ("Purchase Order", None),
        ("something else", None),
        ("", None),
        (None, None),
    ],
)
def test_canonical_types(raw: str | None, expected: str | None) -> None:
    assert canonical_doc_type(raw) == expected


T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _file(
    n: int,
    doc_type: str | None = "Commercial Invoice",
    *,
    status: str = "read",
    source_kind: str = "pdf",
    pages: int | None = 1,
    proposals: int = 1,
    read_at: datetime | None = T0,
) -> CandidateFile:
    return CandidateFile(
        uuid.UUID(int=n), f"f{n}.pdf", doc_type, status, source_kind, pages, proposals, read_at
    )


def test_pick_rules() -> None:
    files = [
        _file(1, proposals=3),
        _file(2, proposals=9),
        _file(3, proposals=5),
        _file(4, "Packing List"),
        _file(5, "Bill of Lading"),
        _file(6, "BL"),
    ]
    got = pick_candidates(files)
    assert len(got) == 1
    assert got[0].doc_type == "commercial_invoice"
    assert got[0].files == 3
    assert got[0].sample.id == uuid.UUID(int=2)


def test_files_that_do_not_count() -> None:
    files = [
        _file(1),
        _file(2, status="needs_manual"),
        _file(3, status="failed"),
        _file(4, source_kind="image"),
        _file(5, pages=6),
        _file(6, pages=0),
        _file(7, pages=None),
        _file(8, doc_type=None),
    ]
    assert pick_candidates(files) == []
    assert [c.files for c in pick_candidates([*files, _file(9, pages=5)])] == [2]


def test_ties_and_order() -> None:
    older = datetime(2025, 12, 1, tzinfo=UTC)
    files = [
        _file(1, proposals=12, read_at=older),
        _file(2, proposals=12, read_at=T0),
        _file(3, "PL"),
        _file(4, "packing list"),
        _file(5, "Quotation", proposals=0, read_at=None),
        _file(6, "Quotation", proposals=0, read_at=None),
        _file(7, "Quotation", proposals=0, read_at=None),
    ]
    got = pick_candidates(files)
    assert [c.doc_type for c in got] == ["commercial_invoice", "packing_list", "quotation"]
    assert [c.doc_type for c in got] == [
        t for t in CANDIDATE_TYPES if t in {c.doc_type for c in got}
    ]
    assert got[0].sample.id == uuid.UUID(int=2)  # same proposals: the later read wins
    assert got[1].sample.id == uuid.UUID(int=3)  # all equal: smallest id
    assert got[2].sample.id == uuid.UUID(int=5)  # no read time: smallest id
