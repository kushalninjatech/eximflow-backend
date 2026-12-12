"""Destination requirements (#128, ADR 0285): rule kinds for references, registrations and
printed statements; their validation, row codes, effective dates and fact status; the per-kind
statuses; holding derived moves back at a blocked checkpoint; statements on rendered documents.
Hermetic (no database)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from pydantic import ValidationError

import app.rules.requirements as engine
from app.core.compose_constants import ComposeDocType
from app.core.rules_constants import FactStatus, RequirementKind, RequirementStage
from app.core.shipment_constants import (
    DocumentsState,
    MoneyState,
    OpsState,
    RegulatoryState,
    RequiredDocStatus,
    ShipmentStatus,
    Track,
    TrackChangeSource,
)
from app.core.shipment_status import TrackSnapshot, checkpoint
from app.models.rule_pack import DocRequirementRule
from app.models.shipment_requirement import ShipmentDocRequirement
from app.repositories.shipment_requirement import RequirementFact
from app.rules.requirements import (
    PackSnapshot,
    RequiredDocument,
    RuleSpec,
    ShipmentFacts,
    check_reference_pattern,
    code_collisions,
    derived_code,
    pack_problems,
    required_documents,
)
from app.rules.starter import starter_packs, starter_snapshots
from app.services.compose.context import RequirementStatementSnap, build_view
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context
from app.services.rule_pack_service import rule_columns, rule_spec
from app.services.shipments import tracks
from app.services.shipments.coordinator import hold_back
from app.services.shipments.requirements import (
    Blocker,
    is_open,
    live_status,
    registration_key,
)

ACID: dict[str, Any] = {
    "rule_key": "eg.acid",
    "name": "EG: Advance Cargo Information (ACID) before shipment",
    "requirement_kind": "reference",
    "reference_label": "ACID",
    "reference_pattern": "^[0-9]{19}$",
    "side": "destination",
    "provider": "buyer",
    "needed_by_stage": "booking",
    "blocks_stage": "docs",
    "status": "to_verify",
    "verify": "ACID length and who obtains it (importer via Nafeza) - confirm with an EG broker",
    "source_citation": "https://www.nafeza.gov.eg/ (to verify)",
}
GACC: dict[str, Any] = {
    "rule_key": "cn.gacc",
    "name": "CN: GACC overseas manufacturer registration",
    "requirement_kind": "registration",
    "registration_type": "gacc",
    "side": "destination",
    "provider": "seller",
    "needed_by_stage": "planning",
}
ISPM: dict[str, Any] = {
    "rule_key": "au.packaging.statement",
    "name": "AU: packaging declaration on the invoice",
    "requirement_kind": "statement",
    "statement_text": "No timber packaging or dunnage was used in this consignment.",
    "statement_documents": ["ci", "PL"],
    "side": "destination",
    "provider": "seller",
    "needed_by_stage": "docs",
}


def spec(base: dict[str, Any], **overrides: Any) -> RuleSpec:
    return RuleSpec.model_validate({**base, **overrides})


def facts(**overrides: Any) -> ShipmentFacts:
    base: dict[str, Any] = {
        "origin_country": "IN",
        "destination_country": "EG",
        "transport_mode": "sea",
        "incoterm": "CIF",
        "payment_method": "advance",
    }
    return ShipmentFacts.model_validate({**base, **overrides})


def pack(*rules: RuleSpec, jurisdiction: str = "EG", code: str = "EG") -> PackSnapshot:
    return PackSnapshot(pack_code=code, jurisdiction=jurisdiction, rules=list(rules))


def by_code(docs: list[RequiredDocument]) -> dict[str, RequiredDocument]:
    return {d.document_type_code: d for d in docs}


# ---------------------------------------------------------------- AC1: existing packs


def test_ac1_every_starter_pack_still_loads_as_document_rules() -> None:
    packs = starter_packs()
    assert packs
    for p in packs:
        assert pack_problems(p.rules, p.dependencies) == []
        for rule in p.rules:
            assert rule.status is FactStatus.TO_VERIFY
            # Reference and registration rules (#132 on) derive their row code (#128).
            if rule.requirement_kind is RequirementKind.DOCUMENT:
                assert rule.document_type_code is not None
                assert rule.row_code == rule.document_type_code


def test_ac1_a_document_rule_without_the_new_fields_is_unchanged() -> None:
    rule = RuleSpec.model_validate(
        {
            "rule_key": "x.ci",
            "name": "Commercial invoice",
            "document_type_code": "ci",
            "provider": "seller",
            "needed_by_stage": "docs",
        }
    )
    assert rule.document_type_code == "CI"
    assert (rule.blocks_stage, rule.effective_from, rule.verify) == (None, None, None)
    doc = required_documents(facts(), [pack(rule, jurisdiction="_global", code="_global")])[0]
    assert (doc.document_type_code, doc.name) == ("CI", "Commercial invoice")
    assert doc.requirement_kind is RequirementKind.DOCUMENT


def test_ac1_starter_documents_are_the_same_with_and_without_a_date() -> None:
    undated = required_documents(facts(destination_country="DE"), starter_snapshots())
    dated = required_documents(
        facts(destination_country="DE", on_date=date(2026, 12, 3)), starter_snapshots()
    )
    assert [d.document_type_code for d in dated] == [d.document_type_code for d in undated]


# ---------------------------------------------------------------- validation


def test_a_document_rule_needs_a_document_type() -> None:
    with pytest.raises(ValidationError, match="needs a document type code"):
        RuleSpec.model_validate(
            {"rule_key": "x.y", "name": "x", "provider": "seller", "needed_by_stage": "docs"}
        )


@pytest.mark.parametrize("base", [ACID, GACC, ISPM])
def test_other_kinds_name_no_document_type(base: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="Only document rules"):
        spec(base, document_type_code="CI")


@pytest.mark.parametrize(
    ("base", "missing"),
    [
        (ACID, "reference_label"),
        (GACC, "registration_type"),
        (ISPM, "statement_text"),
        (ISPM, "statement_documents"),
    ],
)
def test_each_kind_needs_its_fields(base: dict[str, Any], missing: str) -> None:
    data = {k: v for k, v in base.items() if k != missing}
    with pytest.raises(ValidationError, match=f"needs {missing}"):
        RuleSpec.model_validate(data)


@pytest.mark.parametrize(
    ("base", "field", "value"),
    [
        (GACC, "reference_label", "ACID"),
        (ISPM, "reference_pattern", "^x$"),
        (ACID, "registration_type", "GACC"),
        (ACID, "statement_text", "x"),
        (GACC, "statement_documents", ["CI"]),
    ],
)
def test_fields_of_another_kind_are_refused(base: dict[str, Any], field: str, value: Any) -> None:
    with pytest.raises(ValidationError, match=f"{field} is only for"):
        spec(base, **{field: value})


def test_a_reference_pattern_must_compile() -> None:
    with pytest.raises(ValidationError, match="isn't a valid regular expression"):
        spec(ACID, reference_pattern="^[0-9{19}$")


@pytest.mark.parametrize("pattern", ["(a+)+$", r"(\d+)*x", "(a{2,})*", "(x+){2,5}"])
def test_a_reference_pattern_that_can_backtrack_forever_is_refused(pattern: str) -> None:
    with pytest.raises(ValueError, match="repeats a group"):
        check_reference_pattern(pattern)


@pytest.mark.parametrize("pattern", ["^[0-9]{19}$", "([0-9]{3})+", "(ab)+", r"^[A-Z]{2}\d{6}$"])
def test_ordinary_reference_patterns_are_accepted(pattern: str) -> None:
    check_reference_pattern(pattern)


def test_ac6_verified_needs_an_https_citation() -> None:
    with pytest.raises(ValidationError, match="https://"):
        spec(ACID, status="verified", source_citation="Nafeza portal")
    with pytest.raises(ValidationError, match="https://"):
        spec(ACID, status="verified", source_citation=None)
    with pytest.raises(ValidationError, match="https://"):
        spec(ACID, status="verified", source_citation="http://www.nafeza.gov.eg/")
    ok = spec(ACID, status="verified", source_citation="https://www.nafeza.gov.eg/en/acid")
    assert ok.status is FactStatus.VERIFIED


def test_ac6_to_verify_is_the_default_and_needs_no_citation() -> None:
    rule = spec(GACC)
    assert rule.status is FactStatus.TO_VERIFY
    assert rule.source_citation is None


def test_effective_to_cannot_precede_effective_from() -> None:
    with pytest.raises(ValidationError, match="before it starts"):
        spec(ACID, effective_from=date(2027, 1, 1), effective_to=date(2026, 12, 31))


# ---------------------------------------------------------------- row codes and collisions


def test_row_codes_are_derived_upper_case_and_32_characters() -> None:
    assert spec(ACID).row_code == "REF_ACID"
    assert spec(ACID, reference_label="Form M / PAAR no.").row_code == "REF_FORM_M___PAAR_NO_"
    assert spec(GACC).registration_type == "GACC"
    assert spec(GACC).row_code == "REG_GACC"
    assert spec(ISPM).row_code == "STMT_AU_PACKAGING_STATEMENT"
    long = spec(ACID, reference_label="Due diligence statement reference number").row_code
    assert long == "REF_DUE_DILIGENCE_STATEMENT_REFE"
    assert len(long) == 32
    assert derived_code("REF", "é-1") == "REF___1"


def test_rules_asking_for_the_same_reference_merge_without_a_collision() -> None:
    a = spec(ACID)
    b = spec(ACID, rule_key="eg.acid.air", blocks_stage="booking", priority=200)
    assert code_collisions([a, b]) == []
    doc = by_code(required_documents(facts(), [pack(a, b)]))["REF_ACID"]
    assert [h.rule_key for h in doc.reasons] == ["eg.acid", "eg.acid.air"]
    # The strictest checkpoint of the rules that fired.
    assert doc.blocks_stage is RequirementStage.BOOKING


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (
            spec(ACID, reference_label="A-CID"),
            spec(ACID, rule_key="eg.acid2", reference_label="A CID"),
        ),
        (
            spec(ACID, reference_label="ACID no."),
            spec(ACID, rule_key="eg.acid3", reference_label="ACID-no."),
        ),
        (
            spec(ISPM),
            spec(ISPM, rule_key="au-packaging-statement"),
        ),
        (
            spec(ACID),
            RuleSpec.model_validate(
                {
                    "rule_key": "eg.doc",
                    "name": "x",
                    "document_type_code": "REF_ACID",
                    "provider": "seller",
                    "needed_by_stage": "docs",
                }
            ),
        ),
    ],
)
def test_two_things_with_one_code_are_a_pack_validation_error(
    first: RuleSpec, second: RuleSpec
) -> None:
    problems = pack_problems([first, second], [])
    assert len(problems) == 1
    assert first.rule_key in problems[0]
    assert second.rule_key in problems[0]
    assert first.row_code in problems[0]


def test_labels_differing_only_in_case_are_one_reference() -> None:
    assert code_collisions([spec(ACID), spec(ACID, rule_key="eg.b", reference_label="acid")]) == []


# ---------------------------------------------------------------- engine


def test_ac2_a_reference_rule_fires_on_an_in_to_eg_shipment() -> None:
    docs = by_code(required_documents(facts(), [pack(spec(ACID))]))
    acid = docs["REF_ACID"]
    assert acid.requirement_kind is RequirementKind.REFERENCE
    assert acid.name == ACID["name"]
    assert (acid.reference_label, acid.reference_pattern) == ("ACID", "^[0-9]{19}$")
    assert acid.blocks_stage is RequirementStage.DOCS
    assert acid.needed_by_stage is RequirementStage.BOOKING
    assert acid.provider.value == "buyer"  # an export: the buyer
    assert acid.reasons[0].matched[0] == "destination is EG"
    # Not on a lane into another country.
    assert "REF_ACID" not in by_code(
        required_documents(facts(destination_country="DE"), [pack(spec(ACID))])
    )


def test_registration_and_statement_rules_fire_with_their_fields() -> None:
    docs = by_code(
        required_documents(
            facts(destination_country="CN"),
            [pack(spec(GACC), jurisdiction="CN", code="CN")],
        )
    )
    assert docs["REG_GACC"].registration_type == "GACC"
    assert docs["REG_GACC"].provider.value == "us"
    docs = by_code(
        required_documents(
            facts(destination_country="AU"), [pack(spec(ISPM), jurisdiction="AU", code="AU")]
        )
    )
    statement = docs["STMT_AU_PACKAGING_STATEMENT"]
    assert statement.statement_text == ISPM["statement_text"]
    assert statement.statement_documents == ["CI", "PL"]


def test_ac6_to_verify_rules_carry_verify_into_fact_verify() -> None:
    acid = by_code(required_documents(facts(), [pack(spec(ACID))]))["REF_ACID"]
    assert acid.fact_status is FactStatus.TO_VERIFY
    assert acid.fact_verify == ACID["verify"]
    verified = spec(ACID, status="verified", verify=None)
    acid = by_code(required_documents(facts(), [pack(verified)]))["REF_ACID"]
    assert (acid.fact_status, acid.fact_verify) == (FactStatus.VERIFIED, None)
    # Stored as the rule's fact columns, and read back the same.
    columns = rule_columns(spec(ACID))
    assert (columns["fact_status"], columns["fact_verify"]) == ("to_verify", ACID["verify"])


@pytest.mark.parametrize(
    ("effective_from", "effective_to", "on", "fires"),
    [
        (date(2027, 1, 1), None, date(2026, 12, 31), False),  # not yet in force on the ETD
        (date(2027, 1, 1), None, date(2027, 1, 1), True),
        (None, date(2026, 6, 30), date(2026, 7, 1), False),  # no longer in force
        (None, date(2026, 6, 30), date(2026, 6, 30), True),
        (date(2027, 1, 1), None, None, True),  # no date: every rule
    ],
)
def test_ac7_effective_dates(
    effective_from: date | None, effective_to: date | None, on: date | None, fires: bool
) -> None:
    rule = spec(ACID, effective_from=effective_from, effective_to=effective_to)
    docs = by_code(required_documents(facts(on_date=on), [pack(rule)]))
    assert ("REF_ACID" in docs) is fires


def test_ac1b_every_field_round_trips_through_the_stored_columns() -> None:
    for rule in (
        spec(ACID, effective_from=date(2027, 1, 1), effective_to=date(2027, 12, 31)),
        spec(GACC, status="verified", source_citation="https://example.org/gacc"),
        spec(ISPM),
    ):
        row = DocRequirementRule(rule_pack_version_id=uuid.uuid4(), **rule_columns(rule))
        assert rule_spec(row) == rule


def test_a_rule_stored_before_kinds_reads_back_as_to_verify() -> None:
    row = DocRequirementRule(
        rule_key="x.ci",
        name="Commercial invoice",
        document_type_code="CI",
        side="any",
        conditions={},
        provider="seller",
        needed_by_stage="docs",
        level="mandatory",
        lead_time_days=None,
        priority=100,
        note=None,
        source_citation=None,
        is_active=True,
        requirement_kind="document",
        statement_documents=[],
        fact_status=None,
    )
    rule = rule_spec(row)
    assert rule.status is FactStatus.TO_VERIFY
    assert rule.requirement_kind is RequirementKind.DOCUMENT


# ---------------------------------------------------------------- statuses per kind

AT = datetime(2026, 12, 1, tzinfo=UTC)


def row(kind: RequirementKind, code: str, **values: Any) -> ShipmentDocRequirement:
    values.setdefault("waived_reason", None)
    return ShipmentDocRequirement(document_type_code=code, requirement_kind=kind.value, **values)


def test_a_reference_is_received_once_recorded() -> None:
    r = row(RequirementKind.REFERENCE, "REF_ACID")
    assert live_status(r, []) == (RequiredDocStatus.MISSING, None)
    assert is_open(r, RequiredDocStatus.MISSING)
    r.reference_value = "1" * 19
    assert live_status(r, []) == (RequiredDocStatus.RECEIVED, None)
    assert not is_open(r, RequiredDocStatus.RECEIVED)


def test_a_statement_is_always_received() -> None:
    r = row(RequirementKind.STATEMENT, "STMT_X")
    assert live_status(r, []) == (RequiredDocStatus.RECEIVED, None)


def test_a_registration_is_received_with_a_registration_fact() -> None:
    r = row(RequirementKind.REGISTRATION, "REG_GACC")
    assert live_status(r, []) == (RequiredDocStatus.MISSING, None)
    doc = uuid.uuid4()
    fact = RequirementFact(doc, "REG_GACC", "draft", AT)
    assert live_status(r, [fact]) == (RequiredDocStatus.RECEIVED, doc)


def test_a_waiver_closes_every_kind_and_documents_still_need_approval() -> None:
    r = row(RequirementKind.REFERENCE, "REF_ACID", waived_reason="Importer files it")
    assert live_status(r, [])[0] is RequiredDocStatus.WAIVED
    assert not is_open(r, RequiredDocStatus.WAIVED)
    d = row(RequirementKind.DOCUMENT, "CI")
    assert is_open(d, RequiredDocStatus.RECEIVED)
    assert not is_open(d, RequiredDocStatus.APPROVED)


def test_registration_types_compare_by_code() -> None:
    assert registration_key(" gacc ") == registration_key("GACC")
    assert registration_key("FDA food facility") == "FDA_FOOD_FACILITY"


# ---------------------------------------------------------------- holding derived moves back


def snapshot(**states: Any) -> TrackSnapshot:
    base: dict[str, Any] = {
        "status": ShipmentStatus.OPEN,
        "ops": OpsState.BOOKED,
        "documents": DocumentsState.IN_PROGRESS,
        "money": MoneyState.NOT_INVOICED,
        "regulatory": RegulatoryState.NOT_STARTED,
    }
    return TrackSnapshot(**{**base, **states})


DOCS = (Blocker("REF_ACID", "ACID", RequirementStage.DOCS),)


def test_a_derived_move_into_customs_is_held_at_docs() -> None:
    s = snapshot()
    facts_ = tracks.TrackFacts(snapshot=s, customs_filed=True, required_documents=1)
    moves = tracks.derive(facts_)
    assert [(m.track, m.to_state) for m in moves] == [
        (Track.DOCUMENTS, "approved"),
        (Track.REGULATORY, "filed"),
    ]
    assert checkpoint(tracks.apply_moves(s, moves)) is RequirementStage.CUSTOMS
    # The documents still move (the checkpoint stays at docs); the filing is held back.
    assert hold_back(facts_, moves, DOCS) == moves[:1]


def test_moves_that_stay_within_the_checkpoint_go_ahead() -> None:
    s = snapshot(ops=OpsState.PLANNING, documents=DocumentsState.NOT_STARTED)
    facts_ = tracks.TrackFacts(
        snapshot=s, line_count=1, has_confirmed_booking=True, documents_started=1
    )
    moves = tracks.derive(facts_)
    assert checkpoint(tracks.apply_moves(s, moves)) is RequirementStage.DOCS
    assert hold_back(facts_, moves, DOCS) == moves


def test_a_long_derived_move_is_shortened_not_dropped() -> None:
    # Milestones prove the cargo sailed, but customs isn't cleared: ops goes as far as it can
    # (gated in) without taking the checkpoint past docs; regulatory stays.
    s = snapshot()
    facts_ = tracks.TrackFacts(
        snapshot=s,
        milestones_done=frozenset({tracks.M.GATE_IN, tracks.M.CUSTOMS_CLEARED, tracks.M.SAILED}),
    )
    moves = tracks.derive(facts_)
    assert checkpoint(tracks.apply_moves(s, moves)) is RequirementStage.AT_SEA
    held = hold_back(facts_, moves, DOCS)
    assert [(m.track, m.from_state, m.to_state) for m in held] == [
        (Track.OPS, "booked", "gated_in")
    ]
    assert held[0].source is TrackChangeSource.DERIVED
    assert checkpoint(tracks.apply_moves(s, held)) is RequirementStage.DOCS


def test_a_shipment_already_past_the_stage_is_held_where_it_is() -> None:
    s = snapshot(regulatory=RegulatoryState.FILED)
    facts_ = tracks.TrackFacts(
        snapshot=s, customs_filed=True, milestones_done=frozenset({tracks.M.CUSTOMS_CLEARED})
    )
    moves = tracks.derive(facts_)
    assert checkpoint(tracks.apply_moves(s, moves)) is RequirementStage.CUSTOMS
    assert hold_back(facts_, moves, DOCS) == moves  # cleared is still customs
    sailing = tracks.TrackFacts(
        snapshot=snapshot(regulatory=RegulatoryState.CLEARED),
        milestones_done=frozenset({tracks.M.CUSTOMS_CLEARED, tracks.M.SAILED}),
    )
    moves = tracks.derive(sailing)
    assert any(m.to_state == "sailed" for m in moves)
    held = hold_back(sailing, moves, DOCS)
    assert all(m.to_state != "sailed" for m in held)
    assert checkpoint(tracks.apply_moves(sailing.snapshot, held)) is RequirementStage.CUSTOMS


# ---------------------------------------------------------------- AC5: statements print


@pytest.mark.parametrize(
    ("doc_type", "printed"),
    [(ComposeDocType.CI, True), (ComposeDocType.PL, True), (ComposeDocType.SI, False)],
)
def test_ac5_a_statement_prints_on_the_listed_documents(
    doc_type: ComposeDocType, printed: bool
) -> None:
    ctx = sample_context(doc_type)
    text = "No timber packaging or dunnage was used in this consignment."
    master = ctx.master.model_copy(
        update={
            "requirement_statements": [
                RequirementStatementSnap(
                    code="STMT_AU_PACKAGING", text=text, document_types=["CI", "PL"]
                ),
                RequirementStatementSnap(code="STMT_OTHER", text="Other.", document_types=["COO"]),
            ]
        }
    )
    view = build_view(ctx.model_copy(update={"master": master}))
    html = render(builtin(doc_type).source, view)
    assert (text in html) is printed
    assert "Other." not in html


def test_without_statements_the_documents_render_as_before() -> None:
    ctx = sample_context(ComposeDocType.CI)
    view = build_view(ctx)
    assert view["doc"]["statements"] == []
    assert 'class="statement"' not in render(builtin(ComposeDocType.CI).source, view)


# ---------------------------------------------------------------- review round: codes across packs


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **values: Any) -> None:
        self.calls.append((event, values))


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    recorder = _Recorder()
    monkeypatch.setattr(engine, "_log", recorder)
    return recorder


def test_a_document_code_another_packs_rule_derives_stays_a_document(logged: _Recorder) -> None:
    """Packs are validated one at a time: a workspace pack's document type `REF_ACID` and a
    destination pack's ACID reference still meet on one row. The row stays a document (even
    when the reference rule leads), the reference rule is left out, and it is logged."""
    document = RuleSpec.model_validate(
        {
            "rule_key": "ws.ref_doc",
            "name": "x",
            "document_type_code": "REF_ACID",
            "provider": "seller",
            "needed_by_stage": "docs",
            "priority": 500,
        }
    )
    reference = spec(ACID, priority=1)
    docs = by_code(
        required_documents(facts(), [pack(reference), pack(document, jurisdiction="EG", code="WS")])
    )
    row = docs["REF_ACID"]
    assert row.requirement_kind is RequirementKind.DOCUMENT
    assert (row.reference_label, row.reference_pattern, row.blocks_stage) == (None, None, None)
    assert [h.rule_key for h in row.reasons] == ["ws.ref_doc"]
    assert logged.calls == [
        (
            "requirement_code_collision",
            {
                "code": "REF_ACID",
                "kind": "document",
                "rules": ["eg.acid", "ws.ref_doc"],
                "dropped": ["eg.acid"],
            },
        )
    ]


def test_two_spellings_of_a_label_in_two_packs_merge_and_are_logged(logged: _Recorder) -> None:
    first = spec(ACID, reference_label="A-CID")
    second = spec(
        ACID,
        rule_key="ws.acid",
        reference_label="A CID",
        reference_pattern="^[0-9]+$",
        priority=200,
    )
    docs = by_code(required_documents(facts(), [pack(first), pack(second, code="WS")]))
    row = docs["REF_A_CID"]
    assert row.requirement_kind is RequirementKind.REFERENCE
    # The leading rule's label and pattern; both rules listed.
    assert (row.reference_label, row.reference_pattern) == ("A-CID", "^[0-9]{19}$")
    assert [h.rule_key for h in row.reasons] == ["eg.acid", "ws.acid"]
    assert [(e, v["dropped"]) for e, v in logged.calls] == [("requirement_code_collision", [])]


def test_rules_asking_for_the_same_thing_across_packs_log_nothing(logged: _Recorder) -> None:
    other = spec(ACID, rule_key="ws.acid", reference_label="acid")
    required_documents(facts(), [pack(spec(ACID)), pack(other, code="WS")])
    assert logged.calls == []
