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
