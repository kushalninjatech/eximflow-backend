"""European Union: pack framework v2 facts (ADR 0230). Sources: docs/product/research/global/
europe.md §1 and GLOBAL_PLAN §5.3; each fact cites the primary source it was read on, or says what
is still to verify. Facts with a `member_state` apply only there (`CountryPack.narrowed_to`)."""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES, PackParameter, RegistrationType
from app.packs.facts import (
    CUSTOMS_VALUE,
    AdvanceFiling,
    CustomsValueRule,
    DeadlineEvent,
    Destination,
    EInvoicePhase,
    EInvoiceScheme,
    EvidenceRule,
    FilingDeadline,
    FilingParty,
    HolidaySource,
    ImportLevy,
    PackCalendar,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    TransportMode,
    ValueBasis,
    Weekday,
    to_verify,
    verified,
)

INVOICING: Final = "https://taxation-customs.ec.europa.eu/taxation/vat/vat-businesses/invoicing_en"
VAT_DIRECTIVE: Final = (
    "https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:02006L0112-20250101"
)
AO_147: Final = "https://www.gesetze-im-internet.de/ao_1977/__147.html"
FR_RECORDS: Final = "https://entreprendre.service-public.gouv.fr/vosdroits/F10029"
# #657 re-check of the Netherlands' business records (read 2026-12-10): AWR art. 52(4) (seven
# years, no start rule), Wet OB 1968 art. 34a (immovable property: nine years after the year of
# first use) and art. 28sj (Union scheme: ten years after the year of the transaction), and the
# Belastingdienst's page, which starts the period when a record loses its current value
# ("Vervalt de actualiteitswaarde? Dan begint de bewaartermijn").
NL_AWR: Final = "https://wetten.overheid.nl/BWBR0002320/2026-01-01"
NL_WET_OB: Final = "https://wetten.overheid.nl/BWBR0002629/2026-01-01"
NL_BEWAREN: Final = (
    "https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/zakelijk/"
    "ondernemen/administratie/hoelang-moet-u-gegevens-bewaren"
)
NL_RECHECK_READ: Final = "(read 2026-12-10)"
ACCOUNTING_VOUCHERS: Final = ("CI", "FREIGHT_INV", "PAYMENT_ADVICE")
# The research's suggested wording (europe.md §1 row 5a), printed with its en dash.
EXPORT_LEGEND: Final = "VAT exempt – export, Article 146(1)(a) Directive 2006/112/EC"  # noqa: RUF001
INTRA_EU_LEGEND: Final = "VAT exempt – intra-Community supply, Article 138(1) Directive 2006/112/EC"  # noqa: RUF001
# Proof of export and of intra-Community dispatch (#514), all read 2026-12-05.
VAT_DIRECTIVE_READ: Final = f"{VAT_DIRECTIVE} (art. 131, art. 146(1)(a); read 2026-12-05)"
VAT_DIRECTIVE_INTRA_READ: Final = f"{VAT_DIRECTIVE} (art. 131, art. 138; read 2026-12-05)"
UCC_IA: Final = (
    "https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=CELEX:02015R2447-20260701 "
    "(Implementing Regulation (EU) 2015/2447 art. 334(1), art. 335, consolidated 01.07.2026; "
    "read 2026-12-05)"
)
REG_2018_1912: Final = (
    "https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32018R1912 "
    "(Implementing Regulation (EU) 2018/1912 inserting art. 45a into Regulation 282/2011; "
    "read 2026-12-05)"
)
# Art. 45a(3)(a): documents relating to the dispatch or transport ("such as a signed CMR document
# or note, a bill of lading, an airfreight invoice or an invoice from the carrier").
TRANSPORT_EVIDENCE: Final = ("CMR", "BL", "SWB", "AWB", "FREIGHT_INV")
# Art. 45a(3)(b)(i): an insurance policy for the transport, or bank documents proving its payment.
# (b)(ii) and (b)(iii) (a public authority's or a warehouse keeper's confirmation) have no type.
OTHER_EVIDENCE: Final = ("INS", "PAYMENT_ADVICE")
# Art. 45a(1): two items of (a), or one of (a) with one of (b)(i); every pair of two different
# (a) codes, then every (a, b) pair.
INTRA_EU_EVIDENCE_SETS: Final = (
    *itertools.combinations(TRANSPORT_EVIDENCE, 2),
    *itertools.product(TRANSPORT_EVIDENCE, OTHER_EVIDENCE),
)
OWN_WORDING: Final = (
    "The legend is EximFlow's wording: art. 226(11) asks for a reference to the exempting "
    "provision, worded as the supplier chooses."
)

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_EXEMPT",
        name="Export outside the EU, VAT exempt",
        applies_when=(
            "Goods dispatched or transported outside the EU by or on behalf of the supplier "
            "(art. 146(1)(a)), or by or on behalf of a customer not established in the member "
            "state (art. 146(1)(b))"
        ),
        legal_basis="Directive 2006/112/EC art. 146(1)(a), (b); invoice reference under "
        "art. 226(11)",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        legend=EXPORT_LEGEND,
        legend_required=True,
        # No union deadline: art. 131 leaves the conditions of the exemption to member states.
        evidence=EvidenceRule(
            documents=("CUSTOMS_DEC", "EXIT_CONFIRMATION"),
            deadline=None,
            consequence=None,
            provenance=to_verify(
                VAT_DIRECTIVE_READ,
                UCC_IA,
                what=(
                    "The export declaration and customs' certification of exit: \"The customs "
                    "office of export shall certify the exit of the goods to the declarant or the "
                    'exporter" (Reg. 2015/2447 art. 334(1)). No union deadline: art. 131 leaves '
                    "the conditions to member states, so what each one accepts as VAT proof, and "
                    "by when, is national. Where exit is not confirmed 90 days after release, "
                    "customs may enquire (art. 335(1)) and accept other proof (art. 335(4)(a)-(g): "
                    "signed delivery note, proof of payment, invoice, delivery note, a document "
                    "from the operator who took the goods out, a document processed by customs, "
                    "supply records); the certification then still comes from customs."
                ),
            ),
        ),
        notes=(OWN_WORDING,),
        provenance=to_verify(
            INVOICING,
            VAT_DIRECTIVE,
            what=(
                "Art. 146 itself was not retrievable on EUR-Lex during research; the invoice "
                "reference rule (art. 226(11)) is verified on the Commission's invoicing page."
            ),
        ),
    ),
    TaxTreatment(
        code="INTRA_EU_SUPPLY",
        name="Intra-Community supply, VAT exempt",
        applies_when="Goods dispatched to a taxable person registered for VAT in another member "
        "state",
        legal_basis="Directive 2006/112/EC art. 138(1); invoice reference under art. 226(11)",
        destinations=(Destination.UNION,),
        effect=TaxEffect.ZERO_RATED,
        buyer_registered=True,
        buyer_ids=("VAT",),
        legend=INTRA_EU_LEGEND,
        legend_required=True,
        notes=(
            "The buyer's VAT number also goes on the recapitulative statement.",
            OWN_WORDING,
        ),
        # Art. 45a presumption of Regulation 282/2011, as alternatives only; no union deadline
        # (art. 131). Its own fact: the treatment's fields and provenance are unchanged.
        evidence=EvidenceRule(
            documents=(),
            any_of=INTRA_EU_EVIDENCE_SETS,
            deadline=None,
            consequence=None,
            provenance=to_verify(
                REG_2018_1912,
                VAT_DIRECTIVE_INTRA_READ,
                what=(
                    "Art. 45a of Regulation 282/2011 (applies from 1 Jan 2020, Reg. 2018/1912 "
                    "art. 2): two non-contradictory items of category (a) (a signed CMR, a bill "
                    "of lading, an airfreight invoice or the carrier's invoice; SWB and AWB are "
                    "read as 'such as' examples), or one item of (a) with one of (b): an "
                    "insurance policy for the transport or bank documents proving its payment "
                    "((b)(i)); (b)(ii) a public authority's (e.g. a notary's) confirmation of "
                    "arrival and (b)(iii) a warehouse keeper's receipt in the destination member "
                    "state also count but have no document type. Not checked by the data: the "
                    "items must be issued by two different parties independent of each other, of "
                    "the vendor and of the acquirer; when the acquirer transports, the vendor "
                    "also needs the acquirer's written statement, furnished by the tenth day of "
                    "the month following the supply (art. 45a(1)(b)(i)); the tax authority may "
                    "rebut the presumption (art. 45a(2)). No union deadline: art. 131 leaves the "
                    "conditions to member states."
                ),
            ),
        ),
        provenance=verified(INVOICING, VAT_DIRECTIVE),
    ),
    TaxTreatment(
        code="REVERSE_CHARGE",
        name="Reverse charge",
        applies_when="The customer is liable for the VAT on the supply",
        legal_basis="Directive 2006/112/EC art. 226(11a)",
        destinations=(Destination.UNION,),
        effect=TaxEffect.REVERSE_CHARGE,
        buyer_registered=True,
        buyer_ids=("VAT",),
        legend="Reverse charge",
        legend_required=True,
        legend_verbatim=True,
        notes=("The mention can't be replaced by a reference to an exemption (CJEU C-247/21).",),
        provenance=verified(INVOICING),
    ),
)

