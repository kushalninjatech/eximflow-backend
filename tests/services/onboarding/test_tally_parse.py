"""Tally masters XML into proposals, no AI (#684, ADR 0724). Synthetic data only."""

from __future__ import annotations

import uuid
from decimal import Decimal
from pathlib import Path

from app.core.constants import ActorType
from app.core.onboarding_constants import (
    FileReason,
    FileStatus,
    ProposalKind,
    ProposalSource,
    SourceKind,
)
from app.core.tenancy import TenantContext
from app.services.onboarding.handlers import FileJob, HandlerDeps, RawProposal
from app.services.onboarding.readers.tally import (
    MAX_PROPOSALS,
    build_tally_handler,
    parse_tally_masters,
)

FIXTURES = Path(__file__).parent / "fixtures"
MASTERS = (FIXTURES / "tally_masters.xml").read_bytes()


def _parties() -> dict[str, RawProposal]:
    return {
        p.values["legal_name"]: p
        for p in parse_tally_masters(MASTERS, home_country="IN")
        if p.kind is ProposalKind.PARTY
    }


def _job(data: bytes) -> FileJob:
    return FileJob(
        ctx=TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM),
        onboarding_import_id=uuid.uuid4(),
        file_id=uuid.uuid4(),
        filename="masters.xml",
        mime_type="text/xml",
        source_kind=SourceKind.TALLY_XML,
        data=data,
        home_country="IN",
        company_names=(),
        budget_left_usd=Decimal(0),
        uploaded_by=None,
    )


def test_debtors_and_creditors_become_parties() -> None:
    parties = _parties()
    rhein = parties["Rhein Chemie Synthetic GmbH"]
    assert rhein.source is ProposalSource.TALLY
    assert dict(rhein.values) == {
        "legal_name": "Rhein Chemie Synthetic GmbH",
        "roles": "customer",
        "address_line1": "Industriestrasse 5",
        "address_line2": "50667 Köln",
        "country": "Germany",
        "postal_code": "50667",
        "email": "ap@rhein-chemie.example",
    }
    assert set(rhein.field_confidence.values()) == {1.0}
    assert {e.field: e.quote for e in rhein.evidence}["legal_name"] == "Rhein Chemie Synthetic GmbH"
    assert {e.field for e in rhein.evidence} == set(rhein.values)
    gujarat = parties["Gujarat Spice Mills Synthetic"]
    assert dict(gujarat.values) == {
        "legal_name": "Gujarat Spice Mills Synthetic",
        "display_name": "GSM Synthetic Pvt Ltd",
        "roles": "supplier",
        "address_line1": "Plot 7",
        "address_line2": "GIDC Estate, Unjha",
        "region": "Gujarat",
        "postal_code": "384170",
        "country": "India",
        "tax_id": "24AAAAA0000A1Z5",
        "phone": "+91 20000 00000",
        "contact_name": "A. Synthetic",
    }


def test_other_ledgers_are_skipped() -> None:
    assert "Example Bank Current Account" not in _parties()
    assert len(_parties()) == 3


def test_stock_items_become_products() -> None:
    products = [
        p for p in parse_tally_masters(MASTERS, home_country="IN") if p.kind is ProposalKind.PRODUCT
    ]
    cumin, turmeric = products
    assert dict(cumin.values) == {
        "name": "Cumin Seeds 99%",
        "sku": "CUMIN-SEEDS-99%",
        "unit": "KGS",
        "hs_code": "09093129",  # the last HSN entry
    }
    assert cumin.source is ProposalSource.TALLY
    assert turmeric.values["hs_code"] == "09103030"  # Tally.ERP 9 layout
    assert len(turmeric.values["sku"]) == 40
    assert turmeric.values["sku"].startswith("OLD-STYLE-TURMERIC-POWDER")


def test_missing_country_is_home_with_low_confidence() -> None:
    only_name = _parties()["Only Name Traders Synthetic"]
    assert dict(only_name.values) == {
        "legal_name": "Only Name Traders Synthetic",
        "roles": "customer",
        "country": "IN",
    }
    assert only_name.field_confidence["country"] == 0.5
    assert only_name.field_confidence["legal_name"] == 1.0
    assert "country" not in {e.field for e in only_name.evidence}


def test_cap_at_5000() -> None:
    ledgers = "".join(
        f'<LEDGER NAME="Synthetic {i}"><PARENT>Sundry Debtors</PARENT></LEDGER>'
        for i in range(MAX_PROPOSALS + 10)
    )
    xml = f"<ENVELOPE><TALLYMESSAGE>{ledgers}</TALLYMESSAGE></ENVELOPE>".encode()
    assert len(parse_tally_masters(xml, home_country="IN")) == 5000


async def test_entities_and_broken_xml_are_refused() -> None:
    handler = build_tally_handler(HandlerDeps(*([None] * 7)))  # type: ignore[arg-type]
    hostile = [
        (FIXTURES / "tally_billion_laughs.xml").read_bytes(),
        MASTERS[:400],  # truncated
        b"<ENVELOPE><BODY/></ENVELOPE>",  # no TALLYMESSAGE
        b"",
        b"\xff\xfe not xml",
    ]
    for data in hostile:
        result = await handler(_job(data))
        assert result.status is FileStatus.NEEDS_MANUAL
        assert result.reason is FileReason.TALLY_UNREADABLE
        assert result.proposals == ()
    ok = await handler(_job(MASTERS))
    assert ok.status is FileStatus.READ
    assert len(ok.proposals) == 5
    assert ok.facts is not None
    assert ok.facts.doc_type == "tally_masters"
