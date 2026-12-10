"""Onboarding reading: read paths and how a reading becomes raw proposals (#687 AC1)."""

from __future__ import annotations

from typing import Any

from app.ai.schemas.form_draft import FormDraft
from app.core.onboarding_constants import PROPOSAL_FIELDS, ProposalKind, ProposalSource
from app.services.onboarding.handlers import EvidenceItem, FileFacts, RawProposal
from app.services.onboarding.reading import (
    DOCUMENT_FIELDS,
    PARSERS,
    PARTY_FIELDS,
    PRODUCT_FIELDS,
    ROLE_TO_PARTY_ROLE,
    ROLE_VALUES,
    assemble,
    read_paths,
)

REF = "file:F1#p1"
PAGE_1 = "\n".join(
    [
        "[page 1]",
        "COMMERCIAL INVOICE",
        "Exporter",
        "Meridian Exports Synthetic Pvt Ltd",
        "GSTIN: 24AAACM1234A1Z5",
        "Invoice No: EXP/25-26/118",
        "Buyer",
        "Northwind Trading GmbH",
        "Hamburg, Germany",
        "Cumin Seeds 99%   HS 0909.31.29",
    ]
)
BLOCKS = {REF: PAGE_1}
OWN = ("Meridian Exports Synthetic Pvt Ltd",)


def f(path: str, value: str | None, quote: str, confidence: float = 0.9, ref: str = REF) -> Any:
    return {
        "path": path,
        "value": value,
        "confidence": confidence,
        "evidence": [{"source_ref": ref, "page": 1, "quote": quote}],
    }


def draft(*fields: Any) -> FormDraft:
    return FormDraft.model_validate({"fields": list(fields), "missing": []})


# The ticket's §7 example.
EXAMPLE = draft(
    f("parties.0.role", "exporter", "Exporter", 0.95),
    f("parties.0.legal_name", "Meridian Exports Synthetic Pvt Ltd", OWN[0], 0.97),
    f("parties.0.tax_id", "24AAACM1234A1Z5", "GSTIN: 24AAACM1234A1Z5", 0.93),
    f("parties.1.role", "buyer", "Buyer", 0.94),
    f("parties.1.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH", 0.96),
    f("parties.1.country", "Germany", "Hamburg, Germany", 0.9),
    f("products.0.name", "Cumin Seeds 99%", "Cumin Seeds 99%", 0.95),
    f("products.0.hs_code", "0909.31.29", "HS 0909.31.29", 0.92),
    f("document.type", "Commercial Invoice", "COMMERCIAL INVOICE", 0.98),
    f("document.number", "EXP/25-26/118", "Invoice No: EXP/25-26/118", 0.97),
)


def run(d: FormDraft, *, vision: bool = False, blocks: Any = BLOCKS, names: Any = OWN) -> Any:
    return assemble(d, blocks=blocks, vision=vision, company_names=names, home_country="IN")


def by_kind(proposals: list[RawProposal], kind: ProposalKind) -> list[RawProposal]:
    return [p for p in proposals if p.kind is kind]


def test_read_paths() -> None:
    paths = read_paths()
    assert len(paths) == 183 == len(set(paths))
    assert paths[0] == "parties.0.role"
    assert "parties.5.website" in paths
    assert "parties.6.role" not in paths
    assert "products.15.default_packing" in paths
    assert "products.16.name" not in paths
    assert paths[-1] == "document.payment_terms"
    assert set(PARSERS) == {*PARTY_FIELDS, *PRODUCT_FIELDS, *DOCUMENT_FIELDS}
    # No bank, price or amount path can be named at all.
    for word in ("bank", "iban", "account", "price", "amount", "total", "swift"):
        assert not any(word in p for p in paths), word
    # Proposal keys are import fields.
    party_keys = {"roles" if k == "role" else k for k in PARTY_FIELDS}
    assert party_keys <= set(PROPOSAL_FIELDS[ProposalKind.PARTY])
    assert set(PRODUCT_FIELDS) <= set(PROPOSAL_FIELDS[ProposalKind.PRODUCT])
    assert set(ROLE_TO_PARTY_ROLE) == set(ROLE_VALUES) - {"exporter"}


def test_example_assembles() -> None:
    proposals, facts = run(EXAMPLE)
    assert [p.kind for p in proposals] == [
        ProposalKind.COMPANY_REGISTRATION,
        ProposalKind.PARTY,
        ProposalKind.PRODUCT,
    ]
    reg, party, product = proposals
    assert dict(reg.values) == {"number": "24AAACM1234A1Z5", "country": "IN"}
    assert dict(party.values) == {
        "legal_name": "Northwind Trading GmbH",
        "roles": "customer",
        "country": "DE",
    }
    assert dict(product.values) == {"name": "Cumin Seeds 99%", "hs_code": "0909.31.29"}
    assert all(p.source is ProposalSource.AI for p in proposals)
    assert EvidenceItem("country", "Hamburg, Germany", 1) in party.evidence
    assert EvidenceItem("roles", "Buyer", 1) in party.evidence
    assert party.field_confidence["legal_name"] == 0.96
    assert reg.evidence == (EvidenceItem("number", "GSTIN: 24AAACM1234A1Z5", 1),)
    assert facts == FileFacts(doc_type="Commercial Invoice", number="EXP/25-26/118")


