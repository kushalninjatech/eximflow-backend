"""What the checklist reads beyond the rule packs (ADRs 0090, 0091, 0093): per-container VGM
coverage, transport documents as facts and the customer's document rules as a `buyer` pack."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.core.rules_constants import RequirementLevel, RequirementStage, RuleProvider
from app.core.shipment_constants import RequiredDocStatus
from app.models.party_document_requirement import PartyDocumentRequirement
from app.repositories.shipment_requirement import (
    TRANSPORT_AS_DOCUMENT,
    DocumentFact,
    RequirementFact,
)
from app.rules.requirements import ShipmentFacts, required_documents
from app.services.shipments.requirements import (
    BUYER_PACK,
    buyer_instructions,
    buyer_note,
    buyer_pack,
    document_status,
    with_vgm_coverage,
)

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def doc(code: str, status: str) -> DocumentFact:
    return DocumentFact(uuid.uuid4(), code, status, T0)


# ---------------------------------------------------------------- VGM per container


def test_no_per_container_declarations_keeps_the_documents() -> None:
    docs = [doc("VGM", "approved"), doc("CI", "draft")]
    assert with_vgm_coverage(docs, None) == docs


def test_vgm_is_as_far_as_the_least_advanced_container() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    docs = [doc("VGM", "approved"), doc("CI", "draft")]
    out = with_vgm_coverage(docs, [(a, "approved"), (b, "in_review")])
    vgm = [d for d in out if d.document_type_code == "VGM"]
    assert len(vgm) == 1
    assert vgm[0].id == b
    assert document_status("VGM", out) == (RequiredDocStatus.IN_REVIEW, b)
    assert any(d.document_type_code == "CI" for d in out)


def test_a_container_without_a_vgm_keeps_it_missing() -> None:
    out = with_vgm_coverage([doc("VGM", "approved")], [(uuid.uuid4(), "approved"), (None, None)])
    assert document_status("VGM", out)[0] is RequiredDocStatus.MISSING


def test_no_live_containers_means_no_vgm_document() -> None:
    out = with_vgm_coverage([doc("VGM", "approved")], [])
    assert document_status("VGM", out)[0] is RequiredDocStatus.MISSING


# ---------------------------------------------------------------- transport documents


def test_transport_documents_count_as_documents_of_their_type() -> None:
    assert TRANSPORT_AS_DOCUMENT == {
        "draft": "in_review",
        "draft_approved": "in_review",
        "issued": "issued",
        "released": "issued",
    }
    draft = RequirementFact(None, "BL", TRANSPORT_AS_DOCUMENT["draft"], T0)
    assert document_status("BL", [draft]) == (RequiredDocStatus.IN_REVIEW, None)
    issued = RequirementFact(None, "BL", TRANSPORT_AS_DOCUMENT["issued"], T0)
    assert document_status("BL", [draft, issued])[0] is RequiredDocStatus.APPROVED


# ---------------------------------------------------------------- buyer rules


def rule(code: str = "COO", **kw: object) -> PartyDocumentRequirement:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "party_id": uuid.uuid4(),
        "document_type_code": code,
        "level": RequirementLevel.MANDATORY.value,
        "needed_by_stage": RequirementStage.DOCS.value,
        "provider": RuleProvider.SELLER.value,
        "lead_time_days": None,
        "originals": 3,
        "copies": 2,
        "legalisation": "embassy",
        "wording": "Origin: India",
        "labelling": None,
        "notes": None,
        "conditions": {},
        "is_active": True,
    }
    base.update(kw)
    return PartyDocumentRequirement(**base)


FACTS = ShipmentFacts(origin_country="IN", destination_country="AE")


def test_buyer_rules_become_a_global_pack_that_leads() -> None:
    pack = buyer_pack([rule()])
    assert pack is not None
    assert pack.pack_code == BUYER_PACK
    assert pack.jurisdiction == "_global"
    spec = pack.rules[0]
    assert spec.priority == 0
    assert spec.rule_key.startswith("buyer.")
    docs = required_documents(FACTS, [pack])
    assert [d.document_type_code for d in docs] == ["COO"]
    assert docs[0].notes == [
        "3 original(s), 2 copy(ies) · legalised: Embassy · wording: Origin: India"
    ]
    assert docs[0].reasons[0].pack_code == BUYER_PACK


def test_buyer_rule_conditions_apply() -> None:
    sea_only = rule(conditions={"transport_modes": ["air"]})
    pack = buyer_pack([sea_only])
    assert pack is not None
    assert required_documents(FACTS, [pack]) == []


def test_a_rule_with_broken_conditions_is_left_out() -> None:
    assert buyer_pack([rule(conditions={"incoterms": ["XYZ"]})]) is None
    assert buyer_pack([]) is None


def test_note_and_instructions() -> None:
    plain = rule(originals=None, copies=None, legalisation="none", wording=None)
    assert buyer_note(plain) is None
    labelled = rule(originals=None, copies=None, legalisation=None, wording=None, labelling="UN")
    assert buyer_note(labelled) == "labelling: UN"
    r = rule()
    assert buyer_instructions(r) == {
        "rule_id": str(r.id),
        "originals": 3,
        "copies": 2,
        "legalisation": "embassy",
        "wording": "Origin: India",
        "labelling": None,
        "notes": None,
    }
