"""Contacts import (ADR 0107): linking rows to existing parties, contact values, duplicates and
column mapping. All companies, people and numbers are synthetic."""

from __future__ import annotations

import uuid

import pytest

from app.core.integration_constants import ImportField, ImportKind
from app.services.imports.dedupe import contact_key, find_contact_duplicate
from app.services.imports.importers import duplicate_reason
from app.services.imports.links import PartyDirectory, PartyRef, exact_name
from app.services.imports.mapping import deterministic_proposal, match_header
from app.services.imports.values import PartyLink, RowError, check_contact

F = ImportField
C = ImportKind.CONTACTS

RHEIN = PartyRef(uuid.uuid4(), "Rhein Chemie Synthetic GmbH", "Rhein", "DE", ("DE811111111",))
GLOBAL_AE = PartyRef(uuid.uuid4(), "Global Trading Synthetic LLC", None, "AE", ())
GLOBAL_IN = PartyRef(
    uuid.uuid4(), "Global Trading Synthetic Pvt Ltd", None, "IN", ("27AAAAA0000A1Z5",)
)
OLD = PartyRef(uuid.uuid4(), "Old Mill Synthetic Ltd", None, "GB", (), archived=True)
DIRECTORY = PartyDirectory([RHEIN, GLOBAL_AE, GLOBAL_IN, OLD])


def resolve(name: str | None = None, tax_id: str | None = None, country: str | None = None):  # type: ignore[no-untyped-def]
    return DIRECTORY.resolve(name=name, tax_id=tax_id, country=country)


# ---------------------------------------------------------------- links


@pytest.mark.parametrize(
    "name",
    ["Rhein Chemie Synthetic GmbH", "  rhein   chemie synthetic gmbh ", "Rhein", "RHEIN"],
)
def test_exact_legal_or_short_name_links(name: str) -> None:
    link = resolve(name)
    assert isinstance(link, PartyLink)
    assert (link.party_id, link.country, link.label) == (RHEIN.id, "DE", RHEIN.legal_name)


@pytest.mark.parametrize("name", ["Rhein Chemie Synthetic", "Rhein-Chemie Synthetic G.m.b.H."])
def test_name_without_legal_form_links(name: str) -> None:
    link = resolve(name)
    assert isinstance(link, PartyLink)
    assert link.party_id == RHEIN.id


def test_tax_id_wins_over_the_name() -> None:
    link = resolve("Some Other Name", tax_id="de 811 111 111")
    assert isinstance(link, PartyLink)
    assert link.party_id == RHEIN.id


def test_same_name_in_two_countries_is_ambiguous_until_the_country_says() -> None:
    error = resolve("Global Trading Synthetic")
    assert isinstance(error, RowError)
    assert (error.field, error.code) == (F.LEGAL_NAME, "party_ambiguous")
    assert error.message == (
        "2 companies match 'Global Trading Synthetic'. Add the tax ID or the country to choose one."
    )
    link = resolve("Global Trading Synthetic", country="IN")
    assert isinstance(link, PartyLink)
    assert link.party_id == GLOBAL_IN.id


def test_no_match_is_not_found_and_never_fuzzy() -> None:
    error = resolve("Rhein Chemi Synthetic GmbH")
    assert isinstance(error, RowError)
    assert (error.field, error.code) == (F.LEGAL_NAME, "party_not_found")
    assert error.message == "No company in your parties matches 'Rhein Chemi Synthetic GmbH'."
    by_tax = resolve(tax_id="DE999")
    assert isinstance(by_tax, RowError)
    assert (by_tax.field, by_tax.code) == (F.TAX_ID, "party_not_found")


def test_a_country_that_rules_out_the_name_is_not_found() -> None:
    error = resolve("Rhein", country="FR")
    assert isinstance(error, RowError)
    assert error.code == "party_not_found"


def test_archived_party_is_named_as_archived() -> None:
    error = resolve("Old Mill Synthetic Ltd")
    assert isinstance(error, RowError)
    assert error.code == "party_archived"
    assert "Restore it" in error.message


def test_nothing_to_resolve_is_required() -> None:
    error = resolve("  ")
    assert isinstance(error, RowError)
    assert (error.field, error.code) == (F.LEGAL_NAME, "required")


def test_exact_name_key() -> None:
    assert exact_name("  ACME   Exports ") == "acme exports"


# ---------------------------------------------------------------- values


def values(**overrides: str) -> dict[ImportField, str]:
    base = {
        F.LEGAL_NAME: "Rhein",
        F.CONTACT_NAME: "Lena Synthetic",
        F.TITLE: "Buyer",
        F.EMAIL: "Lena@Rhein-Chemie.example",
        F.PHONE: "030 12345678",
        F.IS_PRIMARY: "yes",
        F.NOTES: "Prefers email",
    }
    return {**base, **{F(k): v for k, v in overrides.items()}}


def test_contact_row_links_and_normalises() -> None:
    row = check_contact(values(), DIRECTORY)
    assert row.errors == []
    assert row.link is not None
    assert row.link.party_id == RHEIN.id
    assert row.contact is not None
    # A local number is read with the party's country (DE).
    assert row.contact.phone == "+493012345678"
    assert row.contact.email == "lena@rhein-chemie.example"
    assert row.contact.is_primary is True
    assert (row.contact.title, row.contact.notes) == ("Buyer", "Prefers email")


