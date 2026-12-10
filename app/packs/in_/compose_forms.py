"""India: documents only Indian exporters draft (ADR 0710, "Pack documents and the EVD").

The export value declaration (EVD) is the exporter's declaration of the value of export goods
that goes with the shipping bill. Rule 7 of the Customs Valuation (Determination of Value of
Export Goods) Rules, 2007 (Notification 95/2007-Customs (N.T.)) requires it "in the manner
specified"; the format is Annexure-A of the instructions on those rules (CBEC Circular
37/2007-Customs of 09.10.2007), published by the Commissioner of Customs (Export), JNCH, as
Facility Notice 41/2007. Row labels and the declaration below are transcribed from that
Annexure-A; the tick boxes of rows 3-6 are listed in the label, for the person to fill.

TODO(verify): the EVD format (Annexure-A rows and declaration) against CBEC Circular 37/2007-Customs itself, and whether a later circular changed it.
"""

from __future__ import annotations

from typing import Final

from app.packs.compose_forms import FormRow, PackDocument

# Rule 7 as in force (CBIC tax information portal), read 2026-12-10.
RULE_7: Final = (
    "Customs Valuation (Determination of Value of Export Goods) Rules, 2007, rule 7"
    " (https://taxinformation.cbic.gov.in/content/html/tax_repository/customs/rules/"
    "customs_valuation_determination_of_value_of_export_goods_rules_2007/active/"
    "rule7_v1.00.html, read 2026-12-10)"
)
# JNCH Facility Notice 41/2007 of 10.10.2007, Annexure-A "Export Value Declaration", read
# 2026-12-10 (CBEC Circular 37/2007-Customs itself was not reachable on cbic.gov.in).
JNCH_FN_41_2007: Final = (
    "Commissioner of Customs (Export), JNCH, Facility Notice 41/2007 of 10.10.2007, Annexure-A"
    " (https://www.jawaharcustoms.gov.in/pdf/PN-2007/PN-41-07.pdf, read 2026-12-10)"
)

EVD: Final = PackDocument(
    doc_type="EVD",
    title=(
        "EXPORT VALUE DECLARATION (See Rule 7 of Customs Valuation (Determination of Value of"
        " Export Goods) Rules, 2007.)"
    ),
    rows=(
        FormRow(key="shipping_bill.number_and_date", label="Shipping Bill No. & Date"),
        FormRow(key="invoice.number_and_date", label="Invoice No. & Date"),
        FormRow(
            key=None,
            label=(
                "Nature of Transaction: Sale / Sale on consignment Basis / Gift / Sample / Other"
            ),
        ),
        FormRow(
            key=None,
            label=(
                "Method of Valuation (See Export Valuation Rules): Rule 3 / Rule 4 / Rule 5 /"
                " Rule 6"
            ),
        ),
        FormRow(key=None, label="Whether seller and buyer are related: Yes / No"),
        FormRow(key=None, label="If yes, whether relationship has influenced the price: Yes / No"),
        FormRow(key="payment_terms", label="Terms of Payment"),
        FormRow(key="incoterm", label="Terms of Delivery"),
        FormRow(
            key=None,
            label=(
                "Previous exports of identical/ similar goods, if any. Shipping Bill No. and date"
            ),
        ),
        FormRow(
            key=None,
            label="Any other relevant information (Attach separate sheet, if necessary)",
        ),
    ),
    declaration=(
        "1. I/We hereby declare that the information furnished above is true, complete and"
        " correct in every respect.\n"
        "2. I/We also undertake to bring to the notice of proper officer any particulars which"
        " subsequently come to my/our knowledge which will have bearing on a valuation."
    ),
    sources=(RULE_7, JNCH_FN_41_2007),
    verify=(
        "The EVD rows and declaration against CBEC Circular 37/2007-Customs (Annexure-A) and any"
        " later change, with a customs broker"
    ),
    verified=False,
)

PACK_DOCUMENTS: Final = (EVD,)


# --- #680 CB_AUTH and AD_LETTER: the letter of authority to the customs broker and the letters to
# the authorised dealer (AD) bank (ADR 0710, "CB_AUTH and AD_LETTER").
#
# Regulation 10(a) of the Customs Brokers Licensing Regulations, 2018 obliges the customs broker to
# "obtain an authorisation from each of the companies, firms or individuals by whom he is for the
# time being employed as a Customs Broker"; no CBIC form for that authorisation was found, so the
# letter carries the particulars the regulations name (the client's IEC and GSTIN, name and
# address: regulation 10(n); the broker's licence: regulation 7) and the scope as plain words.
# The AD bank letters follow the RBI Master Direction - Export of Goods and Services (updated as on
# July 17, 2026): documents with the shipping bill go to the AD bank within 21 days of export
# (paragraph B.2), inward remittances and realisations are reported in EDPMS (paragraphs C.2,
# C.30) and shipping bills are closed in EDPMS on the exporter's declaration of realisation
# (paragraph C.31). Banks have their own formats: these are clear drafts with those particulars.
# TODO(verify): the CB_AUTH letter (rows, scope wording, validity for one shipment) with a customs broker.
# TODO(verify): the AD bank letters (bill submission, IRM realisation, EDPMS closure) with an AD bank.