E_INVOICE: Final = (
    EInvoiceScheme(
        code="VIDA_DRR",
        name="ViDA digital reporting (cross-border B2B)",
        issued_through="Member-state digital reporting systems",
        destinations=(Destination.UNION,),
        phases=(
            EInvoicePhase(
                starts=date(2030, 7, 1),
                scope="Cross-border B2B transactions between member states",
            ),
        ),
        notes=(
            "Directive (EU) 2025/516, Regulation (EU) 2025/517 and Implementing Regulation (EU) "
            "2025/518, in force 14 Apr 2025.",
            "Member states may require domestic e-invoicing without a derogation from "
            "14 Apr 2025; national real-time reporting systems converge by 1 Jan 2035.",
        ),
        provenance=verified(
            "https://taxation-customs.ec.europa.eu/taxation/vat/vat-digital-age-vida_en"
        ),
    ),
    EInvoiceScheme(
        code="E_INVOICING_REPORTING",
        member_state="FR",
        name="E-invoicing and e-reporting (France)",
        issued_through="An accredited platform (plateforme agréée)",
        destinations=(Destination.DOMESTIC, Destination.UNION, Destination.ABROAD),
        phases=(
            EInvoicePhase(
                starts=date(2026, 9, 1),
                scope=(
                    "Large companies and intermediate-size companies (ETI) issue and report; "
                    "every company must be able to receive e-invoices"
                ),
            ),
            EInvoicePhase(
                starts=date(2027, 9, 1),
                scope="Small and medium-sized companies (PME) and micro-enterprises",
            ),
        ),
        notes=(
            "E-invoicing covers domestic B2B supplies; exports and intra-EU supplies are "
            "e-reported (transactions internationales).",
        ),
        provenance=verified("https://entreprendre.service-public.gouv.fr/actualites/A18953"),
    ),
)

