"""EU member-state e-invoicing (#211, ADR 0330 "Member-state e-invoicing"): Italy's SDI, Poland's
KSeF, Germany's E-Rechnung, Belgium's Peppol and Spain's VERI*FACTU as member-state schemes, and
the treatment variants that ask an invoice for the scheme's reference. References are synthetic.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import TradeDirection
from app.packs.base import CountryPack
from app.packs.eu import einvoice
from app.packs.eu import vat as eu_vat
from app.packs.eu.einvoice import (
    MEMBER_STATE_E_INVOICE,
    MEMBER_STATE_TREATMENTS,
)
from app.packs.eu.facts import E_INVOICE, TAX_TREATMENTS
from app.packs.eu.pack import PACK
from app.packs.facts import Destination, FactStatus, TaxTreatment
from app.packs.registry import get_pack
from app.services.invoice_tax.selection import (
    EInvoiceProblem,
    default_treatment,
    e_invoice_problem,
    known_treatment,
    select,
)
from tests.packs.pack_contents import problems

EXPORT = TradeDirection.EXPORT
TODAY = date(2026, 12, 4)
KSEF_NUMBER = "1234567890-20260401-0123456789AB-3F"  # synthetic, the documented shape
SDI_ID = "12345678901"  # synthetic


def _default(code: str, dest: Destination, *ids: str) -> TaxTreatment | None:
    return default_treatment(
        get_pack(code), direction=EXPORT, on=TODAY, dest=dest, buyer_id_types=ids
    )


# ---------------------------------------------------------------------------------------------
# AC1: narrowing


def test_ac1_sdi_only_for_italy() -> None:
    sdi = get_pack("IT").e_invoice_scheme("SDI")
    assert sdi is not None
    assert (sdi.member_state, sdi.reference_label) == ("IT", "Identificativo SdI")
    assert get_pack("DE").e_invoice_scheme("SDI") is None
    assert get_pack("FR").e_invoice_scheme("SDI") is None
    # Every member state sees only its own scheme, and the union-wide rows stay.
    for scheme in MEMBER_STATE_E_INVOICE:
        assert scheme.member_state is not None
        own = get_pack(scheme.member_state)
        assert own.e_invoice_scheme(scheme.code) is scheme
        assert own.e_invoice_scheme("VIDA_DRR") is not None
        others = {s.member_state for s in MEMBER_STATE_E_INVOICE} - {scheme.member_state}
        for other in others:
            assert other is not None
            assert get_pack(other).e_invoice_scheme(scheme.code) is None
    # The plain EU pack lists every member state's scheme with its member state.
    codes = {(s.code, s.member_state) for s in get_pack("EU").e_invoice}
    assert {(s.code, s.member_state) for s in MEMBER_STATE_E_INVOICE} <= codes


def test_ac1_sdi_reference_and_scope() -> None:
    sdi = get_pack("IT").e_invoice_scheme("SDI")
    assert sdi is not None
    assert set(sdi.destinations) == {Destination.DOMESTIC, Destination.UNION, Destination.ABROAD}
    assert sdi.required_from == date(2019, 1, 1)
    assert [p.starts for p in sdi.phases] == [date(2019, 1, 1), date(2022, 7, 1), date(2024, 1, 1)]
    # The cross-border obligation has no threshold; EUR 25,000 gates only flat-rate taxpayers,
    # so it is in the scope text, not the phase's `threshold` (one phase per start date).
    cross_border = sdi.phases[1]
    assert "XXXXXXX" in cross_border.scope
    assert "bolletta doganale" in cross_border.scope
    assert (cross_border.threshold, cross_border.currency) == (None, None)
    assert "flat-rate taxpayers" in cross_border.scope
    assert "EUR 25,000" in cross_border.scope
    assert all(p.threshold is None for p in sdi.phases)
    pack = get_pack("IT")
    assert e_invoice_problem(pack, "SDI", SDI_ID, on=TODAY) == (sdi, None)
    assert e_invoice_problem(pack, "sdi", " 1a2B3c ", on=TODAY)[1] is None
    for bad in ("1234-5678", "x" * 37, "   "):
        assert e_invoice_problem(pack, "SDI", bad, on=TODAY)[1] is EInvoiceProblem.REFERENCE_INVALID
    assert e_invoice_problem(get_pack("DE"), "SDI", SDI_ID, on=TODAY) == (
        None,
        EInvoiceProblem.SCHEME_UNKNOWN,
    )


# ---------------------------------------------------------------------------------------------
# AC2: KSeF phases and scope


def test_ac2_ksef_phases_and_scope() -> None:
    pl = get_pack("PL")
    ksef = pl.e_invoice_scheme("KSEF")
    assert ksef is not None
    assert ksef.member_state == "PL"
    assert ksef.reference_label == "Numer KSeF"
    first, second, third = ksef.phases
    assert (first.starts, first.threshold, first.currency) == (
        date(2026, 2, 1),
        Decimal("200000000"),
        "PLN",
    )
    assert "PLN 200 m" in first.scope
    assert (second.starts, second.threshold, second.currency) == (date(2026, 4, 1), None, None)
    assert "All other taxpayers" in second.scope
    assert third.starts == date(2027, 1, 1)
    assert ksef.required_from == date(2026, 2, 1)
    # A seller without a Polish seat or fixed establishment is out of scope, in every phase.
    for phase in ksef.phases:
        assert "without a seat or fixed establishment in Poland are out of scope" in phase.scope
    # Exports and intra-EU supplies are issued in KSeF too.
    assert ksef.covers_exports
    assert Destination.UNION in ksef.destinations
    assert get_pack("DE").e_invoice_scheme("KSEF") is None


def test_ac2_ksef_number_shape() -> None:
    pl = get_pack("PL")
    assert e_invoice_problem(pl, "KSEF", KSEF_NUMBER, on=TODAY)[1] is None
    for bad in (
        "1234567890-20260401-0123456789ab-3f",  # lowercase hex
        "123456789-20260401-0123456789AB-3F",  # 9-digit NIP
        "1234567890-2026041-0123456789AB-3F",  # 7-digit date
        "1234567890-20260401-0123456789AG-3F",  # G is not hex
        "1234567890202604010123456789AB3F",  # no hyphens
    ):
        problem = e_invoice_problem(pl, "KSEF", bad, on=TODAY)[1]
        assert problem is EInvoiceProblem.REFERENCE_INVALID, bad


# ---------------------------------------------------------------------------------------------
# AC3: which invoices need a reference


def test_ac3_it_export_requires_sdi_de_does_not() -> None:
    """Italy: an invoice for an intra-EU supply goes through SDI (d.lgs. 127/2015 art. 1(3-bis)),
    so its treatment names SDI. A non-EU export has a customs export declaration (bolletta
    doganale), which the same article excludes from SDI, so the sourced answer is that it
    needs no SDI reference (ADR 0330 "Member-state e-invoicing"). Germany's scheme is domestic
    only: no German export or intra-EU invoice asks for a reference."""
    intra = _default("IT", Destination.UNION, "VAT")
    assert intra is not None
    assert (intra.code, intra.member_state, intra.e_invoice) == ("INTRA_EU_SUPPLY", "IT", "SDI")
    known = known_treatment(get_pack("IT"), "INTRA_EU_SUPPLY", direction=EXPORT, on=TODAY)
    assert known is intra
    it_export = _default("IT", Destination.ABROAD)
    assert it_export is not None
    assert (it_export.code, it_export.e_invoice) == ("EXPORT_EXEMPT", None)

    for dest, ids in ((Destination.ABROAD, ()), (Destination.UNION, ("VAT",))):
        de = _default("DE", dest, *ids)
        assert de is not None
        assert de.member_state is None
        assert de.e_invoice is None
    de_scheme = get_pack("DE").e_invoice_scheme("DE_E_RECHNUNG")
    assert de_scheme is not None
    assert de_scheme.destinations == (Destination.DOMESTIC,)
    assert not de_scheme.covers_exports
    assert [p.starts for p in de_scheme.phases] == [
        date(2025, 1, 1),
        date(2027, 1, 1),
        date(2028, 1, 1),
    ]
    assert (de_scheme.phases[1].threshold, de_scheme.phases[1].currency) == (
        Decimal("800000"),
        "EUR",
    )
    # The BMF letters are the primary sources for the phases, the threshold and the scope.
    de_sources = " ".join(de_scheme.provenance.sources)
    assert "bundesfinanzministerium.de/Content/DE/Downloads/BMF_Schreiben/" in de_sources
    for letter in ("2024-10-15-obligatorische-elektronische-rechnung", "2025-10-15-einfuehrung"):
        assert letter in de_sources
    de_treatments = get_pack("DE").tax_treatments
    assert all(t.e_invoice is None for t in de_treatments)


def test_ac3_pl_export_and_intra_eu_name_ksef() -> None:
    export = _default("PL", Destination.ABROAD)
    intra = _default("PL", Destination.UNION, "VAT")
    assert export is not None
    assert intra is not None
    assert (export.code, export.member_state, export.e_invoice) == ("EXPORT_EXEMPT", "PL", "KSEF")
    assert (intra.code, intra.member_state, intra.e_invoice) == ("INTRA_EU_SUPPLY", "PL", "KSEF")


@pytest.mark.parametrize("code", ["BE", "ES", "FR", "NL"])
def test_ac3_no_reference_where_no_scheme_link_is_sourced(code: str) -> None:
    for dest, ids in ((Destination.ABROAD, ()), (Destination.UNION, ("VAT",))):
        treatment = _default(code, dest, *ids)
        assert treatment is not None
        assert treatment.e_invoice is None


def test_ac3_variants_keep_the_union_rows_contents() -> None:
    union = {t.code: t for t in TAX_TREATMENTS}
    for variant in MEMBER_STATE_TREATMENTS:
        base = union[variant.code]
        assert variant.member_state is not None
        assert (variant.name, variant.legend, variant.legend_verbatim, variant.effect) == (
            base.name,
            base.legend,
            base.legend_verbatim,
            base.effect,
        )
        assert (variant.destinations, variant.buyer_registered, variant.buyer_ids) == (
            base.destinations,
            base.buyer_registered,
            base.buyer_ids,
        )
        if variant.member_state != "PL":
            assert variant.evidence == base.evidence
        assert variant.notes[: len(base.notes)] == base.notes
        # The link only where the scheme covers the supply, for the scheme's own member state.
        scheme = next(s for s in MEMBER_STATE_E_INVOICE if s.code == variant.e_invoice)
        assert scheme.member_state == variant.member_state
        assert set(variant.destinations) <= set(scheme.destinations)
    # Appended after the union rows (append-only); the plain EU pack still finds the union rows.
    assert PACK.tax_treatments[-len(MEMBER_STATE_TREATMENTS) :] == MEMBER_STATE_TREATMENTS
    for code in union:
        assert get_pack("EU").tax_treatment(code) is union[code]


def test_ac3_narrowing_puts_the_variant_in_place_of_the_union_row() -> None:
    union_codes = [t.code for t in TAX_TREATMENTS if t.member_state is None]
    for member_state in ("IT", "PL"):
        pack = get_pack(member_state)
        own = {t.code: t for t in MEMBER_STATE_TREATMENTS if t.member_state == member_state}
        # Same codes in the same order as the union rows; each shadowed row is the variant.
        assert [t.code for t in pack.tax_treatments] == union_codes
        for t in pack.tax_treatments:
            assert t is own.get(t.code, t)
            assert t.member_state in (None, member_state)
        for code, variant in own.items():
            assert pack.tax_treatment(code) is variant
    # A member state without variants keeps the union rows as they are.
    assert get_pack("DE").tax_treatments == tuple(
        t for t in TAX_TREATMENTS if t.member_state in (None, "DE")
    )


def _member_states() -> list[str]:
    return sorted({*eu_vat.MEMBER_STATES, "XI"})


@pytest.mark.parametrize("member_state", _member_states())
def test_ac3_invoice_options_have_unique_codes(member_state: str) -> None:
    """The invoice-tax API lists one option per code: a member-state variant replaces the union
    row it shadows rather than appearing beside it."""
    pack = get_pack(member_state)
    for direction in TradeDirection:
        for dest in Destination:
            for ids in ((), ("VAT",), ("VAT", "EORI")):
                selection = select(
                    pack, direction=direction, on=TODAY, dest=dest, buyer_id_types=ids
                )
                codes = [o.treatment.code for o in selection.options]
                assert len(codes) == len(set(codes)), (member_state, direction, dest, ids, codes)
                if selection.default is not None:
                    chosen = known_treatment(
                        pack, selection.default.code, direction=direction, on=TODAY
                    )
                    assert chosen is selection.default


def test_ac3_it_intra_eu_options_name_sdi_once() -> None:
    selection = select(
        get_pack("IT"), direction=EXPORT, on=TODAY, dest=Destination.UNION, buyer_id_types=["VAT"]
    )
    intra = [o for o in selection.options if o.treatment.code == "INTRA_EU_SUPPLY"]
    assert len(intra) == 1
    assert intra[0].applicable
    assert (intra[0].treatment.member_state, intra[0].treatment.e_invoice) == ("IT", "SDI")


def test_ac3_spain_and_belgium_schemes() -> None:
    be = get_pack("BE").e_invoice_scheme("BE_PEPPOL")
    assert be is not None
    assert be.destinations == (Destination.DOMESTIC,)
    assert be.required_from == date(2026, 1, 1)
    assert "not established in Belgium" in be.phases[0].scope
    es = get_pack("ES").e_invoice_scheme("ES_VERIFACTU")
    assert es is not None
    assert es.required_from == date(2028, 10, 6)
    assert es.covers_exports
    assert es.reference_label is None  # no per-invoice reference to record
    assert get_pack("IT").e_invoice_scheme("ES_VERIFACTU") is None


# ---------------------------------------------------------------------------------------------
# AC4: provenance, and the existing facts unchanged


def test_ac4_sources_and_existing_unchanged() -> None:
    added = (*MEMBER_STATE_E_INVOICE, *MEMBER_STATE_TREATMENTS)
    for fact in added:
        p = fact.provenance
        assert p.status is FactStatus.TO_VERIFY
        assert p.verify
        assert "Tax adviser" in p.verify
        assert p.sources
        for source in p.sources:
            assert source.startswith("https://")
            # Each source carries its read date; later tickets re-read sources on later dates.
            assert re.search(r"\(read \d{4}-\d{2}-\d{2}\)$", source), source
    assert einvoice.READ_ON == "(read 2026-12-04)"
    # National tax authorities are the primary sources.
    hosts = " ".join(s for f in MEMBER_STATE_E_INVOICE for s in f.provenance.sources)
    for host in (
        "agenziaentrate.gov.it",
        "ksef.podatki.gov.pl",
        "bundesfinanzministerium.de",
        "einvoice.belgium.be",
        "sede.agenciatributaria.gob.es",
    ):
        assert host in hosts

    # The existing union and member-state rows are in the pack as they were (same objects).
    for row in (*TAX_TREATMENTS, *E_INVOICE):
        assert any(row is r for r in (*PACK.tax_treatments, *PACK.e_invoice))
    statuses = {(t.code, t.member_state): t.status for t in TAX_TREATMENTS}
    expected = {
        ("EXPORT_EXEMPT", None): FactStatus.TO_VERIFY,
        ("INTRA_EU_SUPPLY", None): FactStatus.VERIFIED,
        ("REVERSE_CHARGE", None): FactStatus.VERIFIED,
    }
    for key, status in expected.items():
        assert statuses[key] is status
    assert all(t.e_invoice is None for t in TAX_TREATMENTS)
    schemes = {(s.code, s.member_state): s.status for s in E_INVOICE}
    assert schemes[("VIDA_DRR", None)] is FactStatus.VERIFIED
    assert schemes[("E_INVOICING_REPORTING", "FR")] is FactStatus.VERIFIED
    fr = get_pack("FR").e_invoice_scheme("E_INVOICING_REPORTING")
    assert fr is not None
    assert fr in E_INVOICE


# ---------------------------------------------------------------------------------------------
# AC5: contents check


@pytest.mark.parametrize("code", ["EU", "IT", "PL", "FR", "DE", "BE", "ES"])
def test_ac5_member_state_contents_clean(code: str) -> None:
    pack: CountryPack = get_pack(code)
    assert problems(pack) == []
