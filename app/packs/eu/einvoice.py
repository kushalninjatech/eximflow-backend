"""EU member-state e-invoicing and e-reporting (#211, ADR 0330 "Member-state e-invoicing").

Each member state's own scheme is an `EInvoiceScheme` row with `member_state`, so
`get_pack("IT")` shows Italy's SDI and `get_pack("DE")` doesn't (`CountryPack.narrowed_to`). The
union-wide rows (`VIDA_DRR`) and France's existing `E_INVOICING_REPORTING` stay in
`app/packs/eu/facts.py`, unchanged. EximFlow records the reference a scheme gives an invoice; it
never transmits, clears or reports anything itself (GLOBAL_PLAN owner decision 3).

A member-state variant of a union treatment (`INTRA_EU_SUPPLY` for Italy, `EXPORT_EXEMPT` and
`INTRA_EU_SUPPLY` for Poland) names the scheme whose reference the invoice needs, only where the
scheme's law covers that supply. It is the union row with the link added: same code, legend and
evidence, so an invoice keeps its treatment code. The EU pack appends these variants after the
union rows; narrowing to the member state puts each variant in place of the union row it shadows
(`CountryPack.narrowed_to`), so the member state's invoice sees one option per code and the plain
`EU` pack's lookups still find the union rows.

Every datum is to verify (TICKET_STANDARD §10): sources were read on 2026-12-04 from the national
tax authorities' own pages and documents, and each row says what the tax adviser must check.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import date
from decimal import Decimal
from typing import Final

from app.packs.eu.facts import TAX_TREATMENTS
from app.packs.eu.pl_evidence import PL_EXPORT_EVIDENCE, PL_INTRA_EU_EVIDENCE
from app.packs.facts import (
    Destination,
    EInvoicePhase,
    EInvoiceScheme,
    EvidenceRule,
    TaxTreatment,
    to_verify,
)

READ_ON: Final = "(read 2026-12-04)"
DOMESTIC, UNION, ABROAD = Destination.DOMESTIC, Destination.UNION, Destination.ABROAD

# ---------------------------------------------------------------------------------------------
# Italy: Sistema di Interscambio (SDI)

# Agenzia delle Entrate, circolare 26/E of 13 Jul 2022: d.lgs. 127/2015 art. 1(3) (e-invoices
# through SDI between parties resident or established in Italy; flat-rate taxpayers from 1 Jul
# 2022 above EUR 25,000 and from 1 Jan 2024 the rest) and art. 1(3-bis) (cross-border data
# through SDI from 1 Jul 2022, by the invoice deadline, except operations with a customs bill
# (bolletta doganale) or an e-invoice; recipient code XXXXXXX). The EUR 25,000 threshold is the
# flat-rate taxpayers' only: the cross-border obligation has none. A scheme has one phase per
# start date (`EInvoiceScheme`), so the 1 Jul 2022 phase carries no `threshold` and states the
# flat-rate taxpayers' EUR 25,000 in its scope text, never as a gate on the cross-border data.
IT_CIRCULAR_26_2022: Final = (
    "https://www.agenziaentrate.gov.it/portale/documents/20143/4562953/"
    "circolare+n.+26+del+13.07.2022.pdf/1dd1ef7e-5561-a226-67f9-1848bb2d648f"
)
# Agenzia delle Entrate, circolare 13/E of 2 Jul 2018: the obligation applies to invoices issued
# from 1 Jan 2019 (legge 205/2017 art. 1, commi 909 and 916).
IT_CIRCULAR_13_2018: Final = (
    "https://www.agenziaentrate.gov.it/portale/documents/20143/297470/"
    "Circolare+n+13+del+02+luglio+2018_Circolare_13_02072018.pdf/"
    "da0b0db7-64eb-ac7b-c925-4fdbc776279d"
)
# Agenzia delle Entrate, Allegato A - Specifiche tecniche v1.10 (20 Nov 2026), re-read for #498:
# IdentificativoSDI, "Numero attribuito dal Sistema di Interscambio al file ricevuto", "Formato
# alfanumerico", 1 … 36; XSD IdentificativoSdI_Type is a string of minLength 1, maxLength 36. The
# id belongs to the file, which holds one invoice or a batch (lotto). §1.6: when the file fails
# SDI's checks it gets a ricevuta di scarto and "La fattura elettronica o il lotto di fatture
# elettroniche contenute nel file si considerano non emesse". v1.9.1 (31 Mar 2026) has the same
# type; the update list for v1.10 (D.Lgs 10/2026 references, RF21, RF13/RF19) doesn't touch it.
IT_SPECIFICHE: Final = (
    "https://www.agenziaentrate.gov.it/portale/documents/d/guest/"
    "allegato-a-specifiche-tecniche-vers-1-10"
)
IT_SPECIFICHE_1_9_1: Final = (
    "https://www.agenziaentrate.gov.it/portale/documents/d/guest/"
    "allegato-a-specifiche-tecniche-vers-1-9-1"
)
IT_SPECIFICHE_UPDATES: Final = (
    "https://www.agenziaentrate.gov.it/portale/documents/d/guest/"
    "motivi_dell_aggiornamento_20novembre2026"
)
SPECIFICHE_READ_ON: Final = "(read 2026-12-05)"
# Agenzia delle Entrate, Guida alla compilazione delle fatture elettroniche e dell'esterometro
# v1.9 (5 Mar 2024): natura N3.1 (exports) and N3.2 (intra-EU supplies) on invoices sent via SDI.
IT_GUIDA: Final = (
    "https://www.agenziaentrate.gov.it/portale/documents/20143/451259/"
    "Guida_compilazione-FE-Esterometro-V1.9_2024-03-05.pdf/67fe4c2d-1174-e8de-f1ee-cea77b7f5203"
)

SDI: Final = EInvoiceScheme(
    code="SDI",
    member_state="IT",
    name="Sistema di Interscambio (FatturaPA)",
    issued_through="SDI (Agenzia delle Entrate)",
    destinations=(DOMESTIC, UNION, ABROAD),
    reference_label="Identificativo SdI",
    reference_pattern=re.compile(r"[A-Za-z0-9]{1,36}"),
    phases=(
        EInvoicePhase(
            starts=date(2019, 1, 1),
            scope=(
                "Invoices for supplies between parties resident or established in Italy, issued "
                "only as e-invoices through SDI (d.lgs. 127/2015 art. 1(3))"
            ),
        ),
        EInvoicePhase(
            starts=date(2022, 7, 1),
            scope=(
                "Cross-border supplies, with no threshold: their data goes through SDI by the "
                "invoice deadline (recipient code XXXXXXX), except operations with a customs "
                "bill (bolletta doganale) or an e-invoice (d.lgs. 127/2015 art. 1(3-bis)). "
                "Separately, flat-rate taxpayers (forfettari) with prior-year revenue above "
                "EUR 25,000 join the e-invoicing obligation (art. 1(3)); that threshold applies "
                "to them only"
            ),
        ),
        EInvoicePhase(
            starts=date(2024, 1, 1),
            scope="Every other taxable person: no subjective exemption remains",
        ),
    ),
    notes=(
        "An intra-EU supply's invoice goes through SDI (natura N3.2) by the invoice deadline, "
        "with recipient code XXXXXXX when the customer has no SDI code.",
        "An export with a customs export declaration (bolletta doganale) needn't go through "
        "SDI; sending it (natura N3.1) is allowed.",
        "The Identificativo SdI is the number SDI gives the file it receives, so every invoice "
        "in a batch (lotto) sent as one file shares one id.",
        "A file SDI rejects (ricevuta di scarto) means its invoices count as not issued (si "
        "considerano non emesse): record the id from the ricevuta di consegna, or from the "
        "ricevuta di impossibilità di recapito (failed delivery), never from a rejection.",
    ),
    provenance=to_verify(
        f"{IT_CIRCULAR_26_2022} {READ_ON}",
        f"{IT_CIRCULAR_13_2018} {READ_ON}",
        f"{IT_SPECIFICHE} {SPECIFICHE_READ_ON}",
        f"{IT_SPECIFICHE_1_9_1} {SPECIFICHE_READ_ON}",
        f"{IT_SPECIFICHE_UPDATES} {SPECIFICHE_READ_ON}",
        f"{IT_GUIDA} {READ_ON}",
        what=(
            "Tax adviser (Italy): confirm the 2019, 1 Jul 2022 (cross-border data, no "
            "threshold; flat-rate taxpayers above EUR 25,000) and 1 Jan 2024 phases, the "
            "customs-bill exclusion for exports under d.lgs. 127/2015 art. 1(3-bis), and that "
            "the Identificativo SdI is alphanumeric up to 36 characters in the current "
            "Specifiche tecniche. The IdentificativoSdI definition was re-read in v1.10 (20 Nov "
            "2026): one id per file (a batch shares it), and a rejected file's invoices count as "
            "not issued."
        ),
    ),
)

# ---------------------------------------------------------------------------------------------
# Poland: Krajowy System e-Faktur (KSeF)

PL_SCOPE: Final = "https://ksef.podatki.gov.pl/informacje-ogolne-ksef-20/zakres-obowiazkowego-ksef/"
PL_ISSUING: Final = "https://ksef.podatki.gov.pl/ksef-news/wystawianie-i-otrzymywanie-faktur/"
# KSeF's own leaflet "Z czego składa się numer KSeF?" (the primary source for the shape):
# 9999999999-RRRRMMDD-FFFFFFFFFFFF-FF, the NIP, the date sent to KSeF, a 12-character technical
# part and a checksum.
PL_NUMBER: Final = "https://ksef.podatki.gov.pl/media/pebnjq5y/ksef-numer-ksef.pdf"
# Secondary, for the character set only: the KSeF 2.0 technical documentation the Ministry of
# Finance's IT centre (CIRF) publishes on GitHub says the number is always 35 characters, the
# technical part and the CRC-8 checksum in [0-9A-F]. No gov.pl page states the character set.
PL_NUMBER_DOCS: Final = "https://github.com/CIRFMF/ksef-docs/blob/main/faktury/numer-ksef.md"
PL_OUT_OF_SCOPE: Final = "sellers without a seat or fixed establishment in Poland are out of scope"

KSEF: Final = EInvoiceScheme(
    code="KSEF",
    member_state="PL",
    name="Krajowy System e-Faktur (KSeF)",
    issued_through="KSeF (Ministry of Finance)",
    destinations=(DOMESTIC, UNION, ABROAD),
    reference_label="Numer KSeF",
    reference_pattern=re.compile(r"\d{10}-\d{8}-[0-9A-F]{12}-[0-9A-F]{2}"),
    phases=(
        EInvoicePhase(
            starts=date(2026, 2, 1),
            scope=(
                "Taxpayers whose 2024 sales (tax included) exceeded PLN 200 m issue in KSeF; "
                f"every taxpayer receives through KSeF; {PL_OUT_OF_SCOPE}"
            ),
            threshold=Decimal("200000000"),
            currency="PLN",
        ),
        EInvoicePhase(
            starts=date(2026, 4, 1),
            scope=(
                "All other taxpayers issue in KSeF, except those invoicing at most PLN 10,000 "
                f"(gross) a month, relieved until the end of 2026; {PL_OUT_OF_SCOPE}"
            ),
        ),
        EInvoicePhase(
            starts=date(2027, 1, 1),
            scope=(
                "Taxpayers relieved in 2026 (at most PLN 10,000 gross invoiced a month) issue in "
                f"KSeF; {PL_OUT_OF_SCOPE}"
            ),
        ),
    ),
    notes=(
        "Invoices for intra-EU supplies, exports and services to foreign taxpayers are issued in "
        "KSeF; a foreign buyer gets the invoice outside KSeF as agreed, e.g. a PDF or printout "
        "with the QR code and the KSeF number.",
        "Out of scope: sales to consumers, the non-EU OSS and IOSS procedures, and a fixed "
        "establishment in Poland that doesn't take part in the supply.",
    ),
    provenance=to_verify(
        f"{PL_SCOPE} {READ_ON}",
        f"{PL_ISSUING} {READ_ON}",
        f"{PL_NUMBER} {READ_ON}",
        f"{PL_NUMBER_DOCS} {READ_ON}",
        what=(
            "Tax adviser (Poland): confirm the 1 Feb 2026 (PLN 200 m) and 1 Apr 2026 phases, the "
            "PLN 10,000 relief to the end of 2026, the exclusion of sellers without a Polish "
            "seat or fixed establishment, that exports and intra-EU supplies are issued in "
            "KSeF, and the 35-character KSeF number (shape from the ksef.podatki.gov.pl leaflet; "
            "upper-case hex technical part and checksum from the CIRF documentation)."
        ),
    ),
)

# ---------------------------------------------------------------------------------------------
# Germany: E-Rechnung (domestic B2B only)

_BMF_USTAE: Final = (
    "https://www.bundesfinanzministerium.de/Content/DE/Downloads/BMF_Schreiben/Steuerarten/"
    "Umsatzsteuer/Umsatzsteuer-Anwendungserlass/"
)
# BMF-Schreiben of 15 Oct 2024 (III C 2 - S 7287-a/23/10001 :007, BStBl I S. 1320), the primary
# source: Rn. 13 and 16 (only supplies between businesses established in Germany; if either is
# not, no e-invoice is required), Rn. 62 (receiving from 1 Jan 2025, no transition), Rn. 63
# (other invoices allowed to the end of 2026), Rn. 64 (prior-year total turnover under § 19 UStG
# of at most EUR 800,000: to the end of 2027), Rn. 65 (EDI to the end of 2027).
DE_BMF_2024: Final = (
    f"{_BMF_USTAE}2024-10-15-obligatorische-elektronische-rechnung.pdf?__blob=publicationFile&v=4"
)
# BMF-Schreiben of 15 Oct 2025 (III C 2 - S 7287-a/00019/007/243), UStAE 14.1 (4) and (6): the
# same scope rule, and tax-exempt supplies under § 4 Nr. 1 to 7 UStG (exports, intra-EU
# supplies) between two businesses established in Germany still need an e-invoice.
DE_BMF_2025: Final = (
    f"{_BMF_USTAE}2025-10-15-einfuehrung-obligatorische-e-rechnung.pdf?__blob=publicationFile&v=5"
)
DE_FAQ: Final = "https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html"

DE_E_RECHNUNG: Final = EInvoiceScheme(
    code="DE_E_RECHNUNG",
    member_state="DE",
    name="E-Rechnung (Germany)",
    issued_through="The business's own invoicing system (EN 16931 structured format)",
    destinations=(DOMESTIC,),
    phases=(
        EInvoicePhase(
            starts=date(2025, 1, 1),
            scope=(
                "Businesses established in Germany must be able to receive e-invoices for "
                "domestic B2B supplies"
            ),
        ),
        EInvoicePhase(
            starts=date(2027, 1, 1),
            scope=(
                "Issuers whose prior-year total turnover (§ 19 UStG) exceeded EUR 800,000 issue "
                "e-invoices for supplies between businesses established in Germany; the rest "
                "may still issue other invoices until the end of 2027"
            ),
            threshold=Decimal("800000"),
            currency="EUR",
        ),
        EInvoicePhase(
            starts=date(2028, 1, 1),
            scope="Every issuer, for supplies between businesses established in Germany",
        ),
    ),
    notes=(
        "Domestic B2B only: invoices to consumers, and the obligation of foreign businesses "
        "registered for VAT in Germany without a fixed establishment there, are outside it.",
        "The test is where both businesses are established, not where the goods go: if either "
        "is not established in Germany, no e-invoice is required; a tax-exempt supply (e.g. an "
        "intra-EU supply) between two businesses established in Germany still needs one.",
    ),
    provenance=to_verify(
        f"{DE_BMF_2024} {READ_ON}",
        f"{DE_BMF_2025} {READ_ON}",
        f"{DE_FAQ} {READ_ON}",
        what=(
            "Tax adviser (Germany): confirm that supplies to customers established abroad "
            "(exports and intra-EU supplies) are outside the obligation (BMF-Schreiben of 15 Oct "
            "2024, Rn. 13 and 16; 15 Oct 2025, UStAE 14.1 (4) and (6)), and the 2025 receiving, "
            "2027 (EUR 800,000) and 2028 phases (BMF-Schreiben of 15 Oct 2024, Rn. 62 to 64)."
        ),
    ),
)

# ---------------------------------------------------------------------------------------------
# Belgium: structured e-invoices over Peppol (domestic B2B)

BE_FAQ: Final = "https://einvoice.belgium.be/en/FAQ/general-questions-b2b"

BE_PEPPOL: Final = EInvoiceScheme(
    code="BE_PEPPOL",
    member_state="BE",
    name="Structured e-invoicing (Belgium, Peppol)",
    issued_through="The Peppol network (software connected to it)",
    destinations=(DOMESTIC,),
    phases=(
        EInvoicePhase(
            starts=date(2026, 1, 1),
            scope=(
                "Invoices between Belgian enterprises liable to VAT (B2B); VAT-registered "
                "persons not established in Belgium, without a permanent establishment, are "
                "not subject"
            ),
        ),
    ),
    provenance=to_verify(
        f"{BE_FAQ} {READ_ON}",
        what=(
            "Tax adviser (Belgium): confirm that invoices to customers outside Belgium (exports "
            "and intra-EU supplies) are outside the obligation, and the non-established "
            "exclusion (the FPS Finance page says the law is still being amended on this point)."
        ),
    ),
)

# ---------------------------------------------------------------------------------------------
# Spain: VERI*FACTU (verifiable invoicing systems)

ES_AMPLIACION: Final = (
    "https://sede.agenciatributaria.gob.es/Sede/iva/sistemas-informaticos-facturacion-verifactu/"
    "nota-informativa-ampliacion-plazo-adaptacion-facturacion.html"
)
ES_AMBITOS: Final = (
    "https://sede.agenciatributaria.gob.es/Sede/iva/sistemas-informaticos-facturacion-verifactu/"
    "preguntas-frecuentes/cuestiones-generales-ambitos-aplicacion.html"
)
ES_RDL_43_2026: Final = "https://www.boe.es/eli/es/rdl/2026/11/24/43"
# Mandatory B2B e-invoicing: Real Decreto 238/2026 (BOE-A-2026-7295) applies 12 months (turnover
# above EUR 8 m) and 24 months (everyone else) after the ministerial order on the public
# e-invoicing solution, Orden HAC/1028/2026 (BOE-A-2026-20587, in force 6 Oct 2026). Read, not
# loaded as a row yet (see the verify note below).
ES_RD_238_2026: Final = "https://www.boe.es/eli/es/rd/2026/03/25/238"
ES_ORDEN_HAC_1028_2026: Final = "https://www.boe.es/buscar/act.php?id=BOE-A-2026-20587"
ES_AEAT_ORDEN: Final = (
    "https://sede.agenciatributaria.gob.es/Sede/iva/novedades-iva/novedades-normativa-2026/"
    "orden-hac-1028-2026-2-electronica.html"
)

ES_VERIFACTU: Final = EInvoiceScheme(
    code="ES_VERIFACTU",
    member_state="ES",
    name="VERI*FACTU (verifiable invoicing systems, Spain)",
    issued_through="An invoicing system (SIF) that meets the Reglamento SIF (RD 1007/2023)",
    destinations=(DOMESTIC, UNION, ABROAD),
    phases=(
        EInvoicePhase(
            starts=date(2028, 10, 6),
            scope=(
                "Businesses and professionals established in Spain that issue invoices with an "
                "invoicing system, unless they report through SII or are under the Basque or "
                "Navarre foral regimes; systems must be adapted before 6 Oct 2028"
            ),
        ),
    ),
    notes=(
        "Every invoice the system issues is recorded, exports and intra-EU supplies included; "
        "the invoice carries a QR code.",
        "Mandatory B2B e-invoicing (Real Decreto 238/2026) applies 12 months (turnover above "
        "EUR 8 m) and 24 months (everyone else) after Orden HAC/1028/2026 came into force on "
        "6 Oct 2026, i.e. from 6 Oct 2027 and 6 Oct 2028 per the Agencia Tributaria; Real "
        "Decreto-ley 43/2026 ties the 6 Oct 2028 VERI*FACTU deadline to the last of these. "
        "Its scope and dates aren't loaded as a row yet.",
    ),
    provenance=to_verify(
        f"{ES_AMPLIACION} {READ_ON}",
        f"{ES_AMBITOS} {READ_ON}",
        f"{ES_RDL_43_2026} {READ_ON}",
        f"{ES_RD_238_2026} {READ_ON}",
        f"{ES_ORDEN_HAC_1028_2026} {READ_ON}",
        f"{ES_AEAT_ORDEN} {READ_ON}",
        what=(
            "Tax adviser (Spain): confirm the 6 Oct 2028 deadline set by Real Decreto-ley "
            "43/2026, the exclusions (SII, foral territories), and the B2B e-invoicing dates in "
            "the note (Real Decreto 238/2026, Orden HAC/1028/2026)."
        ),
    ),
)
# TODO(verify): Spain's mandatory B2B e-invoicing (Real Decreto 238/2026) has no row yet. The
# order that starts its clock is in force (Orden HAC/1028/2026, 6 Oct 2026, ES_ORDEN_HAC_1028_2026),
# so its dates (6 Oct 2027 above EUR 8 m, 6 Oct 2028 the rest) can be sourced; next step: read
# RD 238/2026 (ES_RD_238_2026) for its scope (which supplies, which destinations) and add the row.

MEMBER_STATE_E_INVOICE: Final = (SDI, KSEF, DE_E_RECHNUNG, BE_PEPPOL, ES_VERIFACTU)

# ---------------------------------------------------------------------------------------------
# Member-state variants of the union treatments, linking the scheme the invoice's reference
# comes from. Same code, legend and evidence as the union row; only the link and the provenance
# of the link are new.

_UNION: Final = {t.code: t for t in TAX_TREATMENTS}


def _variant(
    code: str,
    member_state: str,
    scheme: EInvoiceScheme,
    note: str,
    *,
    evidence: EvidenceRule | None = None,
) -> TaxTreatment:
    """The union row with the scheme link; `evidence`, when given, is the member state's own
    rule in place of the union rule's copy (#515)."""
    union = _UNION[code]
    if evidence is None and union.evidence is not None:
        # Its own copy: a fact appears once in a pack (nested facts are told apart by identity).
        evidence = dataclasses.replace(union.evidence)
    return dataclasses.replace(
        union,
        member_state=member_state,
        e_invoice=scheme.code,
        evidence=evidence,
        notes=(*union.notes, note),
        provenance=dataclasses.replace(
            scheme.provenance,
            verify=(
                f"Tax adviser ({member_state}): confirm that this supply's invoice needs the "
                f"{scheme.reference_label} ({scheme.name}); the treatment itself is the union "
                f"row's ({code})."
            ),
        ),
    )


MEMBER_STATE_TREATMENTS: Final = (
    _variant(
        "INTRA_EU_SUPPLY",
        "IT",
        SDI,
        "Italy: the invoice goes through SDI by the invoice deadline; record its Identificativo "
        "SdI.",
    ),
    _variant(
        "EXPORT_EXEMPT",
        "PL",
        KSEF,
        "Poland: the invoice is issued in KSeF; record its KSeF number.",
        evidence=PL_EXPORT_EVIDENCE,
    ),
    _variant(
        "INTRA_EU_SUPPLY",
        "PL",
        KSEF,
        "Poland: the invoice is issued in KSeF; record its KSeF number.",
        evidence=PL_INTRA_EU_EVIDENCE,
    ),
)