_CALENDAR_YEAR_ASSUMED = (
    "The period is verified; its start is not stated on the source page, so the end of the "
    "calendar year is assumed."
)
RETENTION: Final = (
    RetentionRule(
        code="CUSTOMS_DOCUMENTS",
        name="Customs declarations",
        years=3,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="Regulation (EU) 952/2013 (Union Customs Code) art. 51: at least 3 years",
        document_types=("CUSTOMS_DEC",),
        provenance=to_verify(FR_RECORDS, what=_CALENDAR_YEAR_ASSUMED),
    ),
    RetentionRule(
        code="BOOKS_AND_CUSTOMS_DOCUMENTS",
        member_state="DE",
        name="Books, annual statements and customs documents",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Abgabenordnung §147(1) Nr. 1 and 4a, (3), (4): ten years from the end of the "
            "calendar year; customs documents under UCC art. 15(1) and 163"
        ),
        document_types=("CUSTOMS_DEC",),
        provenance=verified(AO_147, "https://www.gesetze-im-internet.de/hgb/__257.html"),
    ),
    RetentionRule(
        code="ACCOUNTING_VOUCHERS",
        member_state="DE",
        name="Accounting vouchers (Buchungsbelege), invoices included",
        years=8,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="Abgabenordnung §147(1) Nr. 4, (3), (4): eight years from the end of the "
        "calendar year",
        document_types=ACCOUNTING_VOUCHERS,
        provenance=verified(AO_147, "https://www.gesetze-im-internet.de/hgb/__257.html"),
    ),
    RetentionRule(
        code="COMMERCIAL_LETTERS",
        member_state="DE",
        name="Commercial letters received and copies of those sent",
        years=6,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="Abgabenordnung §147(1), (3), (4): six years from the end of the calendar year",
        provenance=verified(AO_147, "https://www.gesetze-im-internet.de/hgb/__257.html"),
    ),
    RetentionRule(
        code="BOOKS_AND_INVOICES",
        member_state="FR",
        name="Accounting books and supporting documents, invoices included",
        years=10,
        start=StartEvent.END_OF_FISCAL_YEAR,
        legal_basis="Code de commerce art. L123-22: ten years from the close of the financial year",
        document_types=ACCOUNTING_VOUCHERS,
        provenance=verified(FR_RECORDS),
    ),
    RetentionRule(
        code="TAX_RECORDS",
        member_state="FR",
        name="Tax documents",
        years=6,
        start=StartEvent.ISSUE,
        legal_basis=(
            "Livre des procédures fiscales art. L102 B: six years from the last operation in the "
            "books or the date the documents were drawn up"
        ),
        provenance=verified(FR_RECORDS),
    ),
    RetentionRule(
        code="BUSINESS_RECORDS",
        member_state="NL",
        name="Business records",
        years=7,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis=(
            "Algemene wet inzake rijksbelastingen art. 52(4): business records kept for seven years"
        ),
        document_types=tuple(sorted(TRADE_RECORD_TYPES)),
        notes=(
            "Immovable-property records: nine years after the year of first use; One Stop Shop (Union scheme) records: ten years after the year of the transaction.",
            "The Belastingdienst starts the seven years when a record loses its current value "
            "(actualiteitswaarde); EximFlow counts from the end of the record's calendar year.",
        ),
        provenance=to_verify(
            "https://business.gov.nl/regulation/keeping-business-records/",
            f"{NL_AWR} (art. 52(4)) {NL_RECHECK_READ}",
            f"{NL_WET_OB} (art. 34a, art. 28sj) {NL_RECHECK_READ}",
            f"{NL_BEWAREN} {NL_RECHECK_READ}",
            what=(
                "The periods are verified (AWR art. 52(4): seven years; Wet OB 1968 art. 34a and "
                "art. 28sj: immovable property and the Union scheme). The law states no start; "
                "the Belastingdienst counts from when a record loses its current value "
                "(actualiteitswaarde), so the end of the record's calendar year is an "
                "assumption: a tax adviser confirms it is never earlier for trade records."
            ),
        ),
    ),
)

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.CIF,
        description=(
            "Transaction value plus transport and insurance costs up to the place where the goods "
            "enter the customs territory of the Union"
        ),
        legal_basis="Regulation (EU) 952/2013 (Union Customs Code) art. 70, art. 71(1)(e)",
        provenance=to_verify(
            "Regulation (EU) 952/2013 art. 70, 71(1)(e)",
            "docs/product/research/global/europe.md §1 row 4c",
            what="From memory in the research (EUR-Lex returned empty pages); read arts. 70-71.",
        ),
    ),
)