CBLR_2018_REG_10: Final = (
    "Customs Brokers Licensing Regulations, 2018, regulation 10"
    " (https://taxinformation.cbic.gov.in/content/html/tax_repository/customs/regulations/"
    "customs_brokers_licensing_regulations_2018/active/regulation10_v1.00.html, read 2026-12-10)"
)
CBLR_2018_REG_7: Final = (
    "Customs Brokers Licensing Regulations, 2018, regulation 7"
    " (https://taxinformation.cbic.gov.in/content/html/tax_repository/customs/regulations/"
    "customs_brokers_licensing_regulations_2018/active/regulation7_v1.00.html, read 2026-12-10)"
)
RBI_MD_EXPORTS: Final = (
    "RBI Master Direction - Export of Goods and Services, updated as on July 17, 2026"
    " (https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=10395, read 2026-12-10)"
)

CB_AUTH: Final = PackDocument(
    doc_type="CB_AUTH",
    title="LETTER OF AUTHORITY TO THE CUSTOMS BROKER",
    rows=(
        FormRow(key="exporter.name_address", label="Exporter (name and address)"),
        FormRow(key="exporter.iec", label="Importer-Exporter Code (IEC)"),
        FormRow(key="exporter.gstin", label="GSTIN"),
        FormRow(key="broker.name_address", label="Customs broker (name and address)"),
        FormRow(key="broker.licence", label="Customs broker licence number"),
        FormRow(key="shipment.ref", label="Shipment reference"),
        FormRow(key="invoice.number_and_date", label="Invoice No. & Date"),
        FormRow(key="pol", label="Port of export"),
    ),
    declaration=(
        "We authorise the customs broker named above to act for us as our Customs Broker at the"
        " Customs Station for the clearance of the export shipment described above, including"
        " filing the shipping bill and its declarations and transacting the related business with"
        " Customs (regulation 10(a) of the Customs Brokers Licensing Regulations, 2018).\n"
        "This authorisation is valid for this shipment only.\n"
        "The IEC, GSTIN, name and address given above are ours; the customs broker may verify them"
        " (regulation 10(n))."
    ),
    sources=(CBLR_2018_REG_10, CBLR_2018_REG_7),
    verify=(
        "The authorisation's particulars and wording, and whether a one-shipment authorisation is"
        " what customs brokers file, with a customs broker"
    ),
    verified=False,
)


def _ad_rows() -> tuple[FormRow, ...]:
    """The particulars every letter to the AD bank carries: the exporter and its account, the
    shipping bill and the invoice."""
    return (
        FormRow(key="bank.name_address", label="AD bank (name and branch address)"),
        FormRow(key="bank.ad_code", label="AD code"),
        FormRow(key="exporter.name_address", label="Exporter (name and address)"),
        FormRow(key="exporter.iec", label="Importer-Exporter Code (IEC)"),
        FormRow(key="bank.account_number", label="Exporter's account number"),
        FormRow(key="shipping_bill.number", label="Shipping bill number"),
        FormRow(key="shipping_bill.date", label="Shipping bill date"),
        FormRow(key="shipping_bill.port", label="Port code"),
        FormRow(key="invoice.number", label="Invoice number"),
        FormRow(key="invoice.date", label="Invoice date"),
        FormRow(key="invoice.currency", label="Invoice currency"),
        FormRow(key="invoice.total", label="Invoice value"),
    )


_AD_VERIFY: Final = "The letter's particulars and wording against the AD bank's own format"

AD_BILL_SUBMISSION: Final = PackDocument(
    doc_type="AD_LETTER",
    purpose="bill_submission",
    title="SUBMISSION OF EXPORT DOCUMENTS WITH THE SHIPPING BILL PARTICULARS",
    rows=_ad_rows(),
    declaration=(
        "We submit the export documents of the shipment described above, with the particulars of"
        " its shipping bill and a copy of the invoice, for collection or negotiation.\n"
        "Please report the shipping bill in the Export Data Processing and Monitoring System"
        " (EDPMS) and handle the documents as instructed."
    ),
    sources=(RBI_MD_EXPORTS,),
    verify=_AD_VERIFY,
    verified=False,
)
AD_IRM_REALISATION: Final = PackDocument(
    doc_type="AD_LETTER",
    purpose="irm_realisation",
    title="REQUEST TO APPLY INWARD REMITTANCES AGAINST THE SHIPPING BILL",
    rows=_ad_rows(),
    declaration=(
        "The inward remittances listed below were received for the export described above.\n"
        "Please apply them against the shipping bill above and update the Export Data Processing"
        " and Monitoring System (EDPMS) with the realisation of the export proceeds."
    ),
    sources=(RBI_MD_EXPORTS,),
    verify=_AD_VERIFY,
    verified=False,
)
AD_EDPMS_CLOSURE: Final = PackDocument(
    doc_type="AD_LETTER",
    purpose="edpms_closure",
    title="REQUEST TO CLOSE THE SHIPPING BILL IN EDPMS",
    rows=_ad_rows(),
    declaration=(
        "We declare that the export proceeds of the shipping bill above have been realised.\n"
        "Please reconcile and close its entry in the Export Data Processing and Monitoring System"
        " (EDPMS)."
    ),
    sources=(RBI_MD_EXPORTS,),
    verify=_AD_VERIFY,
    verified=False,
)

LETTERS: Final = (CB_AUTH, AD_BILL_SUBMISSION, AD_IRM_REALISATION, AD_EDPMS_CLOSURE)
# --- end #680
