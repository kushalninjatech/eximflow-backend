"""Viet Nam: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/asean.md (Vietnam rows)."""

from __future__ import annotations

from datetime import date
from typing import Final

from app.packs.facts import (
    DayCount,
    Deadline,
    Destination,
    EInvoicePhase,
    EInvoiceScheme,
    EvidenceRule,
    Residency,
    ResidencyRule,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)

VAT_LAW: Final = "https://datafiles.chinhphu.vn/cpp/files/vbpq/2025/01/luat48.pdf"
CUSTOMS_LAW: Final = "https://datafiles.chinhphu.vn/cpp/files/vbpq/2026/3/54-vbhn-vpqh.pdf"
ACCOUNTING: Final = "https://portal.mof.gov.vn/hoidapcstc/home/cthoidap/162984"
_START_ASSUMED = (
    "The period is verified (search excerpt); its start is not stated, so the end of the "
    "calendar year is assumed."
)

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, VAT 0%",
        effective_from=date(2025, 7, 1),
        applies_when="Exported goods, other than the listed exclusions (such as technology or "
        "intellectual-property transfers abroad)",
        legal_basis="Law on VAT 48/2024/QH15 art. 9(1)(a), art. 13",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        e_invoice="E_COMMERCIAL_INVOICE",
        evidence=EvidenceRule(
            documents=("CI", "PAYMENT_ADVICE", "CUSTOMS_DEC"),
            effective_from=date(2025, 7, 1),
            provenance=verified(VAT_LAW),
        ),
        notes=(
            "Conditions: a contract with the foreign party, an invoice, non-cash payment "
            "documents and a customs declaration, plus a packing list, bill of lading or "
            "insurance certificate where applicable.",
        ),
        provenance=verified(VAT_LAW),
    ),
)

E_INVOICE: Final = (
    EInvoiceScheme(
        code="E_COMMERCIAL_INVOICE",
        name="E-commercial invoice (hóa đơn thương mại điện tử)",
        issued_through="The exporter's e-invoicing system, sending the invoice data to the tax "
        "authority",
        destinations=(Destination.ABROAD,),
        phases=(
            EInvoicePhase(
                starts=date(2025, 6, 1),
                scope=(
                    "Exporters able to send invoice data to the tax authority; others may issue "
                    "an e-VAT or e-sales invoice"
                ),
            ),
        ),
        issue_deadline=Deadline(
            start=StartEvent.CUSTOMS_CLEARANCE,
            days=1,
            day_count=DayCount.WORKING,
            rule="No later than the next working day after customs clearance",
        ),
        notes=("Decree 123/2020/ND-CP as amended by Decree 70/2025/ND-CP.",),
        provenance=verified(
            "https://xaydungchinhsach.chinhphu.vn/mot-so-noi-dung-moi-cua-nghi-dinh-so-70-2025-nd-cp-ve-hoa-don-chung-tu-119250403074719995.htm",
            CUSTOMS_LAW,
        ),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="ACCOUNTING_DOCUMENTS",
        name="Accounting documents used for bookkeeping and financial statements, ledgers and "
        "annual financial statements",
        years=10,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="Decree 174/2016/ND-CP art. 9: at least 10 years",
        document_types=("CI", "FREIGHT_INV", "PAYMENT_ADVICE"),
        provenance=to_verify(ACCOUNTING, what=_START_ASSUMED),
    ),
    RetentionRule(
        code="OTHER_ACCOUNTING_DOCUMENTS",
        name="Other accounting documents",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="Decree 174/2016/ND-CP art. 9: at least 5 years",
        provenance=to_verify(ACCOUNTING, what=_START_ASSUMED),
    ),
    RetentionRule(
        code="CUSTOMS_DOSSIER",
        name="Customs dossier",
        years=5,
        start=StartEvent.DECLARATION_ACCEPTANCE,
        legal_basis="Customs Law: 5 years from the date the declaration is registered",
        document_types=("CUSTOMS_DEC",),
        provenance=verified(CUSTOMS_LAW),
    ),
)

RESIDENCY: Final = Residency(
    suggested_cells=("ap-1",),
    rules=(
        ResidencyRule(
            code="PERSONAL_DATA_TRANSFERS",
            summary=(
                "A controller transferring personal data abroad prepares a transfer impact "
                "assessment dossier, files it with the Ministry of Public Security and updates it "
                "periodically; the Ministry can order transfers to stop."
            ),
            legal_basis="Law on Personal Data Protection 91/2025/QH15 (in force 1 Jan 2026); "
            "Decree 356/2025/ND-CP arts. 17-18",
            tenant_duty="File the transfer impact dossier with the Ministry of Public Security "
            "within 60 days of the first transfer.",
            provenance=verified(
                "https://congbaocdn.chinhphu.vn/CongBaoCP/VanBan/2025/6/45578/57730-1-2025971-97291-2025-qh15.pdf",
                "https://congbaocdn.chinhphu.vn/180507251028987904/2026/1/17/356signed-1768638052103952849513.pdf",
            ),
        ),
    ),
)

# --- #498 e-invoice reference (proposal for the expert; the verified E_INVOICE row is not edited)
# TODO(verify): Decree 254/2026 repealed Decrees 123/2020 and 70/2025 from 1 Jul 2026 (art. 43(2)(a)
# and (c)), so the E_COMMERCIAL_INVOICE row is stale. Under Decree 254/2026, art. 8(3) defines the
# e-commercial invoice for exporters who meet the condition of sending commercial-invoice data
# electronically to the tax authority; otherwise they choose an e-VAT or e-sales invoice. Art.
# 6(3)(c) lets exporters use an e-commercial, e-VAT or e-sales invoice, issued at the time in art.
# 9(1). Art. 12 has the tax authority give a code only to invoices "có mã của cơ quan thuế". No
# per-invoice government identifier was found for the e-commercial invoice, so no label is
# proposed; proposed: unlink EXPORT_ZERO_RATED.e_invoice (or have #192 restate the scheme). Still
# to verify: whether an e-commercial invoice ever carries a tax-authority code, and the issue
# deadline under art. 9(1) (the row says next working day after customs clearance).
# Sources (read 2026-12-05): https://xdcs.cdnchinhphu.vn/446259493575335936/2026/7/13/254-ndcp-signed-hoa-don-dien-tu-1783935351029278986043.pdf ;
# https://vanban.chinhphu.vn/?pageid=27160&docid=218689
# --- end #498
