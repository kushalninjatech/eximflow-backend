"""Poland's proof of export (#515): the PL variants of `EXPORT_EXEMPT` and `INTRA_EU_SUPPLY` carry
Poland's own evidence rule, due by the monthly VAT return deadline (the 25th of the next month).

Expected values are read from the source, not from the pack's code: the VAT Act's official
consolidated text, Dz.U. 2026 poz. 1263 (art. 20 ust. 1, art. 41 ust. 6-9, art. 42 ust. 1 pkt 2,
3, 11, 12 and 12a, art. 99 ust. 1), read 2026-12-05.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Any

import pytest

from app.core.constants import TradeDirection
from app.packs.eu.einvoice import KSEF, MEMBER_STATE_TREATMENTS, _variant
from app.packs.eu.facts import TAX_TREATMENTS
from app.packs.facts import EvidenceRule, FactStatus, StartEvent, TaxTreatment
from app.packs.registry import get_pack
from app.services.calendars.business_days import calendar_for
from app.services.calendars.deadlines import due_date
from app.services.invoice_tax.evidence import (
    EvidencePlan,
    ShipmentDates,
    evidence_due,
    task_detail,
    verify_note,
    waits_for_customs,
)
from app.services.invoice_tax.selection import known_treatment
from scripts import verify_report as vr
from tests.integration.e2e.acceptance.case import pack_fact_problems
from tests.integration.e2e.acceptance.cases.pl import PL_CASE
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

DZU = "https://api.sejm.gov.pl/eli/acts/DU/2026/1263/text.pdf"
KSEF_NOTE = "Poland: the invoice is issued in KSeF; record its KSeF number."
CARRIERS = ("CMR", "BL", "SWB", "AWB")


def _variant_of(code: str, member_state: str) -> TaxTreatment:
    return next(
        t for t in MEMBER_STATE_TREATMENTS if t.code == code and t.member_state == member_state
    )


def _evidence(code: str) -> EvidenceRule:
    evidence = _variant_of(code, "PL").evidence
    assert evidence is not None
    return evidence


def _due(evidence: EvidenceRule, on: date) -> date:
    assert evidence.deadline is not None
    return due_date(evidence.deadline, on, calendar_for("PL", on))


def _sourced(evidence: EvidenceRule) -> None:
    assert evidence.provenance.status is FactStatus.TO_VERIFY
    assert any(s.startswith(DZU) and "read 2026-12-05" in s for s in evidence.provenance.sources)
    assert all("read 2026-12-05" in s for s in evidence.provenance.sources)


def test_ac1_export_by_return_deadline() -> None:
    evidence = _evidence("EXPORT_EXEMPT")
    _sourced(evidence)
    assert {"CUSTOMS_DEC", "EXIT_CONFIRMATION"} <= set(evidence.documents)
    assert not evidence.complete({"CUSTOMS_DEC"})
    assert evidence.complete({"CUSTOMS_DEC", "EXIT_CONFIRMATION"})
    deadline = evidence.deadline
    assert deadline is not None
    assert deadline.start is StartEvent.TIME_OF_SUPPLY
    assert (deadline.months, deadline.day_of_month) == (1, 25)
    assert "monthly filers" in deadline.rule
    # Art. 99 ust. 1: the return for a month is due by the 25th of the next month.
    assert _due(evidence, date(2026, 12, 5)) == date(2027, 1, 25)
    assert _due(evidence, date(2027, 1, 31)) == date(2027, 2, 25)
    assert _due(evidence, date(2026, 12, 31)) == date(2027, 1, 25)  # §7 edge case
    consequence = evidence.consequence or ""
    assert consequence.startswith("Not reported at 0% for the supply's period")
    assert "art. 41 ust. 7–9" in consequence  # noqa: RUF001
    assert "domestic rate" in consequence
    # The task counts from the invoice, which may come up to the 15th of the next month.
    what = evidence.provenance.verify or ""
    assert all(a in what for a in ("art. 106i ust. 1", "15th", "weekend"))


def test_ac2_intra_eu_by_return_deadline() -> None:
    evidence = _evidence("INTRA_EU_SUPPLY")
    _sourced(evidence)
    assert evidence.documents == ()
    # Art. 42 ust. 3: the carrier's transport document with the cargo specification (PL).
    assert evidence.complete({"CMR", "PL"})
    assert not evidence.complete({"CMR"})
    assert not evidence.complete({"PL"})
    sets = [set(s) for s in evidence.any_of]
    assert all({carrier, "PL"} in sets for carrier in CARRIERS)
    # Art. 42 ust. 11's other documents, as a further set.
    assert {"INS", "PAYMENT_ADVICE", "PO"} in sets
    deadline = evidence.deadline
    assert deadline is not None
    assert deadline.start is StartEvent.INVOICE_DATE
    assert "monthly filers" in deadline.rule
    assert _due(evidence, date(2026, 12, 5)) == date(2027, 1, 25)
    assert _due(evidence, date(2027, 1, 31)) == date(2027, 2, 25)
    consequence = evidence.consequence or ""
    assert "art. 42 ust. 12 pkt 2, ust. 12a" in consequence
    assert "domestic rate" in consequence
    what = evidence.provenance.verify or ""
    assert all(a in what for a in ("art. 20 ust. 1", "15th", "Ust. 11", "quarterly"))


def test_ac3_only_pl_overrides() -> None:
    union = {t.code: t for t in TAX_TREATMENTS}
    italy = _variant_of("INTRA_EU_SUPPLY", "IT")
    assert italy.evidence == union["INTRA_EU_SUPPLY"].evidence
    assert italy.evidence is not union["INTRA_EU_SUPPLY"].evidence
    for code in ("EXPORT_EXEMPT", "INTRA_EU_SUPPLY"):
        pl = _variant_of(code, "PL")
        assert pl.evidence is not None
        assert pl.evidence != union[code].evidence
        # Every other field is what the union copy gives.
        copied = _variant(code, "PL", KSEF, KSEF_NOTE)
        assert copied.evidence == union[code].evidence
        assert dataclasses.replace(pl, evidence=copied.evidence) == copied


@pytest.mark.parametrize(
    ("code", "issued", "due"),
    [
        ("EXPORT_EXEMPT", date(2026, 12, 5), date(2027, 1, 25)),
        ("EXPORT_EXEMPT", date(2026, 12, 31), date(2027, 1, 25)),
        ("INTRA_EU_SUPPLY", date(2027, 1, 31), date(2027, 2, 25)),
    ],
)
def test_ac4_task_due_date(code: str, issued: date, due: date) -> None:
    # The #69 path: the seller pack's treatment for the issued invoice, its evidence, and the
    # due day from the invoice's dates (no customs date needed).
    treatment = known_treatment(get_pack("PL"), code, direction=TradeDirection.EXPORT, on=issued)
    assert treatment is not None
    assert treatment.member_state == "PL"
    evidence = treatment.evidence
    assert evidence is not None
    dates = ShipmentDates(issue_date=issued)
    assert evidence_due(evidence, dates, calendar_for("PL", issued)) == due
    assert not waits_for_customs(evidence, dates)
    if code != "EXPORT_EXEMPT":
        return
    plan = EvidencePlan(
        treatment=treatment,
        evidence=evidence,
        verify_note=verify_note(treatment, evidence, None),
        due=due,
        pending=waits_for_customs(evidence, dates),
    )
    names = {"CUSTOMS_DEC": "Customs Declaration", "EXIT_CONFIRMATION": "Customs exit confirmation"}
    detail = task_detail(plan, names)
    assert detail.startswith(
        "Needed: Customs Declaration (CUSTOMS_DEC), Customs exit confirmation (EXIT_CONFIRMATION)."
    )
    assert "If missing: Not reported at 0% for the supply's period" in detail


def test_ac5_pack_contents_clean() -> None:
    assert problems(get_pack("EU")) == []
    assert problems(get_pack("PL")) == []
    for code in ("EXPORT_EXEMPT", "INTRA_EU_SUPPLY"):
        assert set(_evidence(code).codes) <= KNOWN_DOCUMENT_TYPES
    # The register anchors both rules and the quarterly-filer note; nothing is stale.
    _, result, _ = vr.build()
    marked = result.marked_in
    assert "pack data `pack:EU:tax_treatment:EXPORT_EXEMPT:PL:evidence`" in marked.get(
        "EU-PL-EXPORT-EVIDENCE", []
    )
    assert "pack data `pack:EU:tax_treatment:INTRA_EU_SUPPLY:PL:evidence`" in marked.get(
        "EU-PL-INTRA-EVIDENCE", []
    )
    assert "app/packs/eu/pl_evidence.py" in marked.get("EU-PL-QUARTERLY-FILERS", [])
    assert "app/packs/eu/pl_evidence.py" in marked.get("EU-PL-INTRA-EVIDENCE", [])
    assert not [s for s in result.stale if s[0].startswith("EU-PL-")]
    # The PL acceptance case still expects its evidence task, and the pack agrees.
    assert PL_CASE.ci_checks.evidence_task
    assert PL_CASE.pack_facts.treatment_evidence
    pack = get_pack("PL")
    stated: dict[str, Any] = {
        "tax_treatments": [
            {
                "code": t.code,
                "direction": t.direction.value,
                "evidence": None if t.evidence is None else {"documents": list(t.evidence.codes)},
            }
            for t in pack.tax_treatments
        ],
        "document_languages": [],
    }
    assert pack.document_languages == ()
    assert pack_fact_problems(PL_CASE, stated) == []
