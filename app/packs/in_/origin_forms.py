"""India: the certificates of origin an Indian exporter may apply for, by destination (ADR 0359,
ADR 0713).

`india_origin_forms(destination_iso2)` lists, in this order (the preference shown to the person
when several apply; the drawer preselects the first preferential one):

1. `IN-NONPREF`, the non-preferential certificate, for every destination;
2. the bilateral agreements: India-UAE CEPA, India-Australia ECTA, India-UK CETA, India-EFTA TEPA,
   India-Japan CEPA, India-Korea CEPA (a destination has at most one);
3. the regional agreements: ASEAN-India (Form AI), then SAFTA;
4. APTA (so Korea gets India-Korea CEPA before APTA, Bangladesh and Sri Lanka SAFTA before APTA);
5. GSP Form A, last: a unilateral scheme of the importing country, used where no agreement fits.

A form is listed for a destination only while the agreement (or the donor's acceptance of Form
A) is in force on today's date in India (Asia/Kolkata): each destination carries its own
entry-into-force date and, where the source gives one, its end.

Every datum below was read on an official source (URL and read date in the form's `sources`) and
is `verified=False` until a customs broker checks it (TICKET_STANDARD §10, register entries
`IN-COO-*`). Not loaded (see ADR 0713): the self-declared certificates and origin declarations
(statements on origin, #685), India's other agreements (not in this ticket's scope), and GSP
donors whose acceptance of Form A from India couldn't be read officially.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Final
from zoneinfo import ZoneInfo

from app.core import clock
from app.packs.origin import FormBox, OriginFormSpec, OriginKind

_READ: Final = "read 2026-12-10"
# The agreements' start and end dates are Indian dates: "today" is the date in India.
INDIA_TIME: Final = ZoneInfo("Asia/Kolkata")


def _src(url: str, where: str) -> str:
    return f"{url} ({_READ}; {where})"


# ------------------------------------------------------------------------------------ sources
APPENDIX_2B: Final = _src(
    "https://content.dgft.gov.in/Website/dgftprod/f025f410-65c3-41b8-85c9-78f5059a53f8/"
    "Appendix%202B%20(Certificate%20of%20Origin%20%5BPreferential%5D)%20as%20on%2006.02.2023%20(1).pdf",
    "DGFT Appendix 2B, agencies authorised to issue preferential certificates of origin",
)
APPENDIX_2E_PN17: Final = _src(
    "https://egazette.gov.in/WriteReadData/2026/273229.pdf",
    "DGFT Public Notice 17/2026-27 of 4.6.2026: Appendix 2E lists the agencies authorised to "
    "issue Certificate of Origin (Non-Preferential)",
)
APPENDIX_2E: Final = _src(
    "https://content.dgft.gov.in/Website/dgftprod/5a98229c-abf8-4b73-873c-25613a9cd705/"
    "APPENDIX%202E-%20%28COO-%20NP%29%20-%20as%20on%2006.01.2023%20%281%29.pdf",
    "DGFT Appendix 2E (CoO non-preferential) as on 06.01.2023",
)
UAE_RULES: Final = _src(
    "https://taxinformation.cbic.gov.in/api/cbic-notification-msts/download/1009298/ENG",
    "CBIC Notification 39/2022-Customs (N.T.) of 30.04.2022, rule 1(2) in force 1 May 2022, "
    "Annexure-C issuing authorities, Annexure-E certificate and overleaf notes",
)
UAE_AGREEMENT: Final = _src(
    "https://www.moet.gov.ae/documents/20121/1347101/Final+Agreement_UAE+India+CEPA.pdf",
    "UAE Ministry of Economy, CEPA text, Annex 3E certificate of origin",
)
UAE_PIB: Final = _src(
    "https://pib.gov.in/PressReleasePage.aspx?PRID=1821785",
    "PIB 1 May 2022: the CEPA 'officially entered into force today'",
)
AU_RULES: Final = _src(
    "https://taxinformation.cbic.gov.in/api/cbic-notification-msts/download/1009582/ENG",
    "CBIC Notification 112/2022-Customs (N.T.), rule 1(2) in force 29 December 2022, rule 16(3)(d) "
    "and Annexure-A certificate (minimum information) with overleaf notes",
)
AU_ABF: Final = _src(
    "https://www.abf.gov.au/free-trade-agreements/files/ECTA-rules-of-origin.pdf",
    "Australian Border Force ECTA rules of origin guide as at 17 March 2023, §8.5 box guidance",
)
AU_PIB: Final = _src(
    "https://pib.gov.in/PressReleasePage.aspx?PRID=1887259",
    "PIB 29 Dec 2022: ECTA comes into effect from today",
)
AU_AGENCIES: Final = _src(
    "https://content.dgft.gov.in/Website/dgftprod/a655ac1c-12e9-4271-bf49-1034c1ea4d83/"
    "PN%2044%20dt%2022-12-22%20Eng.pdf",
    "DGFT Public Notice 44/2015-20 of 22.12.2022, Appendix 2B entry for India-Australia ECTA",
)
UK_ANNEX_3C: Final = _src(
    "https://assets.publishing.service.gov.uk/media/687e5e758adf4250705c96dc/"
    "uk_india_ceta_annex3C_certificate_of_origin_template.pdf",
    "UK-India CETA Annex 3C, Certificate of Origin Template and notes",
)
UK_CHAPTER_3: Final = _src(
    "https://assets.publishing.service.gov.uk/media/687e58acae8555bab409a070/"
    "uk_india_ceta_chapter_3_rules_of_origin.pdf",
    "UK-India CETA chapter 3, art. 3.1 issuing authority, art. 3.15 proof of origin",
)
UK_PIB: Final = _src(
    "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2285085",
    "PIB 15 July 2026: the CETA 'formally entered into force today'",
)
EFTA_APPENDIX: Final = _src(
    "https://www.efta.int/sites/default/files/documents/legal-texts/free-trade-relations/india/"
    "2.A.3%20to%20RoO%20Annex%20-%20%20Origin%20Certification.pdf",
    "EFTA-India TEPA Appendix 2.A.3, overleaf notes and Attachment 1 (issued by authorised "
    "agencies)",
)
EFTA_ANNEX: Final = _src(
    "https://www.efta.int/sites/default/files/documents/legal-texts/free-trade-relations/india/"
    "2.A%20-%20Rules%20of%20Origin.pdf",
    "EFTA-India TEPA Annex 2.A, art. 13(1) proofs of origin, art. 4 and 6",
)
EFTA_EIF: Final = _src(
    "https://www.efta.int/free-trade/free-trade-agreements/india",
    "EFTA: India TEPA date of entry into force 01.10.2025 (Iceland, Liechtenstein, Norway, "
    "Switzerland)",
)
EFTA_PIB: Final = _src(
    "https://pib.gov.in/PressReleasePage.aspx?PRID=2173138",
    "PIB 30 Sep 2025: TEPA comes into effect on 01 October 2025",
)
AIFTA_FORM: Final = _src(
    "https://image.mfa.go.th/mfa/0/6p4M7ae5k9/ASEAN-India.pdf",
    "Thai MFA copy of the ASEAN-India Trade in Goods Agreement, Annex 2 Appendix D (OCP) and its "
    "attachment Form AI with overleaf notes",
)
AIFTA_TEXT: Final = _src(
    "https://www.asean.org/wp-content/uploads/images/archive/22677.pdf",
    "ASEAN Secretariat: ASEAN-India Trade in Goods Agreement, art. 23 entry into force",
)
AIFTA_EIF: Final = _src(
    "https://rtais.wto.org/UI/PublicShowRTAIDCard.aspx?rtaid=438",
    "WTO RTA database, ASEAN-India: entry into force per member",
)
SAFTA_OCP: Final = _src(
    "https://bangladeshtradeportal.gov.bd/kcfinder/upload/files/"
    "SAFTA-B%20of%20Rules%20of%20Origin.pdf",
    "Bangladesh Trade Portal: SAFTA Annex-B operational certification procedures (3 September "
    "2005), Appendix-I certificate and notes",
)
SAFTA_PARTIES: Final = _src(
    "https://rtais.wto.org/UI/PublicShowRTAIDCard.aspx?rtaid=966",
    "WTO RTA database, SAFTA accession of Afghanistan: signatories and entry into force "
    "07-Aug-2011",
)
SAFTA_PK: Final = _src(
    "https://pib.gov.in/PressReleasePage.aspx?PRID=2126458",
    "PIB 3 May 2025: DGFT Notification 06/2025-26 prohibits imports from Pakistan",
)
APTA_ROO: Final = _src(
    "https://www.unescap.org/sites/default/files/3-2-Revised-RoO-for-the-Second-Amendment-to-the-APTA.pdf",
    "APTA revised rules of origin (Second Amendment), rule 7 and the sample certificate with notes",
)
APTA_PARTIES: Final = _src(
    "https://www.unescap.org/apta/participating-states",
    "ESCAP: APTA participating states",
)
APTA_MN: Final = _src(
    "https://www.unescap.org/speeches/mongolia-apta-accession",
    "ESCAP: Mongolia deposits its instrument of accession, 29 September 2020",
)
APTA_EIF: Final = _src(
    "https://rtais.wto.org/UI/PublicShowRTAIDCard.aspx?rtaid=140",
    "WTO RTA database, APTA: date of entry into force (goods) 17-Jun-1976; original "
    "signatories Bangladesh, India, Korea, Lao PDR, Sri Lanka",
)
APTA_CN: Final = _src(
    "https://rtais.wto.org/UI/PublicShowRTAIDCard.aspx?rtaid=46",
    "WTO RTA database, APTA - Accession of China: date of entry into force 01-Jan-2002",
)
SAFTA_EIF: Final = _src(
    "https://www.wipo.int/wipolex/en/treaties/details/224",
    "WIPO Lex: Agreement on SAFTA, entry into force 1 January 2006",
)
APTA_PIB: Final = _src(
    "https://pib.gov.in/PressReleasePage.aspx?PRID=1537323",
    "PIB: APTA fourth round concessions implemented from 1 July 2018",
)
JP_FORM: Final = _src(
    "https://www.customs.go.jp/roo/english/text/india4.pdf",
    "Japan Customs: India-Japan CEPA implementing procedures, Appendix 1 (certificate) and "
    "Appendix 2 (preference criteria)",
)
JP_EIF: Final = _src(
    "https://www.indembassy-tokyo.gov.in/eoityo_pages/NjA,",
    "Embassy of India, Tokyo: CEPA 'came into effect from 1 August 2011'",
)
KR_FORM: Final = _src(
    "https://fta.motir.go.kr/webmodule/_PSD_FTA/in/1/eng/CEPA_CHAP4_ANNEXB_eng.pdf",
    "Korea MOTIR FTA portal: Korea-India CEPA Annex 4-B certificate and instructions",
)
KR_AUTHORITY: Final = _src(
    "https://fta.motir.go.kr/webmodule/_PSD_FTA/in/1/eng/CEPA_CHAP4_ANNEXA_eng.pdf",
    "Korea-India CEPA Annex 4-A: for India, Export Inspection Council of India or any other "
    "agency authorised by the Government of India",
)
KR_EIF: Final = _src(
    "https://fta.motir.go.kr/ftamain/kfta/lov5/in/1",
    "Korea MOTIR FTA portal: Korea-India CEPA in force 1 January 2010",
)
GSP_FORM: Final = _src(
    "https://assets.publishing.service.gov.uk/government/uploads/system/uploads/attachment_data/"
    "file/940371/Certificate_of_origin_-_FORM_A.pdf",
    "Form A specimen and Notes (2013), box 8 entries",
)
GSP_JP: Final = _src(
    "https://www.customs.go.jp/english/c-answer_e/imtsukan/1504_e.htm",
    "Japan Customs FAQ 1504 (as of 1 April 2026): India is a GSP beneficiary",
)
GSP_JP_FORM: Final = _src(
    "https://www.customs.go.jp/english/c-answer_e/imtsukan/1502_e.htm",
    "Japan Customs FAQ 1502: GSP needs the Combined Declaration and Certificate of Origin Form A",
)
GSP_JP_AUTHORITIES: Final = _src(
    "https://www.customs.go.jp/roo/english/procedure/gsp_authorities.pdf",
    "Japan Customs list of GSP issuing authorities (30 May 2023), India",
)
GSP_GB: Final = _src(
    "https://www.gov.uk/government/publications/country-graduation-from-the-developing-countries-"
    "trading-scheme-india/country-graduation-from-the-developing-countries-trading-scheme-india",
    "gov.uk 4 Sep 2026: India leaves the DCTS on 15 July 2028; until then 'a DCTS origin "
    "declaration or Form A'",
)
GSP_GB_STAMP: Final = _src(
    "https://www.gov.uk/guidance/how-to-claim-preferences-under-the-developing-countries-trading-"
    "scheme-dcts",
    "gov.uk DCTS guidance: the UK does not require Form A to be stamped",
)

# ------------------------------------------------------------------------- shared wording
_CERTIFIED: Final = (
    "It is hereby certified, on the basis of control carried out, that the declaration by the "
    "exporter is correct."
)
_DECLARE_COUNTRY_OF_ORIGIN: Final = (
    "I, the undersigned, declare that: - the above details and statement are true and accurate; "
    "- the good(s) described above meet the condition(s) required for the issuance of this "
    "certificate; and - the country of origin of the good(s) described above is:______"
)
_ALL_RULES_TO: Final = ("CC", "CTH", "CTSH", "RVC", "CTH_OR_RVC")

# --------------------------------------------------------------------------------- the forms

# TODO(verify): IN-COO-NONPREF the non-preferential certificate's issuing agencies (Appendix 2E).
IN_NONPREF: Final = OriginFormSpec(
    code="IN-NONPREF",
    name="Certificate of origin (non-preferential)",
    kind=OriginKind.NON_PREFERENTIAL,
    agreement_code=None,
    issuing_body_kind="An agency listed in Appendix 2E of the Foreign Trade Policy (chambers of "
    "commerce and export bodies)",
    verified=False,
    sources=(APPENDIX_2E_PN17, APPENDIX_2E),
    verify="The agencies of Appendix 2E (non-preferential) and the platform's form layout: boxes "
    "not loaded, the platform (coo.dgft.gov.in) didn't answer automated reads.",
)

# TODO(verify): IN-COO-IN-AE-CEPA India-UAE CEPA certificate (Annexure-E), criteria and agencies.
IN_AE_CEPA: Final = OriginFormSpec(
    code="IN-AE-CEPA",
    name="Certificate of origin, India-UAE CEPA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="IN-AE-CEPA",
    issuing_body_kind="DGFT, Export Inspection Council or another agency of Annexure-C "
    "(commodity boards, SEZ offices) for its products",
    verified=False,
    boxes=(
        FormBox(no="1", label="Exporter's Name, Address, and Country:", key="exporter"),
        FormBox(no="2", label="Manufacturer's Name, Address, and Country:", key="producer"),
        FormBox(
            no="3", label="Importer's or Consignee's Name, Address, and Country:", key="importer"
        ),
        FormBox(no="4", label="Transport details", key="transport"),
        FormBox(
            no="5",
            label="Item number (as necessary); Marks and numbers; Number and kind of packages; "
            "Description of good(s); HS tariff classification number",
            key="packages_description",
        ),
        FormBox(no="6", label="ORIGIN criterion (see overleaf note)", key="origin_criterion"),
        FormBox(no="7", label="Gross Weight or other Quantity", key="quantity_gross_weight"),
        FormBox(no="8", label="Invoice number(s) and date(s)", key="invoice_number_date"),
        FormBox(no="9", label="Remarks:", key="remarks"),
        FormBox(
            no="10",
            label="Third-Party Invoicing Name, Address, and Country",
            key="third_party_invoicing",
        ),
        FormBox(no="11", label="Declaration by the exporter:", key="exporter_declaration"),
        FormBox(no="12", label="Certification", key="certification"),
    ),
    criteria=("WO", "PSR"),
    criterion_for_rule=(("WO", "WO"), *((r, "PSR") for r in _ALL_RULES_TO)),
    declaration=_DECLARE_COUNTRY_OF_ORIGIN,
    sources=(UAE_RULES, UAE_AGREEMENT, UAE_PIB),
    verify="Annexure-E boxes and overleaf notes ('WO' / 'PSR'; the notes say 'Box 5', the form's "
    "criterion box is 6), Annexure-C agencies; box 5 also carries item no., marks and HS code, "
    "box 6 a 'Cumulation' sub-box.",
)

# TODO(verify): IN-COO-IN-AU-ECTA India-Australia ECTA certificate (Annexure-A) and criteria.
IN_AU_ECTA: Final = OriginFormSpec(
    code="IN-AU-ECTA",
    name="Certificate of origin, India-Australia ECTA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="IN-AU-ECTA",
    issuing_body_kind="DGFT, Export Inspection Council or another agency of Appendix 2B "
    "(commodity boards, SEZ offices) for its products",
    verified=False,
    boxes=(
        FormBox(no="1", label="Exporter's Name, Address, and Country:", key="exporter"),
        FormBox(no="2", label="Producer's Name, Address, and Country:", key="producer"),
        FormBox(
            no="3", label="Importer or Consignee's Name, Address, and Country:", key="importer"
        ),
        FormBox(no="4", label="Transport details:", key="transport"),
        FormBox(
            no="5",
            label="Item number (as necessary); Marks and numbers; Number and kind of packages; "
            "Description of good(s); HS Code (six-digit level)",
            key="packages_description",
        ),
        FormBox(no="6", label="ORIGIN criterion (see overleaf note)", key="origin_criterion"),
        FormBox(no="7", label="Gross Weight or other Quantity", key="quantity_gross_weight"),
        FormBox(no="8", label="Invoice number(s) and date(s)", key="invoice_number_date"),
        FormBox(no="9", label="Remarks: (if applicable)", key="remarks"),
        FormBox(
            no="10",
            label="Non-Party Invoicing Name, Address, and Country (if applicable)",
            key="third_party_invoicing",
        ),
        FormBox(no="11", label="Declaration by the exporter:", key="exporter_declaration"),
        FormBox(no="12", label="Certification", key="certification"),
    ),
    criteria=("WO", "PSR"),
    criterion_for_rule=(("WO", "WO"),),
    declaration=_DECLARE_COUNTRY_OF_ORIGIN,
    sources=(AU_RULES, AU_ABF, AU_PIB, AU_AGENCIES),
    verify="Annexure-A boxes and overleaf note 1. The rule 4 codes 'CTSH + QVC 35 Build-up' and "
    "'CTSH + QVC 45 Build-down' are longer than a 10-character criterion and aren't listed; "
    "only WO maps (other rules are 'PSR' or rule 4 depending on Annexure-B). The DFAT treaty text "
    "(Annex 4A) didn't answer automated reads.",
)

# TODO(verify): IN-COO-IN-GB-CETA India-UK CETA certificate (Annex 3C), criteria and authorities.
IN_GB_CETA: Final = OriginFormSpec(
    code="IN-GB-CETA",
    name="Certificate of origin, India-UK CETA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="IN-GB-CETA",
    issuing_body_kind="An issuing authority designated by India (Department of Commerce or an "
    "agency it notifies)",
    verified=False,
    boxes=(
        FormBox(no="1", label="Signatory: Exporter / Producer"),
        FormBox(no="2", label="Exporter details (if known)", key="exporter"),
        FormBox(no="3", label="Producer details (if different from exporter)", key="producer"),
        FormBox(no="4", label="Importer details (if known)", key="importer"),
        FormBox(no="5", label="Signatory's Reference number: Reference number (IEC)"),
        FormBox(no="6(a)", label="HS Tariff Classification (6-digit level)", key="hs_code"),
        FormBox(no="6(b)", label="Description of the Good(s)", key="packages_description"),
        FormBox(
            no="6(c)", label="Invoice number and date (if applicable)", key="invoice_number_date"
        ),
        FormBox(no="7", label="Origin criterion:", key="origin_criterion"),
        FormBox(no="8", label="Non-Alteration (if known and applicable)"),
        FormBox(no="9", label="Roll Up/Absorption Principle (if applicable)"),
        FormBox(no="10", label="Single or Multiple Shipment"),
        FormBox(
            no="11",
            label="Declaration (signed by the signatory listed above)",
            key="exporter_declaration",
        ),
        FormBox(no="12", label="Certification by Issuing Authorities:", key="certification"),
    ),
    criteria=("WO", "PE", "PSR"),
    criterion_for_rule=(("WO", "WO"), *((r, "PSR") for r in _ALL_RULES_TO)),
    declaration=(
        "The exporter/producer certifies that the good(s) described in this document qualify as "
        "originating and the information contained in this document is true and accurate. The "
        "exporter/producer is responsible for proving such representations, which may include, "
        "where appropriate, written representation(s) from the supplier(s). In accordance with "
        "Article 3.24 (Record Keeping Requirements) and Article 3.25 (Verification of Origin), the "
        "exporter/producer agrees to maintain and present upon request, or make available during "
        "a verification visit, information, which may include documentation, relating to the "
        "origin of the goods and where applicable, materials."
    ),
    sources=(UK_ANNEX_3C, UK_CHAPTER_3, UK_PIB),
    verify="Annex 3C boxes and criteria (PSR rules are named in box 7 from Annex 3A; the CETA "
    "says QVC for value content). Boxes 1, 5, 8, 9 and 10 have no box key yet (signatory, IEC, "
    "non-alteration, roll-up, shipments) and print empty. The DGFT Appendix 2B amendment for the "
    "CETA (PN 10/2026-27) wasn't read on an official copy. The origin declaration (Annex 3B) is "
    "#685's.",
)

# TODO(verify): IN-COO-IN-EFTA-TEPA India-EFTA TEPA certificate (App. 2.A.3) and criteria.
IN_EFTA_TEPA: Final = OriginFormSpec(
    code="IN-EFTA-TEPA",
    name="Certificate of origin, India-EFTA TEPA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="IN-EFTA-TEPA",
    issuing_body_kind="An authorised agency of India (Department of Commerce)",
    verified=False,
    boxes=(
        FormBox(no="1", label="Exporter's Name, Address and Country:", key="exporter"),
        FormBox(no="2", label="Importer's Name, Address and Country (Optional)", key="importer"),
        FormBox(no="3", label="Transport details (Optional)", key="transport"),
        FormBox(
            no="4",
            label="Item number (as necessary); Marks and numbers; Number and kind of packages; "
            "Description of good(s); HS tariff classification number",
            key="packages_description",
        ),
        FormBox(no="5", label="Origin criterion", key="origin_criterion"),
        FormBox(no="6", label="Quantity", key="quantity_gross_weight"),
        FormBox(no="7", label="Invoice number(s) and date(s)- Optional", key="invoice_number_date"),
        FormBox(no="8", label="Remarks:", key="remarks"),
        FormBox(no="9", label="Declaration by the exporter:", key="exporter_declaration"),
        FormBox(no="10", label="Certification", key="certification"),
    ),
    criteria=("WO", "PSR", "cumulation"),
    criterion_for_rule=(("WO", "WO"), *((r, "PSR") for r in _ALL_RULES_TO)),
    declaration=(
        "I, the undersigned, declare that: - the above details and statement are true and "
        "accurate; - the good(s) described above meet the condition(s) required for the issuance "
        "of this certificate; - the country of origin of the good(s) described above is"
    ),
    sources=(EFTA_APPENDIX, EFTA_ANNEX, EFTA_EIF, EFTA_PIB),
    verify="Appendix 2.A.3 Attachment 1: the first four fields print without numbers (overleaf "
    "note 5 calls the exporter field 'box 1'; 1-4 are numbered here by position). The "
    "self-declared certificate (Attachment 2) is #685's.",
)

# TODO(verify): IN-COO-ASEAN-IN-TIG Form AI boxes, criteria, agencies and members' dates.
FORM_AI: Final = OriginFormSpec(
    code="FORM-AI",
    name="Certificate of origin Form AI, ASEAN-India FTA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="ASEAN-IN-TIG",
    issuing_body_kind="Export Inspection Council (all goods), MPEDA (marine products) or the "
    "Textiles Committee (textiles), per Appendix 2B",
    verified=False,
    boxes=(
        FormBox(
            no="1",
            label="Goods consigned from (Exporter's business name, address, country)",
            key="exporter",
        ),
        FormBox(
            no="2",
            label="Goods consigned to (Consignee's name, address, country)",
            key="consignee",
        ),
        FormBox(no="3", label="Means of transport and route (as far as known)", key="transport"),
        FormBox(no="4", label="For Official Use", key="official_use"),
        FormBox(no="5", label="Item number", key="item_no"),
        FormBox(no="6", label="Marks and numbers on Packages", key="marks"),
        FormBox(
            no="7",
            label="Number and type of packages, description of goods (including quantity where "
            "appropriate and HS number of the importing country)",
            key="packages_description",
        ),
        FormBox(no="8", label="Origin criterion (see Notes overleaf)", key="origin_criterion"),
        FormBox(
            no="9",
            label="Gross weight or other quantity and value (FOB)",
            key="quantity_gross_weight",
        ),
        FormBox(no="10", label="Number and date of Invoices", key="invoice_number_date"),
        FormBox(no="11", label="Declaration by the exporter", key="exporter_declaration"),
        FormBox(no="12", label="Certification", key="certification"),
        FormBox(
            no="13",
            label="Where appropriate please tick: Third Country Invoicing / Exhibition / "
            "Back-to-Back CO / Cumulation",
            key="third_party_invoicing",
        ),
    ),
    criteria=("WO",),
    criterion_for_rule=(("WO", "WO"),),
    declaration=(
        "The undersigned hereby declares that the above details and statement are correct; that "
        "all the goods were produced in ... (Country) and that they comply with the origin "
        "requirements specified for these goods in the ASEAN-INDIA Free Trade Area Preferential "
        "Tariff for the goods exported to ... (Importing Country)"
    ),
    sources=(AIFTA_FORM, AIFTA_TEXT, AIFTA_EIF, APPENDIX_2B),
    verify="Form AI and overleaf note 3. Only 'WO' is listed: the general rule's entry "
    "'RVC [ ]% + CTSH' is longer than a 10-character criterion and product-specific rules take "
    "'appropriate qualifying criteria'. Box 9 also carries the FOB value; box 13's Exhibition "
    "tick has no box key.",
)

# TODO(verify): IN-COO-SAFTA SAFTA certificate (OCP Appendix-I), criteria and Pakistan's status.
SAFTA: Final = OriginFormSpec(
    code="SAFTA",
    name="Certificate of origin, South Asian Free Trade Area (SAFTA)",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="SAFTA",
    issuing_body_kind="Export Inspection Council (all goods), MPEDA (marine products) or the "
    "Textiles Committee (textiles), per Appendix 2B",
    verified=False,
    boxes=(
        FormBox(
            no="1",
            label="Goods consigned from (exporter's business name, address, country)",
            key="exporter",
        ),
        FormBox(
            no="2", label="Goods consigned to (Consignee's name, address, country)", key="consignee"
        ),
        FormBox(no="3", label="Means of Transport and route (as far as known)", key="transport"),
        FormBox(no="4", label="For Official use", key="official_use"),
        FormBox(no="5", label="HS Code", key="hs_code"),
        FormBox(no="6", label="Marks and numbers of packages", key="marks"),
        FormBox(
            no="7",
            label="Number and kind of packages: description of goods",
            key="packages_description",
        ),
        FormBox(no="8", label="Origin criterion (see notes overleaf)", key="origin_criterion"),
        FormBox(no="9", label="Gross weight or other quantity", key="quantity_gross_weight"),
        FormBox(no="10", label="Number and date of invoices", key="invoice_number_date"),
        FormBox(no="11", label="f.o.b. value in US $", key="fob_value"),
        FormBox(no="12", label="Declaration by the exporter:", key="exporter_declaration"),
        FormBox(no="13", label="Certificate", key="certification"),
    ),
    criteria=("A", "B", "C", "D"),
    criterion_for_rule=(("WO", "A"),),
    declaration=(
        "The undersigned hereby declares that the above details and statements are correct: that "
        "all the goods were produced in ... (country) and that they comply with the origin "
        "requirements specified for those goods in SAFTA for goods exported to ... (importing "
        "country)"
    ),
    sources=(SAFTA_OCP, SAFTA_PARTIES, SAFTA_EIF, APPENDIX_2B, SAFTA_PK),
    verify="SAFTA OCP Appendix-I and notes (B, C and D are followed by a percentage). Pakistan: "
    "no official suspension of SAFTA found; India prohibits imports from Pakistan (DGFT "
    "Notification 06/2025-26), so whether Pakistan grants SAFTA preference to Indian goods is "
    "unconfirmed. India's rules (CBIC 75/2006-Customs (N.T.)) not read on an official copy.",
)

# TODO(verify): IN-COO-APTA APTA certificate, criteria, agencies (Appendix 2D) and Mongolia.
APTA: Final = OriginFormSpec(
    code="APTA",
    name="Certificate of origin, Asia-Pacific Trade Agreement",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="APTA",
    issuing_body_kind="An agency listed in Appendix 2D of the Handbook of Procedures (per "
    "Appendix 2B)",
    verified=False,
    boxes=(
        FormBox(
            no="1",
            label="Goods consigned from: (Exporter's business name, address, country)",
            key="exporter",
        ),
        FormBox(
            no="2",
            label="Goods consigned to: (Consignee's name, address, country)",
            key="consignee",
        ),
        FormBox(no="3", label="For Official use", key="official_use"),
        FormBox(no="4", label="Means of transport and route:", key="transport"),
        FormBox(no="5", label="Tariff item number:", key="hs_code"),
        FormBox(no="6", label="Marks and number of Packages:", key="marks"),
        FormBox(
            no="7",
            label="Number and kind of packages/description of goods:",
            key="packages_description",
        ),
        FormBox(no="8", label="Origin criterion (see notes overleaf)", key="origin_criterion"),
        FormBox(no="9", label="Gross weight or other quantity:", key="quantity_gross_weight"),
        FormBox(no="10", label="Number and date of invoices:", key="invoice_number_date"),
        FormBox(no="11", label="Declaration by the exporter:", key="exporter_declaration"),
        FormBox(no="12", label="Certificate", key="certification"),
    ),
    criteria=("A", "B", "C", "D", "E"),
    criterion_for_rule=(("WO", "A"),),
    declaration=(
        "The undersigned hereby declares that the above details and statements are correct: that "
        "all the goods were produced in ... (Country) and that they comply with the origin "
        "requirements specified for these goods in the Asia-Pacific Trade Agreement for goods "
        "exported to ... (Importing Country)"
    ),
    sources=(APTA_ROO, APTA_PARTIES, APTA_EIF, APTA_CN, APTA_MN, APTA_PIB, APPENDIX_2B),
    verify="APTA sample certificate and notes (B and C are followed by a percentage, E by the "
    "sectoral rule, e.g. 'E' CTH). The date Mongolia's concessions apply wasn't found; the "
    "Appendix 2D agency list wasn't read.",
)

# TODO(verify): IN-COO-IN-JP-CEPA India-Japan CEPA certificate (Appendix 1) and criteria.
IN_JP_CEPA: Final = OriginFormSpec(
    code="IN-JP-CEPA",
    name="Certificate of origin, India-Japan CEPA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="IN-JP-CEPA",
    issuing_body_kind="Export Inspection Council (all goods), MPEDA (marine products) or the "
    "Textiles Committee (textiles), per Appendix 2B",
    verified=False,
    boxes=(
        FormBox(no="1", label="Exporter's Name, Address and Country:", key="exporter"),
        FormBox(no="2", label="Importer's Name, Address and Country:", key="importer"),
        FormBox(
            no="3",
            label="Transport details (means and route)(as far as known)",
            key="transport",
        ),
        FormBox(
            no="4",
            label="Item number (as necessary); Marks and numbers; Number and kind of packages; "
            "Description of good(s); HS tariff classification number",
            key="packages_description",
        ),
        FormBox(no="5", label="Preference criterion", key="origin_criterion"),
        FormBox(no="6", label="Quantity", key="quantity_gross_weight"),
        FormBox(no="7", label="Invoice number(s) and date(s)", key="invoice_number_date"),
        FormBox(no="8", label="Remarks:", key="remarks"),
        FormBox(no="9", label="Declaration by the exporter:", key="exporter_declaration"),
        FormBox(no="10", label="Certification", key="certification"),
    ),
    criteria=("A", "B"),
    criterion_for_rule=(("WO", "A"), *((r, "B") for r in _ALL_RULES_TO)),
    declaration=(
        "I, the undersigned, declare that: - the above details and statement are true and "
        "accurate. - the good(s) described above meet the condition(s) required for the issuance "
        "of this certificate; - the country of origin of the good(s) described above is"
    ),
    sources=(JP_FORM, JP_EIF, APPENDIX_2B),
    verify="Implementing procedures Appendix 1 and 2 (A: wholly obtained, art. 28; B: art. 29; "
    "notations ACU, DMI, FGM not listed). India's rules notification not read on an official "
    "copy.",
)

# TODO(verify): IN-COO-IN-KR-CEPA India-Korea CEPA certificate (Annex 4-B) and criteria.
IN_KR_CEPA: Final = OriginFormSpec(
    code="IN-KR-CEPA",
    name="Certificate of origin, India-Korea CEPA",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="IN-KR-CEPA",
    issuing_body_kind="Export Inspection Council (all goods), MPEDA (marine products) or the "
    "Textiles Committee (textiles), per Appendix 2B",
    verified=False,
    boxes=(
        FormBox(
            no="1",
            label="Exporter (name, address, country, e-mail address, telephone number, fax number)",
            key="exporter",
        ),
        FormBox(no="2", label="Producer (name, address, country) (optional)", key="producer"),
        FormBox(no="3", label="Importer (name, address, country) (optional)", key="importer"),
        FormBox(no="4", label="Means of transport and route (optional)", key="transport"),
        FormBox(no="5", label="For Official Use", key="official_use"),
        FormBox(no="6", label="Remarks", key="remarks"),
        FormBox(no="7", label="HS Code (6 digit)", key="hs_code"),
        FormBox(
            no="8", label="Description of goods, including quantity", key="packages_description"
        ),
        FormBox(no="9", label="Gross weight and value (FOB)", key="quantity_gross_weight"),
        FormBox(no="10", label="Origin criterion", key="origin_criterion"),
        FormBox(no="11", label="Number and date of Invoices", key="invoice_number_date"),
        FormBox(no="12", label="Declaration by the exporter", key="exporter_declaration"),
        FormBox(no="13", label="Certification", key="certification"),
        FormBox(
            no="14",
            label="Third country invoicing (name, address, country)",
            key="third_party_invoicing",
        ),
    ),
    criteria=("WO", "CC", "CTH", "CTSH", "SP", "Others", "OP"),
    criterion_for_rule=(("WO", "WO"), ("CC", "CC"), ("CTH", "CTH"), ("CTSH", "CTSH")),
    declaration=(
        "The undersigned hereby declares that the above details and statement are correct; that "
        "all goods were produced in ... (Country) and that they comply with the origin "
        "requirements specified for these goods in the KOREA-INDIA Comprehensive Economic "
        "Partnership Agreement for the goods exported to ... (Importing Country)"
    ),
    sources=(KR_FORM, KR_AUTHORITY, KR_EIF, APPENDIX_2B),
    verify="Annex 4-B and instructions note 3. Value-content entries ('CTSH + RVC 35%', "
    "'RVC X %', 'CTH + RVC X %') aren't listed: the general rule's entry is longer than a "
    "10-character criterion and the others carry the rule's own percentage. India's rules "
    "(CBIC 187/2009-Customs (N.T.)) not read on an official copy.",
)

# TODO(verify): IN-COO-GSP GSP Form A for India's exporters: donors that accept it, criteria.
FORM_A: Final = OriginFormSpec(
    code="FORM-A",
    name="GSP certificate of origin Form A",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="GSP",
    issuing_body_kind="Export Inspection Council or another GSP issuing authority of India "
    "(Appendix 2C); the UK doesn't require a stamp",
    verified=False,
    boxes=(
        FormBox(
            no="1",
            label="Goods consigned from (Exporter's business name, address, country)",
            key="exporter",
        ),
        FormBox(
            no="2", label="Goods consigned to (Consignee's name, address, country)", key="consignee"
        ),
        FormBox(no="3", label="Means of transport and route (as far as known)", key="transport"),
        FormBox(no="4", label="For official use", key="official_use"),
        FormBox(no="5", label="Item number", key="item_no"),
        FormBox(no="6", label="Marks and numbers of packages", key="marks"),
        FormBox(
            no="7",
            label="Number and kind of packages, description of goods",
            key="packages_description",
        ),
        FormBox(no="8", label="Origin criterion (see Notes overleaf)", key="origin_criterion"),
        FormBox(no="9", label="Gross weight or other quantity", key="quantity_gross_weight"),
        FormBox(no="10", label="Number and date of invoices", key="invoice_number_date"),
        FormBox(no="11", label="Certification", key="certification"),
        FormBox(no="12", label="Declaration by the exporter", key="exporter_declaration"),
    ),
    criteria=("P", "W"),
    criterion_for_rule=(("WO", "P"),),
    declaration=(
        "The undersigned hereby declares that the above details and statements are correct; that "
        "all the goods were produced in ... (country) and that they comply with the origin "
        "requirements specified for those goods in the Generalized System of Preferences for "
        "goods exported to ... (importing country)"
    ),
    sources=(
        GSP_FORM,
        GSP_JP,
        GSP_JP_FORM,
        GSP_JP_AUTHORITIES,
        GSP_GB,
        GSP_GB_STAMP,
        APPENDIX_2B,
    ),
    verify="Form A Notes (2013): 'P' wholly obtained, 'W' followed by the 4-digit HS heading "
    "(Japan, UK). Donors loaded: Japan, and the UK until 14 July 2028. Not loaded: EU, "
    "Switzerland, Norway (REX statements, #685), US (India's GSP ended 5 June 2019), EAEU and "
    "Canada (India not a beneficiary), Australia (Form A optional), Turkey and New Zealand (not "
    "read officially). Offered from the earliest date read (Japan 1 April 2026, UK 17 August "
    "2023), not the schemes' start.",
)


# ----------------------------------------------------------------- destinations and dates


@dataclass(frozen=True, slots=True)
class _Window:
    """When a form is offered for one destination: from entry into force to its end (if any)."""

    effective_from: date
    effective_to: date | None = None

    def covers(self, day: date) -> bool:
        return self.effective_from <= day and (
            self.effective_to is None or day <= self.effective_to
        )


def _same(start: date, *iso2: str) -> dict[str, _Window]:
    return {c: _Window(start) for c in iso2}


_AIFTA_MEMBERS: Final = {
    **_same(date(2010, 1, 1), "MY", "SG", "TH"),
    **_same(date(2010, 6, 1), "BN", "MM", "VN"),
    **_same(date(2010, 10, 1), "ID"),
    **_same(date(2011, 1, 1), "LA"),
    **_same(date(2011, 5, 17), "PH"),
    **_same(date(2011, 7, 15), "KH"),
}

# The pack's order (see the module docstring); each preferential form with its destinations.
_PREFERENTIAL: Final[tuple[tuple[OriginFormSpec, Mapping[str, _Window]], ...]] = (
    (IN_AE_CEPA, _same(date(2022, 5, 1), "AE")),
    (IN_AU_ECTA, _same(date(2022, 12, 29), "AU")),
    (IN_GB_CETA, _same(date(2026, 7, 15), "GB")),
    (IN_EFTA_TEPA, _same(date(2025, 10, 1), "CH", "IS", "LI", "NO")),
    (IN_JP_CEPA, _same(date(2011, 8, 1), "JP")),
    (IN_KR_CEPA, _same(date(2010, 1, 1), "KR")),
    (FORM_AI, _AIFTA_MEMBERS),
    (
        SAFTA,
        {
            **_same(date(2006, 1, 1), "BD", "BT", "MV", "NP", "PK", "LK"),
            "AF": _Window(date(2011, 8, 7)),
        },
    ),
    (
        APTA,
        {
            **_same(date(1976, 6, 17), "BD", "KR", "LA", "LK"),
            "CN": _Window(date(2002, 1, 1)),
            "MN": _Window(date(2020, 9, 29)),
        },
    ),
    (
        FORM_A,
        {
            # The earliest dates the sources read confirm (not the schemes' start dates).
            "JP": _Window(date(2026, 4, 1)),
            "GB": _Window(date(2023, 8, 17), date(2028, 7, 14)),
        },
    ),
)

ORIGIN_FORMS: Final = MappingProxyType(
    {f.code: f for f in (IN_NONPREF, *(spec for spec, _ in _PREFERENTIAL))}
)


def india_origin_forms(destination_iso2: str) -> tuple[OriginFormSpec, ...]:
    """The forms an Indian exporter may apply for, shipping to `destination_iso2`, in the pack's
    order: the non-preferential certificate, then each preferential form in force today."""
    destination = destination_iso2.strip().upper()
    today = clock.now().astimezone(INDIA_TIME).date()
    offered = [
        spec
        for spec, windows in _PREFERENTIAL
        if (window := windows.get(destination)) is not None and window.covers(today)
    ]
    return (IN_NONPREF, *offered, *_rex_statements(destination, today))  # --- #685


# --- #685 REX statements: statements on origin an Indian registered exporter makes on its invoice
# (ADR 0713 "REX statements on origin"). Self-certified: no issuing body signs them. `{REX}` is the
# exporting entity's REX number, `{CRITERION}` the lines' criteria ("P", or "W" + HS heading).
# Wording: each scheme's official text, the country of origin "Indian", the REX number in the
# brackets "(Number of Registered Exporter …)"; the exporter's name and address before them are
# left to the invoice, which prints them (FOCBS circular, Annex note 4: "reference can be made to
# this information in another part of the commercial document"). Loaded only where an official source says the scheme takes REX
# statements from Indian exporters on the read date. Not loaded: Türkiye's GSP (the Ministry of
# Trade's REX page did not answer on the read date) and the UK's DCTS (GOV.UK's origin
# declaration asks for a "customs identification number", not a REX number).
REX_GSP_EU_TEXT: Final = _src(
    "https://www.revenue.ie/en/tax-professionals/tdm/customs/origin/"
    "preferential-origin-appendix-2-20211203124225.pdf",
    "Irish Revenue, Customs Manual on Preferential Origin, Appendix 2 (December 2021), Annex VI: "
    "the statement on origin of Annex 22-07 to Implementing Regulation (EU) 2015/2447 and its "
    "notes 5 (country of origin) and 6 ('P'; 'W' followed by a heading of the Harmonised System)",
)
REX_GSP_EU_PAGE: Final = _src(
    "https://taxation-customs.ec.europa.eu/customs/rules-origin-goods/preferential-rules-origin/"
    "generalised-system-preferences-gsp_en",
    "European Commission, GSP: 'Exporters must be registered in REX and declare the origin of "
    "goods by producing a statement on origin'; India in regional cumulation group III; "
    "Regulation (EU) 2026/1395 applies from 1 January 2027",
)
REX_EIC: Final = _src(
    "https://www.eicindia.gov.in/WebApp1/resources/PDF/EUGSPPresentation.pdf",
    "Export Inspection Council, 'Registered Exporter System': REX in India from 01/01/2017; "
    "from 01/07/2018 only the statement on origin is valid in the EU, Norway and Switzerland; "
    "example 'The exporter INREX0345679308EC001 of the products covered by this document "
    "declares ...'",
)
REX_CH_CIRCULAR: Final = _src(
    "https://www.bazg.admin.ch/dam/en/sd-web/0hIZBanNUMaM/circular-introduction-rex-en.pdf",
    "FOCBS circular D 31 'Introduction of the Registered Exporters (REX) system' (update 1 "
    "February 2019): India may issue statements on origin from 1 January 2017; the Annex's "
    "English wording and notes 3/6 on the criterion; valid in the Swiss customs territory "
    "including Liechtenstein; a REX number above CHF 10 300 of originating products",
)
REX_NO_PROOFS: Final = _src(
    "https://www.toll.no/en/corporate/import/free-trade/gsp---generalized-system-of-preference/"
    "the-different-proofs-of-origin-in-the-gsp-scheme",
    "Norwegian Customs, 'The different proofs of origin in the GSP scheme' (updated 30/09/2026): "
    "except China and Guatemala a REX statement on origin must be used; 'P' / 'W' + HS heading; "
    "the example statement's wording",
)
REX_NO_COUNTRIES: Final = _src(
    "https://www.toll.no/en/corporate/import/free-trade/gsp---generalized-system-of-preference/"
    "countries-that-are-a-part-of-the-norwegian-gsp-system",
    "Norwegian Customs, countries in the Norwegian GSP (updated 29/09/2026): 'India (applicable "
    "for agricultural products only)'",
)
_GSP_CRITERIA: Final = ("P", "W")
_REX_ISSUER: Final = "the exporter (registered in REX)"

# TODO(verify): IN-REX-EU the EU GSP statement on origin from India (wording, destinations), and
# under GSP Regulation (EU) 2026/1395 (applies from 2027-01-01): India's beneficiary status and
# the statement wording.
REX_EU: Final = OriginFormSpec(
    code="REX-EU",
    name="Statement on origin (REX), EU GSP",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="EU-GSP",
    issuing_body_kind=_REX_ISSUER,
    verified=False,
    criteria=_GSP_CRITERIA,
    declaration=(
        "The exporter (Number of Registered Exporter {REX}) of the products covered by this "
        "document declares that, except where otherwise clearly indicated, these products are of "
        "Indian preferential origin according to rules of origin of the Generalised System of "
        "Preferences of the European Union and that the origin criterion met is {CRITERION}."
    ),
    self_certified=True,
    sources=(REX_GSP_EU_TEXT, REX_GSP_EU_PAGE, REX_EIC),
    verify="Annex 22-07 wording as Irish Revenue transcribes it; Implementing Regulation (EU) "
    "2026/1183 modifies Annex 22-07 and EUR-Lex couldn't be read on the read date. Offered for "
    "the 27 member states from 1 January 2017. GSP Regulation (EU) 2026/1395 applies from 1 "
    "January 2027: India's status and the wording under it are not yet verified.",
)
# TODO(verify): IN-REX-CH the Swiss GSP statement on origin from India (wording, destinations).
REX_CH: Final = OriginFormSpec(
    code="REX-CH",
    name="Statement on origin (REX), Swiss GSP",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="CH-GSP",
    issuing_body_kind=_REX_ISSUER,
    verified=False,
    criteria=_GSP_CRITERIA,
    declaration=(
        "The exporter (Number of Registered Exporter {REX}) of the products covered by this "
        "document declares that, except where otherwise clearly indicated, these products are of "
        "Indian preferential origin according to the rules of origin of the Generalised System "
        "of Preferences of Switzerland and that the origin criterion met is {CRITERION}."
    ),
    self_certified=True,
    sources=(REX_CH_CIRCULAR, REX_EIC),
    verify="Offered for Switzerland and Liechtenstein from 1 January 2017; whether India stays a "
    "Swiss GSP beneficiary beside the India-EFTA TEPA wasn't read separately.",
)
# TODO(verify): IN-REX-NO the Norwegian GSP statement on origin from India (wording, scope).
REX_NO: Final = OriginFormSpec(
    code="REX-NO",
    name="Statement on origin (REX), Norwegian GSP",
    kind=OriginKind.PREFERENTIAL,
    agreement_code="NO-GSP",
    issuing_body_kind=_REX_ISSUER,
    verified=False,
    criteria=_GSP_CRITERIA,
    declaration=(
        "The exporter {REX} of the products covered by this document declares that, except "
        "where otherwise clearly indicated, these products are of Indian preferential origin "
        "according to the rules of origin of the Generalized System of Preferences of Norway and "
        "that the origin criterion met is {CRITERION}."
    ),
    self_certified=True,
    sources=(REX_NO_PROOFS, REX_NO_COUNTRIES, REX_EIC),
    verify="Wording from Norwegian Customs' example (no template published on the page). India "
    "is in the Norwegian GSP for agricultural products only. Offered from 1 January 2017.",
)

_EU_MEMBER_STATES: Final = (
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
    "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
)  # fmt: skip
# Each statement with its destinations, after the certificate forms (#645's order).
_REX_STATEMENTS: Final[tuple[tuple[OriginFormSpec, Mapping[str, _Window]], ...]] = (
    (REX_EU, _same(date(2017, 1, 1), *_EU_MEMBER_STATES)),
    (REX_CH, _same(date(2017, 1, 1), "CH", "LI")),
    (REX_NO, _same(date(2017, 1, 1), "NO")),
)
REX_STATEMENT_FORMS: Final = MappingProxyType({f.code: f for f, _ in _REX_STATEMENTS})


def _rex_statements(destination: str, today: date) -> tuple[OriginFormSpec, ...]:
    """The statements on origin offered for `destination` on `today` (India's date)."""
    return tuple(
        spec
        for spec, windows in _REX_STATEMENTS
        if (window := windows.get(destination)) is not None and window.covers(today)
    )


# --- end #685
