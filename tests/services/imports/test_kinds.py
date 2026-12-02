"""The kind specs tie templates to validation (ADR 0106 §6): what a template says is what the
mapper recognises and what the row checks require."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.core import copy
from app.core.integration_constants import (
    REQUIRED_FIELDS,
    REQUIRED_ONE_OF,
    ImportField,
    ImportKind,
    fields_for,
)
from app.services.imports.kinds import EXAMPLE_COMPANY, SPECS, label, note, spec_for
from app.services.imports.links import PartyDirectory, PartyRef
from app.services.imports.mapping import EXACT_CONFIDENCE, match_header
from app.services.imports.values import RowError, check_contact, check_party, check_product
from tests.services.imports.opening_fakes import World

F = ImportField
KINDS = list(ImportKind)

# A directory where the template's example company exists, so the contacts example links.
EXAMPLE_PARTY = PartyRef(uuid.uuid4(), EXAMPLE_COMPANY, None, "DE", ())


def check(kind: ImportKind, values: dict[ImportField, str]) -> list[RowError]:
    if kind is ImportKind.PARTIES:
        return check_party(values).errors
    if kind is ImportKind.PRODUCTS:
        return check_product(values).errors
    if kind is ImportKind.CONTACTS:
        return check_contact(values, PartyDirectory([EXAMPLE_PARTY])).errors
    # Open balances: validated in a workspace where the examples' references exist (being the
    # template's example is checked apart, as for the master-data kinds).
    importer = asyncio.run(World().importer(kind))
    return [e for e in importer.assess(values, 2).errors if e.code != "template_example"]


def example_values(kind: ImportKind) -> dict[ImportField, str]:
    return {f.field: f.example for f in spec_for(kind).fields if f.example}


def test_every_kind_has_a_spec() -> None:
    assert set(SPECS) == set(ImportKind)


@pytest.mark.parametrize("kind", KINDS)
def test_spec_fields_are_the_kinds_fields(kind: ImportKind) -> None:
    fields = [f.field for f in spec_for(kind).fields]
    assert len(fields) == len(set(fields))
    assert set(fields) == fields_for(kind)


@pytest.mark.parametrize("kind", KINDS)
def test_mapping_requirements_come_from_the_constants(kind: ImportKind) -> None:
    spec = spec_for(kind)
    assert spec.mapping_required == REQUIRED_FIELDS[kind]
    assert spec.mapping_one_of == REQUIRED_ONE_OF[kind]
    # What the mapping must include is required on every row too (or one of a group).
    assert spec.mapping_required <= spec.required
    assert spec.row_one_of == spec.mapping_one_of


@pytest.mark.parametrize("kind", KINDS)
def test_every_header_maps_to_its_field_without_ai(kind: ImportKind) -> None:
    for f in spec_for(kind).fields:
        proposal = match_header(label(f.field), kind)
        assert proposal.field is f.field, (kind, label(f.field), proposal)
        assert not proposal.ambiguous
        assert proposal.confidence >= EXACT_CONFIDENCE
        assert not proposal.needs_ai


@pytest.mark.parametrize("kind", KINDS)
def test_every_field_has_a_label_and_a_note(kind: ImportKind) -> None:
    for f in spec_for(kind).fields:
        assert label(f.field)
        assert note(kind, f.field), (kind, f.field)
    assert set(copy.IMPORT_FIELD_NOTES[kind.value]) == {f.value for f in fields_for(kind)}


def test_every_import_field_has_a_label() -> None:
    assert set(copy.IMPORT_FIELD_LABELS) == {f.value for f in ImportField}


@pytest.mark.parametrize("kind", KINDS)
def test_the_example_row_validates_except_for_being_the_example(kind: ImportKind) -> None:
    values = example_values(kind)
    assert check(kind, values) == []
    spec = spec_for(kind)
    assert spec.is_example_row(values)
    changed = {**values, spec.identity: "Someone Else Synthetic"}
    assert not spec.is_example_row(changed)


@pytest.mark.parametrize(
    ("kind", "field"),
    [(k, f.field) for k in KINDS for f in spec_for(k).fields if f.required],
)
def test_blanking_a_required_value_is_a_required_error(
    kind: ImportKind, field: ImportField
) -> None:
    values = example_values(kind)
    values.pop(field)
    errors = check(kind, values)
    assert any(e.field is field and e.code == "required" for e in errors), errors


@pytest.mark.parametrize("kind", KINDS)
def test_optional_values_can_be_left_out(kind: ImportKind) -> None:
    spec = spec_for(kind)
    values = {k: v for k, v in example_values(kind).items() if k in spec.required}
    for group in spec.row_one_of:
        first = sorted(group)[0]
        values[first] = example_values(kind).get(first, "x")
    if kind is ImportKind.CONTACTS:
        values[F.EMAIL] = "someone@buyer.example.com"
    assert check(kind, values) == []


def test_contacts_need_the_company_by_name_or_tax_id() -> None:
    values = example_values(ImportKind.CONTACTS)
    values.pop(F.LEGAL_NAME)
    errors = check(ImportKind.CONTACTS, values)
    assert [(e.field, e.code) for e in errors] == [(F.LEGAL_NAME, "required")]


def test_label_of_no_field_is_empty() -> None:
    assert label(None) == ""