_ARRIVAL = DeadlineEvent.ARRIVAL
ADVANCE_FILINGS: Final = (
    AdvanceFiling(
        code="ENS",
        name="Entry summary declaration (ICS2)",
        direction=TradeDirection.IMPORT,
        filed_by=(FilingParty.CARRIER, FilingParty.HOUSE_FILER),
        system="ICS2",
        deadlines=(
            FilingDeadline(
                mode=TransportMode.SEA,
                variant="container",
                condition="Containerised cargo, other than short sea",
                event=DeadlineEvent.LOADING,
                hours_before=24,
                rule="24 hours before loading at the port of departure",
            ),
            FilingDeadline(
                mode=TransportMode.SEA,
                variant="bulk",
                condition="Bulk and break-bulk cargo",
                event=_ARRIVAL,
                hours_before=4,
                rule="4 hours before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.SEA,
                variant="short_sea",
                condition="Short-sea shipping",
                event=_ARRIVAL,
                hours_before=2,
                rule="2 hours before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.AIR,
                variant="short_haul",
                condition="Flights of less than 4 hours",
                event=DeadlineEvent.DEPARTURE,
                hours_before=0,
                rule="By the actual time of departure",
            ),
            FilingDeadline(
                mode=TransportMode.AIR,
                variant="long_haul",
                condition="Flights of 4 hours or more",
                event=_ARRIVAL,
                hours_before=4,
                rule="4 hours before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.RAIL,
                event=_ARRIVAL,
                hours_before=2,
                rule="2 hours before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.RAIL,
                variant="short_leg",
                condition="Train journey from the last station to the EU of less than 2 hours",
                event=_ARRIVAL,
                hours_before=1,
                rule="1 hour before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.INLAND_WATERWAY,
                event=_ARRIVAL,
                hours_before=2,
                rule="2 hours before arrival",
            ),
            FilingDeadline(
                mode=TransportMode.ROAD,
                event=_ARRIVAL,
                hours_before=1,
                rule="1 hour before arrival",
            ),
        ),
        notes=(
            "From 1 June 2026 every consignment entering the EU by any means of transport needs "
            "a valid ENS.",
            "Air cargo also needs a pre-loading minimum dataset; combined transport follows the "
            "active means of transport's limit.",
        ),
        provenance=verified(
            "https://www.zoll.de/EN/Businesses/Movement-of-goods/Import/Duties-and-taxes/Entry-summary-declaration/Deadlines-for-lodging-the-entry-summary-declaration/deadlines-for-lodging-the-entry-summary-declaration_node.html",
            "https://taxation-customs.ec.europa.eu/customs-4/customs-security/ics2_en",
        ),
    ),
)

