"""Evidence rules with alternatives (#511): the task's text and the read models. Synthetic rules
only, plus a read of every real pack (whose rules have no alternatives yet)."""

from __future__ import annotations

from datetime import date

from app.packs.facts import (
    Deadline,
    Destination,
    EvidenceRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    verified,
)
from app.packs.registry import PACKS
from app.services import pack_facts
from app.services.invoice_tax import service as invoice_tax_service
from app.services.invoice_tax.evidence import EvidencePlan, task_detail

SOURCE = verified("https://example.test/synthetic-vat-notice")
TODAY = date(2026, 12, 10)
NAMES = {"CUSTOMS_DEC": "Customs Declaration", "BL": "Bill of Lading", "AWB": "Air Waybill"}


def rule(
    documents: tuple[str, ...] = ("CUSTOMS_DEC",),
    any_of: tuple[tuple[str, ...], ...] = (("BL",), ("AWB",)),
) -> EvidenceRule:
    return EvidenceRule(
        documents=documents,
        any_of=any_of,
        deadline=Deadline(start=StartEvent.INVOICE_DATE, months=3, rule="Within three months"),
        consequence="Charge VAT at the standard rate.",
        provenance=SOURCE,
    )


def treatment(evidence: EvidenceRule) -> TaxTreatment:
    return TaxTreatment(
        code="SYN_ZERO_RATED",
        name="Synthetic export, zero-rated",
        applies_when="Goods leave the country",
        legal_basis="Synthetic VAT Act s.1",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=evidence,
        provenance=SOURCE,
    )


def plan(evidence: EvidenceRule) -> EvidencePlan:
    return EvidencePlan(
        treatment=treatment(evidence),
        evidence=evidence,
        verify_note=None,
        due=date(2027, 3, 10),
        pending=False,
    )


def test_ac4_detail_lists_alternatives() -> None:
    detail = task_detail(plan(rule()), NAMES)
    assert detail == (
        "Needed: Customs Declaration (CUSTOMS_DEC). And one of: Bill of Lading (BL); or Air "
        "Waybill (AWB). If missing: Charge VAT at the standard rate."
    )

    only = task_detail(plan(rule((), (("CUSTOMS_DEC", "BL"), ("AWB", "COO")))), NAMES)
    assert only.startswith(
        "Needed, one of: Customs Declaration (CUSTOMS_DEC) + Bill of Lading (BL); or Air Waybill "
        "(AWB) + COO. If missing:"
    )
    assert "Needed:" not in only
    assert "And one of" not in only


def test_ac4_detail_without_alternatives_is_unchanged() -> None:
    detail = task_detail(plan(rule(("CUSTOMS_DEC", "BL"), ())), NAMES)
    assert detail == (
        "Needed: Customs Declaration (CUSTOMS_DEC), Bill of Lading (BL). If missing: Charge VAT "
        "at the standard rate."
    )


def test_ac5_reads_carry_any_of() -> None:
    evidence = rule()
    option = invoice_tax_service._evidence(evidence)
    assert option.documents == ["CUSTOMS_DEC"]
    assert option.any_of == [["BL"], ["AWB"]]
    assert option.due == "P3M"
    no_deadline = EvidenceRule(documents=("CI",), any_of=(("BL", "COO"),), provenance=SOURCE)
    assert invoice_tax_service._evidence(no_deadline).any_of == [["BL", "COO"]]

    read = pack_facts.tax_treatment(treatment(evidence), TODAY).evidence
    assert read is not None
    assert read.documents == ["CUSTOMS_DEC"]
    assert read.any_of == [["BL"], ["AWB"]]
    assert read.model_dump()["any_of"] == [["BL"], ["AWB"]]

    # Today's rules (documents only) read an empty list.
    plain = EvidenceRule(documents=("CUSTOMS_DEC", "BL"), provenance=SOURCE)
    assert invoice_tax_service._evidence(plain).any_of == []
    plain_read = pack_facts.tax_treatment(treatment(plain), TODAY).evidence
    assert plain_read is not None
    assert plain_read.any_of == []


def test_ac5_every_real_pack_reads_its_alternatives() -> None:
    seen = 0
    for pack in PACKS.values():
        for t in pack.tax_treatments:
            if t.evidence is None:
                continue
            seen += 1
            expected = [list(o) for o in t.evidence.any_of]
            assert invoice_tax_service._evidence(t.evidence).any_of == expected
            read = pack_facts.tax_treatment(t, TODAY).evidence
            assert read is not None
            assert read.any_of == expected
    assert seen > 0
