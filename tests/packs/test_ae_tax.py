"""UAE VAT on exports (#126): the art. 45(1) zero rate with its 90-day evidence, the e-invoice
phases, MoFA attestation of import documents and the no-exchange-control note. Synthetic data."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role, TradeDirection
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.packs.ae import PACK
from app.packs.ae.documents import ATTESTATION_NOTICE, DOCUMENT_DECLARATIONS, EDAS_SERVICE
from app.packs.ae.facts import ACCESSED, E_INVOICE, VAT_LAW, VAT_REGULATION
from app.packs.base import DeclarationFacts
from app.packs.document_wording import declarations_for
from app.packs.facts import Destination, FactStatus, StartEvent, TaxEffect
from app.packs.registry import get_pack
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from scripts import verify_report as vr
from tests.packs.pack_contents import KNOWN_DOCUMENT_TYPES, problems

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
PACKS_URL = "/api/v1/country-packs"
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
ZERO_RATED = "EXPORT_ZERO_RATED"
MOFA_CI, MOFA_COO = "ae.ci.mofa_attestation", "ae.coo.mofa_attestation"
FX_NOTE = "No exchange control and no rule to repatriate or surrender export proceeds"


def _register() -> vr.Register:
    return vr.load_register()


def _entry(item_id: str) -> vr.Item:
    [item] = [i for i in _register().items if i.id == item_id]
    return item


# ---------------------------------------------------------------------------------------------
# AC1: exports are zero-rated with 90-day evidence from the supply


def test_ac1_export_zero_rated_90_days() -> None:
    t = get_pack("AE").tax_treatment(ZERO_RATED)
    assert t is not None
    assert t.effect is TaxEffect.ZERO_RATED
    assert t.direction is EXPORT
    assert t.destinations == (Destination.ABROAD,)
    assert t.legal_basis == "Federal Decree-Law 8/2017 art. 45(1); Executive Regulation art. 30"
    assert t.legend is None  # no mandated wording found
    assert t.required_registrations == ()
    assert t.e_invoice == "UAE_E_INVOICE"
    assert get_pack("AE").e_invoice_scheme(t.e_invoice) is not None
    assert t.status is FactStatus.TO_VERIFY
    assert VAT_LAW in t.provenance.sources
    assert VAT_REGULATION in t.provenance.sources
    assert all(ACCESSED in s for s in t.provenance.sources if not s.startswith("https://"))

    ev = t.evidence
    assert ev is not None
    assert ev.status is FactStatus.TO_VERIFY
    assert VAT_REGULATION in ev.provenance.sources
    # Customs declaration with commercial evidence (sea, air, land carriers' documents).
    assert set(ev.documents) >= {"CUSTOMS_DEC", "BL", "SWB", "AWB", "CMR"}
    assert set(ev.documents) <= KNOWN_DOCUMENT_TYPES
    assert ev.deadline is not None
    assert (ev.deadline.start, ev.deadline.days, ev.deadline.months) == (
        StartEvent.TIME_OF_SUPPLY,
        90,
        None,
    )
    # All three art. 30(1)(b) routes, the third for goods put into customs suspension.
    assert "commercial evidence" in ev.deadline.rule
    assert "shipping certificate with official evidence" in ev.deadline.rule
    assert "customs declaration proving the suspension of customs duties" in ev.deadline.rule
    [evidence_note] = [n for n in t.notes if n.startswith("Evidence:")]
    assert "proving the suspension of customs duties" in evidence_note
    assert ev.consequence is not None
    assert ev.consequence.startswith("Standard rate (5%) applies")
    assert "art. 30(9)" in ev.consequence

    # The ticket's example: a supply on 1 Mar 2027 must be evidenced by 30 May 2027.
    supply = date(2027, 3, 1)
    assert supply + timedelta(days=ev.deadline.days) == date(2027, 5, 30)


def test_ac1_designated_zone_is_not_an_export() -> None:
    t = PACK.tax_treatment(ZERO_RATED)
    assert t is not None
    assert any("Designated Zone" in n and "not an export" in n for n in t.notes)
    # No Designated Zone treatment without a source (register AE-DESIGNATED-ZONE-VAT).
    assert PACK.tax_treatment("DESIGNATED_ZONE") is None


def test_ac1_treatment_and_evidence_are_registered() -> None:
    keys = {k for k, _ in PACK.keyed_facts()}
    assert {f"tax_treatment:{ZERO_RATED}", f"tax_treatment:{ZERO_RATED}:evidence"} <= keys
    anchors = {a.data for i in _register().items if i.country == "AE" for a in i.anchors}
    assert f"pack:AE:tax_treatment:{ZERO_RATED}" in anchors
    assert f"pack:AE:tax_treatment:{ZERO_RATED}:evidence" in anchors


# ---------------------------------------------------------------------------------------------
# AC2: the e-invoice phases, each with its date and AED threshold where the decision sets one


def test_ac2_e_invoice_phases_sourced() -> None:
    scheme = PACK.e_invoice_scheme("UAE_E_INVOICE")
    assert scheme is not None
    assert scheme is E_INVOICE[0]
    assert scheme.covers_exports  # exports are not excluded (Decision 243/2025)
    # Every phase is backed by Ministerial Decision 244/2025 art. 5, a cited primary source.
    assert any("Decision-No.-244-of-2025" in s for s in scheme.provenance.sources)
    assert all(s.startswith("https://") for s in scheme.provenance.sources)
    phases = [(p.starts, p.threshold, p.currency) for p in scheme.phases]
    assert phases[:3] == [
        (date(2027, 1, 1), Decimal("50000000"), "AED"),
        (date(2027, 7, 1), None, None),
        (date(2027, 10, 1), None, None),
    ]
    assert "AED 50 million" in scheme.phases[1].scope
    assert "Government" in scheme.phases[2].scope
    assert scheme.required_from == date(2027, 1, 1)
    # Decisions 66 and 197 of 2026 are flagged for the expert, not written into the verified row.
    entry = _entry("AE-E-INVOICE-AMENDMENTS")
    assert entry.expert == "tax adviser"
    assert "30 Oct 2026" in entry.assumed
    # Both amending decisions are cited by their official PDF.
    md_66 = "https://mof.gov.ae/wp-content/uploads/2026/05/Ministerial-Resolution-No.-66-of-2026"
    md_197 = "https://mof.gov.ae/wp-content/uploads/2026/10/Ministerial-Decision-No.-197-of-2026"
    assert md_66 in entry.source
    assert md_197 in entry.source


# ---------------------------------------------------------------------------------------------
# AC3: documents for imports into the UAE name MoFA attestation of the CI and the COO


def _facts(doc: str, direction: TradeDirection) -> DeclarationFacts:
    return DeclarationFacts(document_type=doc, trade_direction=direction)


def test_ac3_mofa_attestation_on_imports() -> None:
    by_code = {d.code: d for d in PACK.document_declarations}
    assert {MOFA_CI, MOFA_COO} <= set(by_code)
    for code, doc in ((MOFA_CI, "CI"), (MOFA_COO, "COO")):
        d = by_code[code]
        assert d.document_types == frozenset({doc})
        assert d.directions == (IMPORT,)
        assert "UAE Ministry of Foreign Affairs" in d.text
        assert "eDAS" in d.text
        assert {ATTESTATION_NOTICE, EDAS_SERVICE} <= set(d.sources)
        assert d.verify is not None
        assert d.verify.startswith("Customs broker, United Arab Emirates:")
        assert d.label is None
        assert d.placeholders() == ()
    assert "AED 10,000" in by_code[MOFA_CI].text
    # The FAQ's exemptions qualify both sentences, and the COO one is conditional: the FAQ does
    # not settle whether a COO is attested on every import.
    for code in (MOFA_CI, MOFA_COO):
        text = by_code[code].text
        assert "unless exempt (goods made in the GCC, or goods discharged in a free zone)" in text
    assert "where the relevant authority requires it" in by_code[MOFA_COO].text
    assert "AED 10,000" in by_code[MOFA_COO].text

    # A UAE company's import invoice and certificate of origin print them, after the global one.
    ci = [d.code for d in declarations_for("AE", _facts("CI", IMPORT))]
    assert ci[0] == "global.ci.true_and_correct"
    assert MOFA_CI in ci
    assert MOFA_COO not in ci
    assert MOFA_COO in [d.code for d in declarations_for("AE", _facts("COO", IMPORT))]
    # Exports and other countries' documents don't.
    for doc in ("CI", "COO"):
        assert not {MOFA_CI, MOFA_COO} & {
            d.code for d in declarations_for("AE", _facts(doc, EXPORT))
        }
        assert not {MOFA_CI, MOFA_COO} & {
            d.code for d in declarations_for("IN", _facts(doc, IMPORT))
        }


def test_ac3_attestation_is_to_verify_with_a_register_entry() -> None:
    assert all(d in PACK.document_declarations for d in DOCUMENT_DECLARATIONS)
    entry = _entry("AE-MOFA-ATTESTATION")
    assert entry.country == "AE"
    assert entry.expert == "customs broker"
    assert any(a.path == "app/packs/ae/documents.py" for a in entry.anchors)


# ---------------------------------------------------------------------------------------------
# AC4: the pack says there is no exchange-control or repatriation rule, to verify


def test_ac4_no_fx_rule_note() -> None:
    assert any(n.startswith(FX_NOTE) for n in PACK.notes)
    # The pack's existing notes stay (append only).
    assert any(n.startswith("Each emirate issues its own customs client") for n in PACK.notes)
    entry = _entry("AE-NO-EXCHANGE-CONTROL")
    assert entry.country == "AE"
    assert entry.expert == "banker"
    [anchor] = entry.anchors
    assert anchor.path == "app/packs/ae/pack.py"
    assert anchor.text is not None
    text = (vr.ROOT / "app/packs/ae/pack.py").read_text(encoding="utf-8")
    assert f"TODO(verify): {anchor.text}" in text
    assert PACK.realisation is None  # nothing to track


# ---------------------------------------------------------------------------------------------
# AC5: contents clean and the endpoint shows the facts


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="AE", timezone="Asia/Dubai")


class _Enabled:
    async def codes(self) -> list[str]:
        return []


@pytest.fixture
def ae_home(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    viewer = CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="someone@example.test",
        permissions=permissions_for(Role.VIEWER),
    )
    app.dependency_overrides[get_country_pack_service] = lambda: built
    app.dependency_overrides[get_current_user] = lambda: viewer
    with clock.frozen_at(NOW):
        yield


async def test_ac5_ae_contents_and_endpoint(client: httpx.AsyncClient, ae_home: None) -> None:
    pack = get_pack("AE")
    assert problems(pack) == []
    for key, fact in pack.keyed_facts():
        if key.startswith("tax_treatment:"):
            p = fact.provenance
            assert p.status is FactStatus.TO_VERIFY, key
            assert any(s.startswith("https://") for s in p.sources), key
            assert any(ACCESSED in s for s in p.sources), key
            assert p.verify, key
            assert p.verify.startswith("Tax adviser, United Arab Emirates:"), key

    r = await client.get(f"{PACKS_URL}/AE")
    assert r.status_code == 200, r.text
    body = r.json()
    [zero] = [t for t in body["tax_treatments"] if t["code"] == ZERO_RATED]
    assert (zero["effect"], zero["direction"], zero["destinations"]) == (
        "zero_rated",
        "export",
        ["abroad"],
    )
    assert (zero["status"], zero["e_invoice"], zero["legend"]) == (
        "to_verify",
        "UAE_E_INVOICE",
        None,
    )
    assert zero["evidence"]["deadline"]["days"] == 90
    assert zero["evidence"]["deadline"]["start"] == "time_of_supply"
    assert "BL" in zero["evidence"]["documents"]
    assert zero["evidence"]["consequence"].startswith("Standard rate (5%) applies")
    [scheme] = [s for s in body["e_invoice"] if s["code"] == "UAE_E_INVOICE"]
    assert [p["starts"] for p in scheme["phases"]][:3] == ["2027-01-01", "2027-07-01", "2027-10-01"]
    assert Decimal(scheme["phases"][0]["threshold"]) == Decimal("50000000")
    assert scheme["phases"][0]["currency"] == "AED"
    assert any(n.startswith(FX_NOTE) for n in body["notes"])


def test_ac5_verify_report_is_clean() -> None:
    _, result, rendered = vr.build()
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == rendered
    for item_id in (
        "AE-EXPORT-ZERO-RATE",
        "AE-EXPORT-EVIDENCE",
        "AE-DESIGNATED-ZONE-VAT",
        "AE-E-INVOICE-AMENDMENTS",
        "AE-MOFA-ATTESTATION",
        "AE-NO-EXCHANGE-CONTROL",
    ):
        assert result.marked_in.get(item_id), item_id
