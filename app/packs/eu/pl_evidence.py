"""Poland's proof of export and of intra-Community dispatch (#515): the evidence rules of the PL
variants of `EXPORT_EXEMPT` and `INTRA_EU_SUPPLY` (`app/packs/eu/einvoice.py`), in place of the
union rule they would otherwise copy.

Both 0% rates hang on proof being in hand before the deadline for the VAT return of the supply's
period: the 25th of the following month for a monthly filer (Ustawa o podatku od towarów i usług
art. 41 ust. 6, art. 42 ust. 1 pkt 2, art. 99 ust. 1). Read 2026-12-05 in the official
consolidated text, Dz.U. 2026 poz. 1263, and cross-checked against ISAP's working text (only
art. 41 ust. 1 changes, from 2027-01-01, which these rules don't touch).
"""

from __future__ import annotations

from typing import Final

from app.packs.facts import Deadline, EvidenceRule, StartEvent, to_verify

DZU_2026_1263: Final = "https://api.sejm.gov.pl/eli/acts/DU/2026/1263/text.pdf"
ACT_TEXTS: Final = "https://api.sejm.gov.pl/eli/acts/DU/2004/535"
ISAP_WORKING_TEXT: Final = "https://api.sejm.gov.pl/eli/acts/DU/2004/535/text/U/D20040535Lj.pdf"
EXPORT_READ: Final = (
    f"{DZU_2026_1263} (VAT Act, consolidated text Dz.U. 2026 poz. 1263: art. 41 ust. 6, 6a, 7, "
    "8, 9 and art. 99 ust. 1; read 2026-12-05)"
)
INTRA_READ: Final = (
    f"{DZU_2026_1263} (VAT Act, consolidated text Dz.U. 2026 poz. 1263: art. 20 ust. 1, art. 42 "
    "ust. 1 pkt 2, 3, 11, 12 and 12a, art. 99 ust. 1; read 2026-12-05)"
)
CROSS_CHECK: Final = (
    f"{ISAP_WORKING_TEXT} (ISAP working text t.j. Dz.U. 2026 poz. 1263, 1270, 1446, 1509; list "
    f"of consolidated texts {ACT_TEXTS}; read 2026-12-05)"
)
MONTHLY_RETURN: Final = (
    "monthly filers: the VAT return is due by the 25th of the month after the period "
    "(art. 99 ust. 1)"
)

# TODO(verify): Polish quarterly filers (art. 99 ust. 2 and 3) file by the 25th of the month after
# the quarter, so their proof is due later than the monthly filer's date these rules encode; the
# pack can't tell the two apart, so the task's due date is a monthly filer's.

# TODO(verify): Poland's export deadline counts from the supply (tax point, art. 19a ust. 1), but
# the invoice task counts a time of supply from the invoice's issue date, and an export invoice may
# be issued up to the 15th of the month after the supply (art. 106i ust. 1): a supply on 20 Dec
# invoiced on 10 Jan is due 25 Jan, not the task's 25 Feb. Nor is a 25th that falls on a weekend
# or holiday moved to the next working day (Ordynacja podatkowa art. 12 § 5); that errs early.

# Art. 42 ust. 3: the carrier's (forwarder's) transport document, each with the cargo
# specification (packing list); pkt 2 and 4 are repealed.
CARRIER_DOCUMENTS: Final = ("CMR", "BL", "SWB", "AWB")
CARGO_SPECIFICATION: Final = "PL"
# Art. 42 ust. 11, as one further set: insurance or freight documents (pkt 2), proof of payment
# (pkt 3) and the buyer's order as its trade correspondence (pkt 1).
OTHER_PROOF: Final = ("INS", "PAYMENT_ADVICE", "PO")