@pytest.mark.parametrize(
    ("change", "drop", "field", "code"),
    [
        ({}, [F.CONTACT_NAME], F.CONTACT_NAME, "required"),
        ({}, [F.LEGAL_NAME], F.LEGAL_NAME, "required"),
        ({}, [F.EMAIL, F.PHONE], F.EMAIL, "contact_unreachable"),
        ({"email": "not an email"}, [], F.EMAIL, "contact.email_invalid"),
        ({"phone": "12"}, [], F.PHONE, "contact.phone_invalid"),
        ({"whatsapp": "abc"}, [], F.WHATSAPP, "contact.phone_invalid"),
        ({"is_primary": "maybe"}, [], F.IS_PRIMARY, "not_yes_no"),
        ({"country": "Atlantis"}, [], F.COUNTRY, "country_unknown"),
        ({"legal_name": "Nobody Synthetic"}, [], F.LEGAL_NAME, "party_not_found"),
        ({"title": "x" * 201}, [], F.TITLE, "too_long"),
    ],
)
def test_contact_row_errors(
    change: dict[str, str], drop: list[ImportField], field: ImportField, code: str
) -> None:
    v = values(**change)
    for f in drop:
        v.pop(f)
    row = check_contact(v, DIRECTORY)
    assert row.contact is None
    assert any(e.field is field and e.code == code for e in row.errors), row.errors


def test_blank_primary_means_no_and_whatsapp_alone_is_enough() -> None:
    v = values(whatsapp="+49 151 23456789")
    for f in (F.EMAIL, F.PHONE, F.IS_PRIMARY):
        v.pop(f)
    row = check_contact(v, DIRECTORY)
    assert row.errors == []
    assert row.contact is not None
    assert row.contact.is_primary is False
    assert row.contact.whatsapp == "+4915123456789"


def test_a_country_unknown_skips_the_link_lookup() -> None:
    row = check_contact(values(country="Atlantis"), DIRECTORY)
    assert [e.code for e in row.errors] == ["country_unknown"]
    assert row.link is None


# ---------------------------------------------------------------- duplicates


PARTY = uuid.uuid4()
OTHER_PARTY = uuid.uuid4()
EXISTING = [
    contact_key(
        id=uuid.uuid4(),
        party_id=PARTY,
        name="Lena Synthetic",
        email="Lena@Example.com",
        phones=("+493012345678", None),
    )
]


def test_same_party_and_email_is_a_duplicate() -> None:
    found = find_contact_duplicate(
        contact_key(id=None, party_id=PARTY, name="L. S.", email="lena@example.com", phones=()),
        EXISTING,
    )
    assert found is not None
    assert found[1] == "contact_email"
    assert duplicate_reason(found[1], found[0]) == "Same email as Lena Synthetic"


def test_same_party_and_phone_is_a_duplicate() -> None:
    found = find_contact_duplicate(
        contact_key(
            id=None, party_id=PARTY, name="Other", email=None, phones=(None, "+493012345678")
        ),
        EXISTING,
    )
    assert found is not None
    assert found[1] == "contact_phone"


def test_another_partys_contact_is_not_a_duplicate() -> None:
    assert (
        find_contact_duplicate(
            contact_key(
                id=None,
                party_id=OTHER_PARTY,
                name="Lena Synthetic",
                email="lena@example.com",
                phones=("+493012345678",),
            ),
            EXISTING,
        )
        is None
    )


def test_an_earlier_row_is_named_by_its_row_number() -> None:
    earlier = contact_key(
        id=None, party_id=PARTY, name="X", email="x@example.com", phones=(), row=7
    )
    assert duplicate_reason("contact_email", earlier) == "Same email as row 7 of this file"


def test_contact_key_normalises() -> None:
    key = contact_key(id=None, party_id=PARTY, name="A", email="  ", phones=("+1", "+1", None))
    assert key.email is None
    assert key.phones == ("+1",)


# ---------------------------------------------------------------- mapping


@pytest.mark.parametrize(
    ("header", "field"),
    [
        ("Name", F.CONTACT_NAME),
        ("Contact", F.CONTACT_NAME),
        ("Full name", F.CONTACT_NAME),
        ("Nombre", F.CONTACT_NAME),
        ("Contact Person", F.CONTACT_NAME),
        ("Company", F.LEGAL_NAME),
        ("Customer Name", F.LEGAL_NAME),
        ("GSTIN", F.TAX_ID),
        ("Designation", F.TITLE),
        ("Job Title", F.TITLE),
        ("Contact Email", F.EMAIL),
        ("Mobile No", F.PHONE),
        ("WhatsApp", F.WHATSAPP),
        ("Primary", F.IS_PRIMARY),
        ("Main contact", F.IS_PRIMARY),
        ("Remarks", F.NOTES),
        ("Country", F.COUNTRY),
    ],
)
def test_contacts_headers(header: str, field: ImportField) -> None:
    proposal = match_header(header, C)
    assert proposal.field is field
    assert not proposal.ambiguous


def test_generic_words_mean_the_person_only_in_contacts() -> None:
    assert match_header("Name", ImportKind.PARTIES).field is None
    assert match_header("Contact", ImportKind.PARTIES).ambiguous
    assert match_header("Name", ImportKind.PRODUCTS).field is F.NAME


def test_ambiguous_contacts_headers_are_flagged() -> None:
    proposal = match_header("Number", C)
    assert proposal.ambiguous
    assert set(proposal.alternatives) == {F.PHONE, F.TAX_ID}


def test_values_settle_an_ambiguous_contacts_column() -> None:
    proposal = deterministic_proposal(["No"], {0: ["+49 30 1234567", "+91 98200 12345"]}, C)
    assert proposal[0].field is F.PHONE
    assert not proposal[0].ambiguous
