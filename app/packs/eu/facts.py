"""European Union: pack framework v2 facts (ADR 0230). Sources: docs/product/research/global/
europe.md §1 and GLOBAL_PLAN §5.3; each fact cites the primary source it was read on, or says what
is still to verify. Facts with a `member_state` apply only there (`CountryPack.narrowed_to`)."""

from __future__ import annotations

from datetime import date
from typing import Final

from app.core.constants import TradeDirection
from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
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
ACCOUNTING_VOUCHERS: Final = ("CI", "FREIGHT_INV", "PAYMENT_ADVICE")
# The research's suggested wording (europe.md §1 row 5a), printed with its en dash.
EXPORT_LEGEND: Final = "VAT exempt – export, Article 146(1)(a) Directive 2006/112/EC"  # noqa: RUF001
INTRA_EU_LEGEND: Final = "VAT exempt – intra-Community supply, Article 138(1) Directive 2006/112/EC"  # noqa: RUF001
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
        evidence=EvidenceRule(
            documents=("CUSTOMS_DEC",),
            provenance=to_verify(
                "https://taxation-customs.ec.europa.eu/online-services/online-services-and-databases-customs/automated-export-system-aes_en",
                what=(
                    "AES sends an exit message to the office of export; using it as VAT export "
                    "evidence is a national rule (e.g. DE Ausgangsvermerk) to confirm per member "
                    "state."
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
        legal_basis="Dutch tax law: business records kept for at least 7 years",
        document_types=tuple(sorted(TRADE_RECORD_TYPES)),
        notes=("Immovable-property records and One Stop Shop (Union scheme) records: 10 years.",),
        provenance=to_verify(
            "https://business.gov.nl/regulation/keeping-business-records/",
            what=(
                "The periods are verified; the page cites no article (AWR art. 52 from memory) "
                "and no start, so the end of the calendar year is assumed."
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