PL_EXPORT_EVIDENCE: Final = EvidenceRule(
    documents=("CUSTOMS_DEC", "EXIT_CONFIRMATION"),
    deadline=Deadline(
        start=StartEvent.TIME_OF_SUPPLY,
        months=1,
        day_of_month=25,
        rule=(
            "Before the deadline for the VAT return for the supply's period (art. 41 ust. 6); "
            f"{MONTHLY_RETURN}."
        ),
    ),
    consequence=(
        "Not reported at 0% for the supply's period: report it in the next period at 0% if the "
        "document arrives before that return's deadline; otherwise the domestic rate applies, "
        "corrected in the period the document arrives (VAT Act art. 41 ust. 7–9)."  # noqa: RUF001
    ),
    provenance=to_verify(
        EXPORT_READ,
        CROSS_CHECK,
        what=(
            "Tax adviser (Poland): 0% applies to an export if, before the deadline for the VAT "
            "return for the period, the taxpayer received the document confirming the goods "
            'left the EU ("przed upływem terminu do złożenia deklaracji podatkowej za dany '
            'okres rozliczeniowy otrzymał dokument potwierdzający wywóz", art. 41 ust. 6), in '
            "particular the electronic document from the export-declaration system or its "
            "customs-confirmed printout (ust. 6a pkt 1), mapped to EXIT_CONFIRMATION; ust. 6a "
            "pkt 2 and 3 (the system's document received outside it, a paper export declaration "
            "confirmed by customs) are not modelled. The next-period route needs the customs "
            "document confirming the export procedure (ust. 8), mapped to CUSTOMS_DEC. Confirm "
            "the deadline counts from the supply (tax point) and is a monthly filer's (the 25th "
            "of the next month, art. 99 ust. 1); quarterly filers (art. 99 ust. 2) are later. "
            "The task counts from the invoice's issue date, which may be up to the 15th of the "
            "month after the supply (art. 106i ust. 1), so a late invoice makes the real "
            "deadline earlier than the task's; and a 25th on a weekend or holiday is not moved "
            "to the next working day (Ordynacja podatkowa art. 12 § 5), so the task is then early. "
            "The consequence is EximFlow's wording of ust. 7 and 9."
        ),
    ),
)

# TODO(verify): Poland's intra-Community supply deadline counts from the invoice date; the tax
# point is the invoice, at the latest the 15th of the month after the supply (art. 20 ust. 1),
# so an invoice issued after that 15th makes the real deadline earlier than the task's.

PL_INTRA_EU_EVIDENCE: Final = EvidenceRule(
    documents=(),
    any_of=(
        *((carrier, CARGO_SPECIFICATION) for carrier in CARRIER_DOCUMENTS),
        OTHER_PROOF,
    ),
    deadline=Deadline(
        start=StartEvent.INVOICE_DATE,
        months=1,
        day_of_month=25,
        rule=(
            "Before the deadline for the VAT return for the supply's period (art. 42 ust. 1 "
            f"pkt 2); {MONTHLY_RETURN}."
        ),
    ),
    consequence=(
        "Leave the supply out of that period's return; if the evidence is still missing by the "
        "return deadline for the period after next (monthly filers), report it at the domestic "
        "rate; when the evidence arrives, report it at 0% and correct the return (art. 42 "
        "ust. 12 pkt 2, ust. 12a)."
    ),
    provenance=to_verify(
        INTRA_READ,
        CROSS_CHECK,
        what=(
            "Tax adviser (Poland): 0% applies if, before the deadline for the VAT return for the "
            "period, the taxpayer holds evidence that the goods left Poland and reached the "
            "buyer in another member state (art. 42 ust. 1 pkt 2). Ust. 3: the transport "
            'documents received from the carrier (forwarder) ("dokumenty przewozowe otrzymane '
            'od przewoźnika (spedytora)") together with the cargo specification ("specyfikacja '
            'poszczególnych sztuk ładunku"), read as CMR, BL, SWB or AWB each with the packing '
            "list (PL). Ust. 11, where those don't confirm delivery unambiguously, allows other "
            "documents, in particular trade correspondence with the buyer including the order, "
            "insurance or freight documents, proof of payment and the buyer's confirmation of "
            "receipt; read as one set (INS, PAYMENT_ADVICE, PO); the buyer's confirmation has no "
            "document type. Not modelled: transport by the seller or buyer's own means (ust. 4, "
            "the cargo specification plus a document with the buyer's confirmation of receipt). "
            "Confirm the deadline counts from the invoice date: the tax point is the invoice, "
            "at the latest the 15th of the month after the supply (art. 20 ust. 1); and that it "
            "is a monthly filer's (art. 99 ust. 1; quarterly filers, art. 42 ust. 12 pkt 1, "
            "differ). The consequence is EximFlow's wording of art. 42 ust. 12 pkt 2 and 12a."
        ),
    ),
)