CALENDAR: Final = (
    PackCalendar(
        weekend=(Weekday.SAT, Weekday.SUN),
        holiday_source=HolidaySource.PYTHON_HOLIDAYS,
        holiday_country=None,  # each member state's own; set by `for_member_state`
        provenance=to_verify(
            "https://pypi.org/project/holidays/",
            "docs/product/research/global/cross-cutting.md §G",
            what=(
                "The Saturday-Sunday weekend is assumed (the research lists only countries whose "
                "weekend differs); confirm per member state."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("eu-1",),
    rules=(
        ResidencyRule(
            code="GDPR_TRANSFERS",
            summary=(
                "Personal data may leave the EEA only to a country with an adequacy decision, or "
                "under standard contractual clauses or binding corporate rules. Adequate include "
                "the UK (renewed 19 Dec 2025), Switzerland, Japan, Korea, Canada (commercial "
                "organisations), Brazil (26 Jan 2026) and US companies certified under the Data "
                "Privacy Framework; India is not."
            ),
            legal_basis="Regulation (EU) 2016/679 (GDPR)",
            provenance=verified(
                "https://commission.europa.eu/law/law-topic/data-protection/international-dimension-data-protection/adequacy-decisions_en"
            ),
        ),
        ResidencyRule(
            code="BOOKS_LOCATION",
            member_state="DE",
            summary=(
                "Books and records are kept in Germany. Electronic books may be kept in another "
                "EU member state without approval; keeping them in a third country needs the tax "
                "office's approval, which can be revoked."
            ),
            legal_basis="Abgabenordnung §146(2), (2a), (2b)",
            records_in_country=True,
            authorisation=(
                "Apply to the tax office under AO §146(2b), naming the location and the provider "
                "and ensuring full data access."
            ),
            provenance=verified("https://www.gesetze-im-internet.de/ao_1977/__146.html"),
        ),
    ),
)


# ---------------------------------------------------------------------------------------------
# --- #197 EU import: import VAT per member state, the EUR 3 low-value duty, CBAM declarant
#
# Import VAT is charged by the member state of importation at the rate for a domestic supply of
# like goods (Directive 2006/112/EC art. 94(2)) on the customs value plus duties, taxes and charges
# due by reason of importation and incidental expenses up to the first place of destination
# (arts. 85-86). Each member state gets its own customs value row (`member_state`), so
# `get_pack("FR")` shows France's rate and not Germany's (ADR 0330, "Import"). The union-wide CIF
# row above is unchanged and stays first in the EU pack; a member state's pack lists its own rows
# first (`for_member_state`), so `customs_value_on` returns them. Read on 2026-12-04; every datum
# is to verify.

READ_ON_IMPORT: Final = "read 2026-12-04"
VAT_RATES_EU: Final = (
    "https://europa.eu/youreurope/business/taxation/vat/vat-rules-rates/index_en.htm "
    f"(Your Europe, VAT rates applied in EU member countries, last checked 13/07/2026; "
    f"{READ_ON_IMPORT})"
)
VAT_DIRECTIVE_OJ: Final = (
    "https://publications.europa.eu/resource/cellar/ded2ee9c-f30e-4ed1-ab74-b2b7d7a7a6b6.0005.03/"
    f"DOC_1 (Directive 2006/112/EC, OJ L 347, 11.12.2006, arts. 85, 86, 94(2); {READ_ON_IMPORT})"
)
LOW_VALUE_REGULATION: Final = (
    "https://publications.europa.eu/resource/cellar/2ae65d0b-0c6b-11f1-8870-01aa75ed71a1.0006.03/"
    f"DOC_1 (Council Regulation (EU) 2026/382, OJ L 2026/382, 18.2.2026, art. 2; {READ_ON_IMPORT})"
)
LOW_VALUE_GUIDANCE: Final = (
    "https://taxation-customs.ec.europa.eu/news/guidance-and-legal-text-temporary-flat-fee-low-"
    f"value-imports-which-will-apply-until-1-july-2028-2026-06-08_en ({READ_ON_IMPORT})"
)
LOW_VALUE_ITEMS: Final = (
    "https://trade.ec.europa.eu/access-to-markets/en/news/eu-applies-eu3-customs-duty-item-low-"
    f"value-e-commerce-consignments ({READ_ON_IMPORT})"
)
RATES_CHECKED: Final = (
    "https://www.europarl.europa.eu/RegData/etudes/BRIE/2026/782613/EPRS_BRI(2026)782613_EN.pdf "
    "(European Parliament, EPRS briefing 'Highs and lows: VAT rate-setting in the European "
    "Union', January 2026, Table 3: standard rates on 1 July 2025 from the Taxes in Europe "
    f"database; {READ_ON_IMPORT})"
)
UCC_OJ: Final = (
    "https://publications.europa.eu/resource/cellar/80502785-3178-11e3-8d1c-01aa75ed71a1.0006.03/"
    "DOC_1 (Regulation (EU) No 952/2013, Union Customs Code, OJ L 269, 10.10.2013, art. 56(1)-(2): "
    f"import duty based on the Common Customs Tariff; arts. 70, 71(1)(e); {READ_ON_IMPORT})"
)
CCT_OJ: Final = (
    "https://publications.europa.eu/resource/cellar/c5a368fa-fd18-4efb-ae18-e4ac4e83055c.0008.05/"
    "DOC_1 (Council Regulation (EEC) No 2658/87, tariff and statistical nomenclature and Common "
    "Customs Tariff, OJ L 256, 7.9.1987, art. 1 (Combined Nomenclature), art. 2(b) (TARIC: the "
    f"rates of customs duty); {READ_ON_IMPORT})"
)

# The standard rate of each member state, and the date it took effect where a national source
# states it. Where none does, the row starts on 1 July 2025, the earliest date the rate has been
# checked: the Taxes in Europe database as at 1 July 2025 (EPRS briefing, Table 3) and Your Europe
# (last checked 13 July 2026) give the same rate. Earlier rates are not loaded, so an import
# before that date gets no member-state row; several states changed their rate within the
# retention window. Reduced rates apply to some goods (art. 94(2)): the levy's rate is the
# standard one, and a line with a reduced rate enters its own.
_RATES_CHECKED_FROM: Final = date(2025, 7, 1)
_NATIONAL: Final[dict[str, str]] = {
    "DE": "https://www.gesetze-im-internet.de/ustg_1980/__12.html (UStG §12(1): 19 Prozent; read 2026-12-10)",
    "EE": (
        "https://www.emta.ee/en/business-client/taxes-and-payment/value-added-tax "
        "(24% from 1 July 2025)"
    ),
    "ES": (
        "https://sede.agenciatributaria.gob.es/Sede/iva/calculo-iva-repercutido-clientes/"
        "tipos-impositivos-iva.html (tipo general 21%; read 2026-12-10)"
    ),
    "FI": (
        "https://vero.fi/en/businesses-and-corporations/taxes-and-charges/vat/rates-of-vat/ "
        "(25.5% from 1 September 2024)"
    ),
    "FR": (
        "https://bofip.impots.gouv.fr/bofip/1376-PGP.html/identifiant=BOI-TVA-LIQ-20-20140919 "
        "(CGI art. 278, taux normal 20%; read 2026-12-10)"
    ),
    "IT": (
        "https://www.agenziaentrate.gov.it/portale/web/english/nse/business/vat-in-italy "
        "(standard rate 22%; read 2026-12-10)"
    ),
    "NL": (
        "https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/zakelijk/"
        "btw/tarieven_en_vrijstellingen/ (algemeen tarief 21%; read 2026-12-10)"
    ),
    "PL": (
        "https://podatki.gov.pl/en/value-added-tax/general-vat-rules-and-rates (standard rate 23%)"
    ),
    "RO": (
        "https://static.anaf.ro/static/10/Ploiesti/modificari_tva.pdf (Law 141/2025: 21% from "
        "1 August 2025)"
    ),
    "SK": (
        "https://podpora.financnasprava.sk/525847-V%C5%A1eobecn%C3%A9-inform%C3%A1cie "
        "(základná sadzba 23%; from 1 January 2025 per the Commission's access2markets news)"
    ),
}
_STANDARD_RATES: Final[dict[str, tuple[str, date | None]]] = {
    "AT": ("20", None),
    "BE": ("21", None),
    "BG": ("20", None),
    "CY": ("19", None),
    "CZ": ("21", None),
    "DE": ("19", None),
    "DK": ("25", None),
    "EE": ("24", date(2025, 7, 1)),
    "ES": ("21", None),
    "FI": ("25.5", date(2024, 9, 1)),
    "FR": ("20", None),
    "GR": ("24", None),
    "HR": ("25", None),
    "HU": ("27", None),
    "IE": ("23", None),
    "IT": ("22", None),
    "LT": ("21", None),
    "LU": ("17", None),
    "LV": ("21", None),
    "MT": ("18", None),
    "NL": ("21", None),
    "PL": ("23", None),
    "PT": ("23", None),
    "RO": ("21", date(2025, 8, 1)),
    "SE": ("25", None),
    "SI": ("22", None),
    "SK": ("23", date(2025, 1, 1)),
}
_IMPORT_VAT_CHECK = (
    "Tax adviser ({state}): the standard VAT rate {rate}% applies to imports of goods taxed at "
    "the standard rate, on the customs value plus customs duty and other import charges and "
    "incidental expenses to the first place of destination (arts. 85-86); {start}."
)
_DUTY_CHECK = (
    "Customs broker (EU): customs duty is the TARIC rate of the goods (Common Customs Tariff) on "
    "the customs value, and is part of the import VAT base."
)


def _import_vat(state: str, rate: str, start: date | None) -> ImportLevy:
    national = (_NATIONAL[state],) if state in _NATIONAL else ()
    checked = (RATES_CHECKED,) if start is None else ()
    since = (
        f"in force from {start.isoformat()}"
        if start is not None
        else (
            f"loaded from {_RATES_CHECKED_FROM.isoformat()}, the earliest date checked; the date "
            "it took effect and any earlier rate are not loaded"
        )
    )
    return ImportLevy(
        code="IMPORT_VAT",
        name="Import VAT",
        member_state=state,
        base=(CUSTOMS_VALUE, "CUSTOMS_DUTY"),
        rate=Decimal(rate),
        recoverable=True,
        effective_from=start or _RATES_CHECKED_FROM,
        provenance=to_verify(
            VAT_RATES_EU,
            *national,
            *checked,
            VAT_DIRECTIVE_OJ,
            what=_IMPORT_VAT_CHECK.format(state=state, rate=rate, start=since),
        ),
    )


IMPORT_VAT_LEVIES: Final = tuple(
    _import_vat(state, rate, start) for state, (rate, start) in _STANDARD_RATES.items()
)


def _customs_duty(levy: ImportLevy) -> ImportLevy:
    return ImportLevy(
        code="CUSTOMS_DUTY",
        name="Customs duty",
        base=(CUSTOMS_VALUE,),
        recoverable=False,
        effective_from=levy.effective_from,
        provenance=to_verify(UCC_OJ, CCT_OJ, VAT_DIRECTIVE_OJ, what=_DUTY_CHECK),
    )


# One row per member state: CIF value, customs duty at the tariff's rate, then import VAT.
IMPORT_CUSTOMS_VALUE_RULES: Final = tuple(
    CustomsValueRule(
        member_state=levy.member_state,
        effective_from=levy.effective_from,
        basis=ValueBasis.CIF,
        description=(
            "Transaction value plus transport and insurance costs up to the place where the goods "
            "enter the customs territory of the Union; import VAT adds the duty and the "
            "incidental expenses to the first place of destination"
        ),
        legal_basis=(
            "Regulation (EU) 952/2013 arts. 70, 71(1)(e); Directive 2006/112/EC arts. 85, 86, 94(2)"
        ),
        levies=(_customs_duty(levy), levy),
        notes=(
            "Goods with a reduced VAT rate: enter the line's own rate.",
            "Postponed accounting of import VAT in the VAT return (art. 211) is a member-state "
            "option; the declaration records whether it was used.",
        ),
        provenance=to_verify(
            UCC_OJ,
            VAT_DIRECTIVE_OJ,
            VAT_RATES_EU,
            what=(
                f"Customs broker ({levy.member_state}): the customs value basis (CIF) and the "
                "import levies in order: customs duty, then import VAT on value plus duty."
            ),
        ),
    )
    for levy in IMPORT_VAT_LEVIES
)

# The EUR 3 duty per item on low-value consignments (Council Regulation (EU) 2026/382 art. 2):
# from 1 July 2026 until 1 July 2028, instead of the deleted EUR 150 duty relief, for consignments
# of intrinsic value up to EUR 150 whose import is VAT-exempt under IOSS (art. 143(1)(ca)) or that
# are postal consignments. The Commission's guidance applies it to distance sales whatever the VAT
# scheme; an item is goods sharing tariff classification, description and origin, one declaration
# line each (5 T-shirts: EUR 3; a T-shirt and a watch: EUR 6). A specific amount per item isn't a
# percentage, so it is published as parameters, not as an `ImportLevy`.
# TODO(verify): the EUR 3 low-value duty's scope, item count and end date.
_LOW_VALUE_FROM: Final = date(2026, 7, 1)
_LOW_VALUE_TO: Final = date(2028, 7, 1)
_LOW_VALUE_SCOPE: Final = (
    "distance-sale consignments of intrinsic value up to EUR 150 (Council Regulation (EU) "
    "2026/382 art. 2: imports VAT-exempt under IOSS, or postal consignments); per item, i.e. per "
    "tariff classification (one declaration line)"
)
_LOW_VALUE_CHECK: Final = (
    "Customs broker (EU): the EUR 3 duty applies per item (goods sharing tariff classification, "
    "description and origin; one H1 line) to consignments up to EUR 150 from 1 July 2026; whether "
    "it covers every distance sale (Commission guidance) or only IOSS and postal consignments "
    "(art. 2), whether 1 July 2028 is its last day, and any extension under art. 3(2)."
)
LOW_VALUE_DUTY: Final = (
    PackParameter(
        key="low_value_duty_per_item",
        label="Flat customs duty per item on low-value consignments",
        value="3",
        unit="EUR per item (tariff classification)",
        sources=(LOW_VALUE_REGULATION, LOW_VALUE_GUIDANCE, LOW_VALUE_ITEMS),
        effective_from=_LOW_VALUE_FROM,
        effective_to=_LOW_VALUE_TO,
        applies_to=_LOW_VALUE_SCOPE,
        verify=_LOW_VALUE_CHECK,
    ),
    PackParameter(
        key="low_value_duty_max_consignment",
        label="Highest consignment value the flat low-value duty applies to",
        value="150",
        unit="EUR intrinsic value per consignment",
        sources=(LOW_VALUE_REGULATION, LOW_VALUE_GUIDANCE),
        effective_from=_LOW_VALUE_FROM,
        effective_to=_LOW_VALUE_TO,
        applies_to=_LOW_VALUE_SCOPE,
        verify=_LOW_VALUE_CHECK,
    ),
)

# The authorised CBAM declarant (Regulation (EU) 2023/956 as amended by Regulation (EU)
# 2025/2083): from 1 January 2026 an importer of CBAM goods (iron and steel, aluminium,
# fertilisers, cement, hydrogen, electricity) applies for the status before importing; an
# importer whose CBAM goods stay at or below 50 tonnes net mass a calendar year (Annex VII, all CN
# codes together; not hydrogen or electricity) is exempt. Applications made by 31 March 2026 let
# the importer keep importing until the decision (art. 17(7a)). The account number has no public
# shape, so it is free text. IOSS is not a registration here: it is for sellers of low-value
# consignments to consumers, not for B2B importers. A `RegistrationType` carries no provenance, so
# the sources are here and in the register (EU-CBAM-DECLARANT), read 2026-12-04:
# - Regulation (EU) 2023/956, OJ L 130, 16.5.2023, art. 4 (only an authorised CBAM declarant
#   imports CBAM goods), art. 5(1) (apply before importing), art. 17 (authorisation):
#   https://publications.europa.eu/resource/cellar/e5587bf5-f383-11ed-a05c-01aa75ed71a1.0006.03/DOC_1
# - Regulation (EU) 2025/2083, OJ L 2025/2083, 17.10.2025, art. 2a and Annex VII (50 tonne de
#   minimis threshold), art. 17(7a):
#   https://publications.europa.eu/resource/cellar/9e9e9b38-aaf1-11f0-89c6-01aa75ed71a1.0006.03/DOC_1
# TODO(verify): CBAM authorised declarant status and the 50 tonne threshold.
CBAM_DECLARANT: Final = RegistrationType(
    "CBAM_DECLARANT",
    "Authorised CBAM declarant",
    hint=(
        "CBAM account number as granted by the competent authority; needed to import CBAM goods "
        "above 50 tonnes net mass a calendar year"
    ),
)
# --- end #197
