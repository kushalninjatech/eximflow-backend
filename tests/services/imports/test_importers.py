"""Importers (ADR 0106): assess (validation, no writes) and commit (create) one row at a time,
with duplicates against existing records and earlier rows of the file. Fakes stand in for the
lookup repository and the Party/Product services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from app.core.integration_constants import ImportField, ImportRowStatus
from app.services.imports.importers import ContactImporter, PartyImporter, ProductImporter
from app.services.imports.kinds import EXAMPLE_COMPANY

F = ImportField
S = ImportRowStatus


@dataclass
class FakeLookup:
    parties: list[Any] = field(default_factory=list)
    products: list[Any] = field(default_factory=list)
    contacts: list[Any] = field(default_factory=list)

    async def parties_for_dedupe(self) -> list[Any]:
        return [p for p in self.parties if p.archived_at is None]

    async def parties_for_links(self) -> list[Any]:
        return list(self.parties)

    async def products_for_dedupe(self) -> list[Any]:
        return list(self.products)

    async def contacts_for_dedupe(self) -> list[Any]:
        return list(self.contacts)


@dataclass
class FakeParties:
    created: list[Any] = field(default_factory=list)
    contacts: list[tuple[uuid.UUID, Any]] = field(default_factory=list)
    addresses: list[tuple[uuid.UUID, Any]] = field(default_factory=list)

    async def create(self, data: Any) -> Any:
        self.created.append(data)
        return SimpleNamespace(id=uuid.uuid4())

    async def add_contact(self, party_id: uuid.UUID, data: Any) -> Any:
        self.contacts.append((party_id, data))
        return SimpleNamespace(id=uuid.uuid4())

    async def add_address(self, party_id: uuid.UUID, data: Any) -> Any:
        self.addresses.append((party_id, data))
        return SimpleNamespace(id=uuid.uuid4())


@dataclass
class FakeProducts:
    created: list[Any] = field(default_factory=list)

    async def create(self, data: Any) -> Any:
        self.created.append(data)
        return SimpleNamespace(id=uuid.uuid4())


def party(name: str, country: str = "DE", **kw: Any) -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(),
        legal_name=name,
        display_name=kw.get("display_name"),
        country=country,
        tax_ids=kw.get("tax_ids", []),
        email_domains=kw.get("email_domains", []),
        archived_at=kw.get("archived_at"),
    )


def party_values(name: str, **kw: str) -> dict[ImportField, str]:
    return {
        F.LEGAL_NAME: name,
        F.COUNTRY: kw.pop("country", "DE"),
        **{F(k): v for k, v in kw.items()},
    }


async def test_party_assess_valid_invalid_and_existing_duplicate() -> None:
    existing = party("Rhein Chemie Synthetic GmbH", tax_ids=[{"type": "VAT", "value": "DE811"}])
    importer = PartyImporter(FakeLookup(parties=[existing]), FakeParties())  # type: ignore[arg-type]
    await importer.load()
    assert importer.assess(party_values("Nordwind Synthetic AG"), 2).status is S.VALID
    bad = importer.assess(party_values("X", country="Atlantis"), 3)
    assert bad.status is S.INVALID
    assert [(e.field, e.code) for e in bad.errors] == [(F.COUNTRY, "country_unknown")]
    dup = importer.assess(party_values("Rhein-Chemie Synthetic"), 4)
    assert dup.status is S.DUPLICATE
    assert dup.entity_id == existing.id
    assert dup.reason == "Similar name to Rhein Chemie Synthetic GmbH"


async def test_party_assess_finds_an_earlier_valid_row_of_the_file() -> None:
    importer = PartyImporter(FakeLookup(), FakeParties())  # type: ignore[arg-type]
    await importer.load()
    first = importer.assess(party_values("Nordwind Synthetic AG", email="a@nordwind.example"), 2)
    assert first.status is S.VALID
    again = importer.assess(party_values("Other Name", email="b@nordwind.example"), 9)
    assert again.status is S.DUPLICATE
    assert again.entity_id is None
    assert again.reason == "Same email domain as row 2 of this file"


async def test_invalid_rows_are_not_remembered() -> None:
    importer = PartyImporter(FakeLookup(), FakeParties())  # type: ignore[arg-type]
    await importer.load()
    importer.assess(party_values("Nordwind Synthetic AG", email="not-an-email"), 2)
    assert importer.assess(party_values("Nordwind Synthetic AG"), 3).status is S.VALID


async def test_the_template_example_row_is_refused() -> None:
    importer = PartyImporter(FakeLookup(), FakeParties())  # type: ignore[arg-type]
    await importer.load()
    decision = importer.assess(party_values(EXAMPLE_COMPANY.upper()), 2)
    assert decision.status is S.INVALID
    assert decision.errors[0].code == "template_example"
    assert decision.errors[0].field is F.LEGAL_NAME


async def test_party_commit_creates_with_contact_and_address_then_dedupes() -> None:
    services = FakeParties()
    importer = PartyImporter(FakeLookup(), services)  # type: ignore[arg-type]
    await importer.load()
    values = party_values(
        "Nordwind Synthetic AG",
        contact_name="Jan Synthetic",
        email="jan@nordwind.example",
        address_line1="Kai 1",
        city="Bremen",
    )
    created = await importer.commit(values, 2)
    assert created.status is S.CREATED
    assert created.entity_id is not None
    assert len(services.created) == 1
    assert services.contacts[0][0] == created.entity_id
    assert services.addresses[0][0] == created.entity_id
    again = await importer.commit(values, 3)
    assert again.status is S.DUPLICATE
    assert again.entity_id == created.entity_id
    assert again.reason == "Same email domain as Nordwind Synthetic AG"
    assert len(services.created) == 1


async def test_product_commit_and_sku_duplicate() -> None:
    existing = SimpleNamespace(id=uuid.uuid4(), sku="CUM-01", name="Cumin", hs_code="090931")
    services = FakeProducts()
    importer = ProductImporter(FakeLookup(products=[existing]), services)  # type: ignore[arg-type]
    await importer.load()
    dup = await importer.commit({F.SKU: "cum-01", F.NAME: "Cumin again"}, 2)
    assert (dup.status, dup.entity_id, dup.reason) == (
        S.DUPLICATE,
        existing.id,
        "Same SKU as CUM-01",
    )
    created = await importer.commit({F.SKU: "TUR-02", F.NAME: "Turmeric"}, 3)
    assert created.status is S.CREATED
    assert services.created[0].sku == "TUR-02"
    invalid = await importer.commit({F.SKU: "X"}, 4)
    assert invalid.status is S.INVALID
    assert invalid.errors[0].code == "required"


async def test_contact_importer_links_creates_and_dedupes() -> None:
    rhein = party("Rhein Chemie Synthetic GmbH")
    archived = party("Old Mill Synthetic Ltd", archived_at="2026-01-01")
    existing_contact = SimpleNamespace(
        id=uuid.uuid4(),
        party_id=rhein.id,
        name="Lena Synthetic",
        email="lena@rhein.example",
        phone=None,
        whatsapp=None,
    )
    services = FakeParties()
    lookup = FakeLookup(parties=[rhein, archived], contacts=[existing_contact])
    importer = ContactImporter(lookup, services)  # type: ignore[arg-type]
    await importer.load()

    base = {F.LEGAL_NAME: "Rhein Chemie Synthetic", F.CONTACT_NAME: "Max Synthetic"}
    valid = importer.assess({**base, F.EMAIL: "max@rhein.example"}, 2)
    assert (valid.status, valid.parent_id) == (S.VALID, rhein.id)

    dup = importer.assess({**base, F.EMAIL: "LENA@rhein.example"}, 3)
    assert dup.status is S.DUPLICATE
    assert (dup.entity_id, dup.parent_id) == (existing_contact.id, rhein.id)
    assert dup.reason == "Same email as Lena Synthetic"

    gone = importer.assess(
        {F.LEGAL_NAME: "Old Mill Synthetic Ltd", F.CONTACT_NAME: "A", F.EMAIL: "a@mill.example"}, 4
    )
    assert gone.status is S.INVALID
    assert gone.errors[0].code == "party_archived"

    created = await importer.commit({**base, F.PHONE: "030 1234567"}, 5)
    assert (created.status, created.parent_id) == (S.CREATED, rhein.id)
    party_id, contact = services.contacts[0]
    assert party_id == rhein.id
    assert contact.phone == "+49301234567"