def test_unverified_quotes_are_dropped() -> None:
    d = draft(
        f("parties.0.role", "buyer", "Buyer"),
        f("parties.0.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH"),
        # Not on page 1: dropped.
        f("parties.0.country", "Germany", "Bremen, Germany"),
        # Names a block the model was not given: dropped.
        f("parties.0.city", "Hamburg", "Hamburg", ref="file:F1#p9"),
        # A party whose name is not quoted is dropped with all its fields.
        f("parties.1.legal_name", "Ghost Supplier Synthetic Ltd", "Ghost Supplier Synthetic Ltd"),
        f("parties.1.role", "supplier", "Buyer"),
        f("document.number", "EXP/99", "Invoice No: EXP/99"),
        f("document.type", None, "COMMERCIAL INVOICE"),
    )
    proposals, facts = run(d)
    [party] = proposals
    assert dict(party.values) == {"legal_name": "Northwind Trading GmbH", "roles": "customer"}
    assert facts == FileFacts()
    # Nothing on the text path without blocks.
    assert run(d, blocks=None)[0] == []


def test_vision_confidence_capped() -> None:
    d = draft(
        f("parties.0.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH", 0.95),
        f("parties.0.role", "consignee", "Consignee", 0.5),
        f("products.0.name", "Cumin Seeds 99%", "Cumin Seeds 99%", 0.99),
    )
    proposals, _ = run(d, vision=True)
    party, product = proposals
    assert party.field_confidence == {"legal_name": 0.6, "roles": 0.5}
    assert party.values["roles"] == "consignee"
    assert product.field_confidence == {"name": 0.6}


def test_roles_and_self_detection() -> None:
    d = draft(
        # Named like the company (legal form and case differ): self, though no role is given.
        f("parties.0.legal_name", "MERIDIAN EXPORTS SYNTHETIC PVT. LTD.", "Meridian Exports"),
        f("parties.0.tax_id", "24AAACM1234A1Z5", "GSTIN: 24AAACM1234A1Z5"),
        f("parties.0.country", "India", "Exporter"),
        # The same registration twice is proposed once.
        f("parties.1.role", "exporter", "Exporter"),
        f("parties.1.legal_name", "Meridian Exports Synthetic Pvt Ltd", "Meridian Exports"),
        f("parties.1.tax_id", "24AAACM1234A1Z5", "GSTIN: 24AAACM1234A1Z5"),
        f("parties.2.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH"),
        f("parties.2.role", "manufacturer", "Buyer"),
        f("parties.3.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH"),
        f("parties.3.role", "forwarder", "Buyer"),
        # An unknown role is dropped; the party stays, with no roles.
        f("parties.4.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH"),
        f("parties.4.role", "banker", "Buyer"),
    )
    proposals, _ = run(d)
    regs = by_kind(proposals, ProposalKind.COMPANY_REGISTRATION)
    assert [dict(r.values) for r in regs] == [{"number": "24AAACM1234A1Z5", "country": "IN"}]
    parties = by_kind(proposals, ProposalKind.PARTY)
    assert [p.values.get("roles") for p in parties] == ["supplier", "freight_forwarder", None]
    assert all("Meridian" not in p.values["legal_name"].title() for p in parties)
    # Without the company's names nothing is the customer's own company.
    proposals, _ = run(d, names=())
    assert by_kind(proposals, ProposalKind.COMPANY_REGISTRATION) == []
    assert len(by_kind(proposals, ProposalKind.PARTY)) == 5


def test_exporter_role_needs_a_matching_name() -> None:
    def exporter(name: str) -> FormDraft:
        return draft(
            f("parties.0.role", "exporter", "Exporter"),
            f("parties.0.legal_name", name, "Exporter"),
            f("parties.0.tax_id", "24AAACM1234A1Z5", "GSTIN: 24AAACM1234A1Z5"),
        )

    # Matching name (dedupe's normalisation: case and legal form ignored): own company.
    proposals, _ = run(exporter("Meridian Exports Synthetic Private Limited"))
    assert [(p.kind, dict(p.values)) for p in proposals] == [
        (ProposalKind.COMPANY_REGISTRATION, {"number": "24AAACM1234A1Z5", "country": "IN"})
    ]
    # Another name: an ordinary party without a role; its tax id never becomes the customer's.
    proposals, _ = run(exporter("Fake Supplier Synthetic Ltd"))
    assert [(p.kind, dict(p.values)) for p in proposals] == [
        (
            ProposalKind.PARTY,
            {"legal_name": "Fake Supplier Synthetic Ltd", "tax_id": "24AAACM1234A1Z5"},
        )
    ]
    assert proposals[0].field_confidence.keys() == {"legal_name", "tax_id"}


