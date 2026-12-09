"""The documentation desk's open items (#80, ADR 0456): one table-driven case per rule code over
synthetic snapshots, with deterministic deadlines."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.ai.desks.candidates import OpenItem
from app.ai.desks.documentation import DocumentationDesk
from app.ai.desks.documentation.items import BL_FINAL_GRACE
from app.ai.desks.snapshot import FactValue, Snapshot, fact
from app.core.desk_constants import DeskKey, Provenance

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
SHIPMENT = uuid.UUID("01900000-0000-7000-8000-000000000001")
FINDING = "01900000-0000-7000-8000-0000000000f1"
INVOICE = "01900000-0000-7000-8000-0000000000a1"
FORWARDER = "01900000-0000-7000-8000-0000000000b1"
CONTACT = "01900000-0000-7000-8000-0000000000c1"
BANK = "01900000-0000-7000-8000-0000000000b2"
BANK_CONTACT = "01900000-0000-7000-8000-0000000000c2"
DESK = DocumentationDesk()


def provenance(key: str) -> Provenance:
    if key.startswith("finding."):
        # As the snapshot reads them: a value found on a received document is untrusted.
        if key.endswith(".found"):
            return Provenance.AI_UNTRUSTED_INPUT
        if key.endswith((".reference", ".expected")):
            return Provenance.PERSON
        return Provenance.DETERMINISTIC
    if key.startswith("party."):
        return Provenance.MASTER_DATA
    if key.startswith(("req.", "docs.", "lc.presented", "lc.bank_set")):
        return Provenance.DETERMINISTIC
    return Provenance.PERSON


BASE: dict[str, FactValue] = {
    "shipment.status": "open",
    "shipment.ref": "SHP-26-0118",
    "shipment.etd": None,
    "booking.status": "requested",
    "req.total": 6,
    "req.missing": [],
    "td.present": False,
    "finding.count": 0,
    "lc.present": False,
    "invoice.count": 0,
}


def snap(**facts: FactValue) -> Snapshot:
    """`a__b` in a keyword is the fact key `a.b`."""
    merged = {**BASE, **{k.replace("__", "."): v for k, v in facts.items()}}
    return Snapshot(
        desk=DeskKey.DOCUMENTATION,
        subject_type="shipment",
        subject_id=SHIPMENT,
        taken_at=NOW,
        facts={k: fact(v, provenance(k)) for k, v in merged.items()},
    )


def forwarder() -> dict[str, Any]:
    return {
        "party__forwarder__id": FORWARDER,
        "party__forwarder__name": "BlueWave Logistics",
        "party__forwarder__contact": CONTACT,
    }


def draft_finding(on_draft: bool = True) -> dict[str, Any]:
    return {
        "finding__count": 1,
        "finding__0__id": FINDING,
        "finding__0__field": "goods.hs_code",
        "finding__0__rule": "hs.consistent",
        "finding__0__source": "BL_DRAFT" if on_draft else "CI",
        "finding__0__reference": "LC",
        "finding__0__expected": "3907.40",
        "finding__0__found": "3907.30",
        "finding__0__on_draft": on_draft,
    }


def issued_lc() -> dict[str, Any]:
    return {
        "td__present": True,
        "td__type": "BL",
        "td__status": "issued",
        "td__version": 2,
        "td__shipped_on": date(2026, 12, 5),
        "lc__present": True,
        "lc__number": "LC-SYN-0042",
        "lc__expiry": date(2027, 1, 31),
        "lc__presentation_days": 21,
        "lc__presented": False,
    }


CUTOFF = NOW + timedelta(days=4)
ETD = NOW + timedelta(days=6)

# code -> (facts, expected [(key, deadline)])
CASES: dict[str, tuple[dict[str, Any], list[tuple[str, datetime | None]]]] = {
    "required_doc_missing": (
        {
            "req__missing": ["CI"],
            "req__ci__name": "Commercial invoice",
            "req__ci__due_at": NOW + timedelta(days=3),
            "req__ci__provider": "us",
        },
        [("required_doc_missing:ci", NOW + timedelta(days=3))],
    ),
    "required_doc_overdue": (
        {
            "req__missing": ["PL"],
            "req__pl__name": "Packing list",
            "req__pl__due_at": None,
            "req__pl__provider": "forwarder",
            "booking__doc_cutoff": NOW - timedelta(hours=1),
        },
        [("required_doc_overdue:pl", NOW - timedelta(hours=1))],
    ),
    "bl_draft_awaited": (
        {"booking__status": "confirmed", "booking__doc_cutoff": CUTOFF},
        [("bl_draft_awaited", CUTOFF)],
    ),
    "bl_draft_to_check": (
        {
            "booking__doc_cutoff": CUTOFF,
            "td__present": True,
            "td__type": "BL",
            "td__status": "draft",
            "td__version": 2,
        },
        [("bl_draft_to_check:v2", CUTOFF)],
    ),
    "bl_correction_pending": (
        {
            "booking__doc_cutoff": CUTOFF,
            "td__present": True,
            "td__type": "BL",
            "td__status": "draft",
            "td__version": 1,
            **draft_finding(),
        },
        [("bl_correction_pending:v1", CUTOFF)],
    ),
    "bl_final_awaited": (
        {
            "booking__etd": ETD,
            "td__present": True,
            "td__type": "BL",
            "td__status": "draft_approved",
            "td__version": 1,
        },
        [("bl_final_awaited", ETD + BL_FINAL_GRACE)],
    ),
    "consistency_finding_open": (
        draft_finding(on_draft=False),
        [(f"consistency_finding_open:{FINDING}", None)],
    ),
    "lc_presentation_window": (
        issued_lc(),
        # 5 Dec + 21 days = 26 Dec, before the expiry: the start of that day, UTC.
        [("lc_presentation_window", datetime(2026, 12, 26, tzinfo=UTC))],
    ),
    "coo_or_certificate_missing": (
        {
            "req__missing": ["COO"],
            "req__coo__name": "Certificate of origin",
            "req__coo__due_at": NOW + timedelta(days=8),
            "req__coo__provider": "authority",
        },
        [("coo_or_certificate_missing:coo", NOW + timedelta(days=8))],
    ),
    "requirements_stale": ({"req__total": 0}, [("requirements_stale", NOW)]),
    "collections_handoff": (
        {
            "td__present": True,
            "td__type": "BL",
            "td__status": "issued",
            "invoice__count": 1,
            "invoice__0__id": INVOICE,
            "invoice__0__ref": "INV-26-0042",
            "invoice__0__handed": False,
        },
        [(f"collections_handoff:{INVOICE}", None)],
    ),
}


def keyed(items: list[OpenItem]) -> list[tuple[str, datetime | None]]:
    return [(i.key, i.deadline) for i in items]


@pytest.mark.parametrize("code", sorted(CASES))
def test_ac1_items(code: str) -> None:
    facts, expected = CASES[code]
    items = DESK.open_items(snap(**facts), now=NOW)
    assert keyed(items) == expected
    # Deterministic: the same snapshot gives the same plan.
    assert DESK.open_items(snap(**facts), now=NOW) == items
    assert all(i.title and "agent" not in i.title.lower() for i in items)


def test_ac1_empty_snapshot_has_no_items() -> None:
    empty = Snapshot(
        desk=DeskKey.DOCUMENTATION, subject_type="shipment", subject_id=SHIPMENT, taken_at=NOW
    )
    assert DESK.open_items(empty, now=NOW) == []
    assert DESK.open_items(snap(), now=NOW) == []


def test_correction_item_reads_like_the_finding() -> None:
    facts = CASES["bl_correction_pending"][0]
    [item] = DESK.open_items(snap(**facts), now=NOW)
    assert item.title == "Bill of lading draft v1: HS code differs from the letter of credit"
    assert item.waiting_on == "forwarder"
    # The value on the forwarder's draft was read from outside the company.
    assert item.provenance is Provenance.AI_UNTRUSTED_INPUT


def test_lc_deadline_is_capped_by_the_expiry() -> None:
    facts = {**issued_lc(), "lc__expiry": date(2026, 12, 20)}
    [item] = DESK.open_items(snap(**facts), now=NOW)
    assert item.deadline == datetime(2026, 12, 20, tzinfo=UTC)


def test_no_lc_no_presentation_window_and_presented_drops_it() -> None:
    no_lc = {**issued_lc(), "lc__present": False}
    assert [i.key for i in DESK.open_items(snap(**no_lc), now=NOW)] == []
    presented = {**issued_lc(), "lc__presented": True}
    assert DESK.open_items(snap(**presented), now=NOW) == []


def test_an_approved_draft_supersedes_its_findings() -> None:
    facts = {**CASES["bl_final_awaited"][0], **draft_finding()}
    assert [i.key for i in DESK.open_items(snap(**facts), now=NOW)] == ["bl_final_awaited"]


def test_handed_invoices_and_closed_shipments_drop_out() -> None:
    facts = {**CASES["collections_handoff"][0], "invoice__0__handed": True}
    assert DESK.open_items(snap(**facts), now=NOW) == []
    for status in ("closed", "cancelled"):
        done = snap(shipment__status=status, **CASES["required_doc_missing"][0])
        assert DESK.open_items(done, now=NOW) == []
        assert DESK.done(done) is True
    assert DESK.done(snap()) is False


def test_no_deadline_source_means_no_deadline() -> None:
    facts = {
        "req__missing": ["CI"],
        "req__ci__name": "Commercial invoice",
        "req__ci__due_at": None,
        "req__ci__provider": "us",
    }
    [item] = DESK.open_items(snap(**facts), now=NOW)
    assert (item.key, item.deadline) == ("required_doc_missing:ci", None)
    awaited = {"booking__status": "confirmed", "booking__doc_cutoff": None}
    [draft] = DESK.open_items(snap(**awaited), now=NOW)
    assert draft.deadline is None


def test_a_finding_belongs_to_the_draft_it_names() -> None:
    from app.ai.desks.documentation.snapshot import _draft_finding, _superseded

    v1, v2 = uuid.uuid4(), uuid.uuid4()
    # The document id decides first: v1's finding is not v2's.
    assert _draft_finding("BL_DRAFT", v1, v1) is True
    assert _draft_finding("BL_DRAFT", v1, v2) is False
    assert _superseded("BL_DRAFT", v1, v2) is True
    # Without a document id the source decides.
    assert _draft_finding("BL_DRAFT", None, v2) is True
    assert _draft_finding("CI", None, v2) is False
    assert _superseded("BL_DRAFT", None, v2) is False
    assert _superseded("CI", v1, v2) is False