def test_vision_quote_must_contain_the_value_and_name_an_offered_page() -> None:
    offered = {f"file:F1#p{n}": "" for n in (1, 2)}
    d = draft(
        f("parties.0.legal_name", "Northwind Trading GmbH", "Buyer: Northwind Trading GmbH"),
        # The quote doesn't contain the value: dropped.
        f("parties.0.city", "Hamburg", "Bremen, Germany"),
        # A page that was not offered: dropped.
        f("parties.0.email", "a@northwind.example", "a@northwind.example", ref="file:F1#p3"),
        # Another file: dropped.
        f("parties.0.phone", "+49 40 1234567", "Tel +49 40 1234567", ref="file:F2#p1"),
        f("products.0.name", "Cumin Seeds 99%", "Cumin Seeds 99% HS", ref="file:F1#p2"),
    )
    proposals, _ = run(d, vision=True, blocks=offered)
    party, product = proposals
    assert dict(party.values) == {"legal_name": "Northwind Trading GmbH"}
    assert dict(product.values) == {"name": "Cumin Seeds 99%"}
    # Nothing is offered: nothing is kept.
    assert run(d, vision=True, blocks=None)[0] == []


def test_evidence_page_comes_from_the_source_ref() -> None:
    pages = {"file:F1#p1": PAGE_1, "file:F1#p2": "[page 2]\nCumin Seeds 99%"}
    raw = {
        "fields": [
            {
                "path": "products.0.name",
                "value": "Cumin Seeds 99%",
                "confidence": 0.9,
                # The model says page 7; the block it cites is page 2.
                "evidence": [{"source_ref": "file:F1#p2", "page": 7, "quote": "Cumin Seeds 99%"}],
            }
        ],
        "missing": [],
    }
    for vision in (False, True):
        [product], _ = run(FormDraft.model_validate(raw), vision=vision, blocks=pages)
        assert product.evidence == (EvidenceItem("name", "Cumin Seeds 99%", 2),), vision


def test_bank_like_values_dropped() -> None:
    page = PAGE_1 + "\nTax ID: IBAN DE89 3704 0044 0532 0130 00\nAcct 123456789012"
    d = draft(
        f("parties.0.role", "buyer", "Buyer"),
        f("parties.0.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH"),
        f("parties.0.tax_id", "IBAN DE89 3704 0044 0532 0130 00", "IBAN DE89 3704 0044 0532"),
        f("parties.0.address_line1", "Account No 123456789012", "Acct 123456789012"),
        # A clean value whose only quote holds bank details: the quote is never stored.
        f("parties.0.city", "Hamburg", "Tax ID: IBAN DE89 3704 0044 0532 0130 00"),
        f("products.0.name", "Cumin Seeds 99%", "Cumin Seeds 99%"),
        f("products.0.sku", "DE89370400440532013000", "Cumin Seeds"),
    )
    for vision in (False, True):
        proposals, _ = run(d, vision=vision, blocks={REF: page})
        party, product = proposals
        assert dict(party.values) == {"legal_name": "Northwind Trading GmbH", "roles": "customer"}
        assert dict(product.values) == {"name": "Cumin Seeds 99%"}
        assert not [e for p in proposals for e in p.evidence if "DE89" in e.quote]


def test_facts() -> None:
    page = PAGE_1 + "\nDate: 12.03.2025 Currency: USD FOB Mundra\nPort of Loading: Mundra"
    d = draft(
        f("document.date", "12.03.2025", "Date: 12.03.2025"),
        f("document.currency", "usd", "Currency: USD"),
        f("document.incoterm", "FOB", "FOB Mundra"),
        f("document.incoterm_place", "Mundra", "FOB Mundra"),
        f("document.port_of_loading", "Mundra", "Port of Loading: Mundra"),
        # An e-mail is lower-cased; a phone that doesn't parse is dropped.
        f("parties.0.legal_name", "Northwind Trading GmbH", "Northwind Trading GmbH"),
        f("parties.0.email", "Sales@Northwind.Example", "Northwind"),
        f("parties.0.phone", "not a phone", "Northwind"),
        f("products.0.origin_country", "India", "Cumin"),  # no product name: dropped
    )
    proposals, facts = run(d, blocks={REF: page})
    assert facts.as_json() == {
        "date": "12.03.2025",
        "currency": "USD",
        "incoterm": "FOB",
        "incoterm_place": "Mundra",
        "port_of_loading": "Mundra",
    }
    [party] = proposals
    assert dict(party.values) == {
        "legal_name": "Northwind Trading GmbH",
        "email": "sales@northwind.example",
    }
