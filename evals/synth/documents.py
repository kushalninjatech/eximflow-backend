"""Synthetic export documents built from a `ShipmentMaster`, with ground truth per field.

A document is a title, labelled single fields (`Label: value` on one printed line), optional
tables (goods lines, containers) and free notes. The ground truth of a field is the value exactly
as printed and the printed text that contains it (the quote a careful reader would give), so
evidence matching can be tested against what is really on the page.

Benign variations real documents show are applied per document (legal-form punctuation and case,
weight and HS formatting, container number spacing); they must never be reported by the checker.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from evals.synth.master import ShipmentMaster

TableName = Literal["line", "equipment"]


@dataclass(frozen=True)
class TruthField:
    key: str
    value: str
    quote: str
    row: int | None = None


@dataclass
class Table:
    table: TableName
    columns: list[tuple[str, str]]  # (header, field key)
    rows: list[list[str]]


@dataclass
class SynthDocument:
    doc_type: str
    title: str
    fields: list[tuple[str, str, str]] = field(default_factory=list)  # (label, key, value)
    tables: list[Table] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    mt_lines: list[tuple[str, str, str]] = field(default_factory=list)  # (tag, key, value)

    def add(self, label: str, key: str, value: str | None) -> None:
        if value:
            self.fields.append((label, key, value))

    def remove(self, key: str) -> None:
        self.fields = [f for f in self.fields if f[1] != key]

    def replace(self, key: str, value: str) -> None:
        self.fields = [(lbl, k, value if k == key else v) for lbl, k, v in self.fields]

    def value_of(self, key: str) -> str | None:
        return next((v for _, k, v in self.fields if k == key), None)

    def truth(self) -> list[TruthField]:
        out = [TruthField(k, v, f"{lbl}: {v}") for lbl, k, v in self.fields if k]
        for tag, key, value in self.mt_lines:
            if key:
                out.append(TruthField(key, value, f"{tag}{value}"))
        for table in self.tables:
            for n, row in enumerate(table.rows):
                quote = " ".join(row)
                for (_, key), cell in zip(table.columns, row, strict=True):
                    if key and cell:
                        out.append(TruthField(key, cell, quote, n))
        return out

    def text_lines(self) -> list[str]:
        """The document as plain lines (for tests that don't render)."""
        lines = [self.title]
        lines += [f"{lbl}: {v}" for lbl, _, v in self.fields]
        lines += [f"{tag}{v}" for tag, _, v in self.mt_lines]
        for t in self.tables:
            lines.append(" ".join(h for h, _ in t.columns))
            lines += [" ".join(r) for r in t.rows]
        return lines + self.notes


# ---------------------------------------------------------------- formatting variations


def kg(value: Decimal, rng: random.Random) -> str:
    style = rng.randint(0, 2)
    if style == 0:
        return f"{value:,.3f} KGS"
    if style == 1:
        return f"{value:.2f} KG"
    return f"{value:,.2f} KGS"


def money(value: Decimal) -> str:
    return f"{value:,.2f}"


def hs(code: str, rng: random.Random, *, six: bool = False) -> str:
    if six:
        return f"{code[:4]}.{code[4:6]}"
    return rng.choice([f"{code[:4]}.{code[4:6]}.{code[6:]}", code, f"{code[:4]}.{code[4:6]}"])


def name_variant(name: str, rng: random.Random) -> str:
    """Same legal entity: case and legal-form punctuation only."""
    out = name
    if rng.random() < 0.5:
        out = out.replace("Pvt. Ltd.", "PVT LTD").replace("Co., Ltd.", "CO. LTD.")
        out = out.replace("L.L.C.", "LLC").replace("B.V.", "BV").replace("Inc.", "INC")
    if rng.random() < 0.5:
        out = out.upper()
    return out


def container_variant(number: str, rng: random.Random) -> str:
    return rng.choice(
        [
            number,
            f"{number[:4]} {number[4:10]} {number[10]}",
            f"{number[:4]}{number[4:10]}-{number[10]}",
        ]
    )


def day(d: date, rng: random.Random) -> str:
    return rng.choice([d.isoformat(), d.strftime("%d %b %Y"), d.strftime("%B %d, %Y")])


def swift_day(d: date) -> str:
    return d.strftime("%y%m%d")


# ---------------------------------------------------------------- builders


def _lines_table(m: ShipmentMaster, rng: random.Random, *, priced: bool, hs_codes: bool) -> Table:
    cols: list[tuple[str, str]] = [("Description", "line.description")]
    if hs_codes:
        cols.append(("HS", "line.hs_code"))
    cols.append(("Qty", "line.quantity"))
    if priced:
        cols += [("Unit price", "line.unit_price"), ("Amount", "line.amount")]
    rows = []
    for ln in m.lines:
        row = [ln.product.description]
        if hs_codes:
            row.append(hs(ln.product.hs_code, rng))
        row.append(f"{ln.quantity:,.2f} {ln.product.unit}")
        if priced:
            row += [f"{m.currency} {ln.product.unit_price:.2f}", f"{m.currency} {money(ln.amount)}"]
        rows.append(row)
    return Table("line", cols, rows)


def proforma(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("PI", "PROFORMA INVOICE")
    d.add("Proforma No", "proforma.number", m.proforma_number)
    d.add("Date", "document.date", day(m.invoice_date - timedelta(days=20), rng))
    d.add("Buyer order", "po.number", m.po_number)
    d.add("Seller", "shipper.name", m.shipper.name)
    d.add("Buyer", "buyer.name", name_variant(m.consignee.name, rng))
    d.add("Terms of delivery", "incoterm", m.incoterm)
    d.add("Total amount", "invoice.amount", f"{m.currency} {money(m.total_amount)}")
    d.add("Currency", "invoice.currency", m.currency)
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Port of discharge", "transport.pod", m.pod.printed)
    d.add("Goods", "goods.description", m.description)
    d.add("HS code", "goods.hs_code", hs(m.hs_code, rng))
    d.tables.append(_lines_table(m, rng, priced=True, hs_codes=False))
    return d


def commercial_invoice(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("CI", "COMMERCIAL INVOICE")
    d.add("Invoice No", "invoice.number", m.invoice_number)
    d.add("Invoice date", "invoice.date", day(m.invoice_date, rng))
    d.add("Buyer order", "po.number", m.po_number)
    d.add("Exporter", "shipper.name", m.shipper.name)
    d.add("Exporter address", "shipper.address", m.shipper.address)
    d.add("Consignee", "consignee.text", name_variant(m.consignee.name, rng))
    d.add("Consignee address", "consignee.address", m.consignee.address)
    d.add("Notify party", "notify.text", name_variant(m.notify.name, rng))
    d.add("Terms of delivery", "incoterm", m.incoterm)
    d.add("Invoice total", "invoice.amount", f"{m.currency} {money(m.total_amount)}")
    d.add("Currency", "invoice.currency", m.currency)
    d.add("Goods", "goods.description", m.description)
    d.add("HS code", "goods.hs_code", hs(m.hs_code, rng))
    d.add("Packages", "goods.packages_count", f"{m.packages} {m.lines[0].product.package_type}")
    d.add("Net weight", "goods.net_weight_kg", kg(m.net_kg, rng))
    d.add("Gross weight", "goods.gross_weight_kg", kg(m.gross_kg, rng))
    d.add("Vessel", "transport.vessel", m.vessel)
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Port of discharge", "transport.pod", m.pod.printed)
    if m.lc:
        d.add("Documentary credit No", "lc.number", m.lc.number)
    d.tables.append(_lines_table(m, rng, priced=True, hs_codes=True))
    return d


def packing_list(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("PL", "PACKING LIST")
    d.add("Invoice No", "invoice.number", m.invoice_number)
    d.add("Invoice date", "invoice.date", day(m.invoice_date, rng))
    d.add("Exporter", "shipper.name", m.shipper.name)
    d.add("Consignee", "consignee.text", name_variant(m.consignee.name, rng))
    d.add("Goods", "goods.description", m.description)
    d.add(
        "Total packages", "goods.packages_count", f"{m.packages} {m.lines[0].product.package_type}"
    )
    d.add("Package type", "goods.package_type", m.lines[0].product.package_type)
    d.add("Total net weight", "goods.net_weight_kg", kg(m.net_kg, rng))
    d.add("Total gross weight", "goods.gross_weight_kg", kg(m.gross_kg, rng))
    d.tables.append(
        Table(
            "line",
            [("Description", "line.description"), ("Pkgs", "line.packages_count"),
             ("Net", "line.net_weight_kg"), ("Gross", "line.gross_weight_kg")],
            [
                [ln.product.description, str(ln.packages), kg(ln.net_kg, rng), kg(ln.gross_kg, rng)]
                for ln in m.lines
            ],
        )
    )  # fmt: skip
    d.tables.append(
        Table(
            "equipment",
            [("Container", "equipment.container_number"), ("Seal", "equipment.seal_number")],
            [[c.number, c.seal] for c in m.containers],
        )
    )
    return d


def bl_draft(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("BL_DRAFT", "DRAFT BILL OF LADING")
    d.add("B/L No", "transport.bl_number", m.bl_number)
    d.add("Booking No", "booking.number", m.booking_number)
    d.add("Shipper", "shipper.name", m.shipper.name)
    d.add("Shipper address", "shipper.address", m.shipper.address)
    d.add("Consignee", "consignee.text", name_variant(m.consignee.name, rng))
    d.add("Consignee address", "consignee.address", m.consignee.address)
    d.add("Notify party", "notify.text", name_variant(m.notify.name, rng))
    d.add("Carrier", "carrier.name", m.carrier)
    d.add("Vessel", "transport.vessel", m.vessel)
    d.add("Voyage", "transport.voyage", m.voyage)
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Port of discharge", "transport.pod", m.pod.printed)
    d.add("Description of goods", "goods.description", m.description)
    d.add("HS code", "goods.hs_code", hs(m.hs_code, rng, six=rng.random() < 0.5))
    d.add(
        "Number of packages",
        "goods.packages_count",
        f"{m.packages} {m.lines[0].product.package_type}",
    )
    d.add("Gross weight", "goods.gross_weight_kg", kg(m.gross_kg, rng))
    d.add(
        "Freight",
        "transport.freight_terms",
        "PREPAID" if m.incoterm in ("CIF", "CFR") else "COLLECT",
    )
    d.add("Shipped on board", "transport.shipped_on_board_date", m.etd.isoformat())
    if m.lc:
        d.add("Credit No", "lc.number", m.lc.number)
    d.tables.append(
        Table(
            "equipment",
            [("Container", "equipment.container_number"), ("Seal", "equipment.seal_number"),
             ("Type", "equipment.type"), ("Pkgs", "equipment.packages_count"),
             ("Weight", "equipment.gross_weight_kg")],
            [
                [container_variant(c.number, rng), c.seal, c.size_type, str(c.packages),
                 kg(c.gross_kg, rng)]
                for c in m.containers
            ],
        )
    )  # fmt: skip
    return d


def booking_confirmation(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("BKG", "BOOKING CONFIRMATION")
    d.add("Booking No", "booking.number", m.booking_number)
    d.add("Carrier", "carrier.name", m.carrier)
    d.add("Shipper", "shipper.name", m.shipper.name)
    d.add("Vessel", "transport.vessel", m.vessel)
    d.add("Voyage", "transport.voyage", m.voyage)
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Port of discharge", "transport.pod", m.pod.printed)
    d.add("ETD", "transport.etd", m.etd.isoformat())
    d.add("ETA", "transport.eta", m.eta.isoformat())
    d.add("Commodity", "goods.description", m.description)
    d.tables.append(
        Table(
            "equipment",
            [("Equipment", "equipment.type"), ("Note", "")],
            [[c.size_type, f"unit {n + 1}"] for n, c in enumerate(m.containers)],
        )
    )
    return d


def certificate_of_analysis(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("COA", "CERTIFICATE OF ANALYSIS")
    made = m.invoice_date - timedelta(days=rng.randint(20, 90))
    d.add("Certificate No", "certificate.number", f"COA-{m.seed:05d}")
    d.add("Date", "certificate.issue_date", m.invoice_date.isoformat())
    d.add("Issued by", "certificate.issuer", f"{m.shipper.name} Quality Laboratory")
    d.add("Product", "goods.description", m.description)
    d.add("Batch No", "analysis.batch_number", f"B{m.seed:04d}{rng.randint(10, 99)}")
    d.add("Manufactured", "analysis.manufacture_date", made.isoformat())
    d.add("Expiry", "analysis.expiry_date", (made + timedelta(days=730)).isoformat())
    d.add("Result", "inspection.result", "CONFORMS TO SPECIFICATION")
    return d


def phytosanitary(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("PHYTO", "PHYTOSANITARY CERTIFICATE")
    d.add("Certificate No", "certificate.number", f"PSC/{m.seed:06d}")
    d.add("Date of issue", "certificate.issue_date", m.invoice_date.isoformat())
    d.add(
        "Issued by", "certificate.issuer", "Plant Protection Organization of the exporting country"
    )
    d.add("Exporter", "shipper.name", m.shipper.name)
    d.add("Consignee", "consignee.text", name_variant(m.consignee.name, rng))
    d.add("Description", "goods.description", m.description)
    d.add("Botanical name", "phyto.botanical_name", m.lines[0].product.botanical_name or "-")
    d.add("Packages", "goods.packages_count", str(m.packages))
    d.add("Place of origin", "goods.origin_country", m.pol.country)
    d.add("Destination", "goods.destination_country", m.pod.country)
    d.add("Vessel", "transport.vessel", m.vessel)
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Treatment", "phyto.treatment", "Fumigated with phosphine 2 g per cbm for 72 hours")
    return d


def certificate_of_origin(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("COO", "CERTIFICATE OF ORIGIN")
    d.add("Certificate No", "certificate.number", f"CO/{m.seed:06d}")
    d.add("Date", "certificate.issue_date", m.invoice_date.isoformat())
    d.add("Issued by", "certificate.issuer", "Synthetic Chamber of Commerce")
    d.add("Exporter", "shipper.name", m.shipper.name)
    d.add("Consignee", "consignee.text", name_variant(m.consignee.name, rng))
    d.add("Goods", "goods.description", m.description)
    d.add("HS code", "goods.hs_code", hs(m.hs_code, rng))
    d.add("Packages", "goods.packages_count", str(m.packages))
    d.add("Gross weight", "goods.gross_weight_kg", kg(m.gross_kg, rng))
    d.add("Country of origin", "goods.origin_country", m.pol.country)
    d.add("Invoice No", "invoice.number", m.invoice_number)
    d.add("Vessel", "transport.vessel", m.vessel)
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Port of discharge", "transport.pod", m.pod.printed)
    return d


def mt700(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    assert m.lc is not None
    lc = m.lc
    d = SynthDocument("LC", "MT700 ISSUE OF A DOCUMENTARY CREDIT")
    amount = m.total_amount.quantize(Decimal("0.01"))
    d.mt_lines = [
        (":27:", "", "1/1"),
        (":40A:", "lc.form", "IRREVOCABLE"),
        (":20:", "lc.number", lc.number),
        (":31C:", "lc.issue_date", swift_day(lc.issue_date)),
        (":31D:", "lc.expiry_date", swift_day(lc.expiry_date)),
        (":50:", "lc.applicant", m.consignee.name),
        (":59:", "lc.beneficiary", m.shipper.name),
        (":32B:", "lc.amount", f"{m.currency}{amount:.2f}".replace(".", ",")),
        (":39A:", "lc.tolerance_pct", f"{lc.tolerance_pct}/{lc.tolerance_pct}"),
        (":43P:", "lc.partial_shipments", "NOT ALLOWED"),
        (":43T:", "lc.transhipment", "ALLOWED"),
        (":44E:", "transport.pol", m.pol.locode),
        (":44F:", "transport.pod", m.pod.locode),
        (":44C:", "lc.latest_shipment_date", swift_day(lc.latest_shipment)),
        (":45A:", "lc.goods_description", m.description),
        (":48:", "lc.presentation_days", "21"),
    ]
    d.notes.append(f"EXPIRY PLACE {m.pod.country}")
    return d


def dg_declaration(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    assert m.dg is not None
    un, cls, pg = m.dg
    d = SynthDocument("DGD", "DANGEROUS GOODS DECLARATION")
    d.add("Date", "document.date", m.invoice_date.isoformat())
    d.add("Shipper", "shipper.name", m.shipper.name)
    d.add("Consignee", "consignee.text", name_variant(m.consignee.name, rng))
    d.add("Booking No", "booking.number", m.booking_number)
    d.add("Vessel", "transport.vessel", m.vessel)
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Port of discharge", "transport.pod", m.pod.printed)
    d.add("UN No", "dg.un_number", un.replace("UN", "UN "))
    d.add("Proper shipping name", "dg.proper_shipping_name", m.description.split(" ")[0].upper())
    d.add("Class", "dg.class", cls)
    d.add("Packing group", "dg.packing_group", pg)
    d.add("Packages", "goods.packages_count", str(m.packages))
    d.add("Gross weight", "goods.gross_weight_kg", kg(m.gross_kg, rng))
    d.add("Net weight", "goods.net_weight_kg", kg(m.net_kg, rng))
    return d


def payment_advice(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    d = SynthDocument("PAYMENT_ADVICE", "PAYMENT ADVICE")
    paid = (m.total_amount * Decimal("0.3")).quantize(Decimal("0.01"))
    d.add("Reference", "payment.reference", f"FT{m.seed:08d}")
    d.add("Amount", "payment.amount", f"{m.currency} {money(paid)}")
    d.add("Currency", "payment.currency", m.currency)
    d.add("Value date", "payment.value_date", (m.invoice_date + timedelta(days=5)).isoformat())
    d.add("Remitter", "payment.remitter", m.consignee.name)
    d.add("Charges", "payment.bank_charges", f"{m.currency} 25.00")
    d.add("Beneficiary account", "payment.beneficiary_account", f"SYNTH{m.seed:010d}")
    d.add("Invoice", "invoice.number", m.invoice_number)
    return d


def lakh(value: Decimal) -> str:
    """Indian digit grouping (10,34,780.00), as customs documents in India print money."""
    whole, _, frac = f"{value:.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{whole}.{frac}"


def _customs_reading(
    m: ShipmentMaster, rng: random.Random, doc_type: str, title: str
) -> SynthDocument:
    """What an Indian broker's checklist and the filed shipping bill both print."""
    c = m.customs
    assert c is not None, "customs documents are for IN-origin masters"
    d = SynthDocument(doc_type, title)
    if doc_type == "EXPORT_DECL":
        d.add("Shipping bill No", "customs.declaration_number", c.shipping_bill_number)
        d.add("Shipping bill date", "customs.declaration_date", day(m.invoice_date, rng))
        d.add("Port code", "customs.office", f"{m.pol.locode}1")
    d.add("Invoice No", "invoice.number", m.invoice_number)
    d.add("Invoice date", "invoice.date", day(m.invoice_date, rng))
    d.add("Currency", "invoice.currency", m.currency)
    d.add("Invoice total", "invoice.amount", f"{m.currency} {money(m.total_amount)}")
    d.add("Terms of delivery", "incoterm", m.incoterm)
    d.add("Invoice value", "customs.value", f"{m.currency} {money(m.total_amount)}")
    d.add("Invoice value (INR)", "customs.value_local", lakh(m.total_amount * c.exchange_rate))
    d.add("Exchange rate", "customs.exchange_rate", str(c.exchange_rate))
    d.add("Exporter", "shipper.name", m.shipper.name)
    d.add("IEC", "shipper.customs_id", c.iec)
    d.add("GSTIN", "shipper.tax_id", c.gstin)
    d.add("AD Code", "shipper.bank_code", c.ad_code)
    d.add("Buyer", "buyer.name", name_variant(m.consignee.name, rng))
    d.add("Consignee", "consignee.text", name_variant(m.consignee.name, rng))
    d.add("Port of loading", "transport.pol", m.pol.printed)
    d.add("Port of discharge", "transport.pod", m.pod.printed)
    d.add("Country of destination", "goods.destination_country", m.pod.country)
    d.add("HS code", "goods.hs_code", hs(m.hs_code, rng))
    d.add("Packages", "goods.packages_count", f"{m.packages} {m.lines[0].product.package_type}")
    d.add("Net weight", "goods.net_weight_kg", kg(m.net_kg, rng))
    d.add("Gross weight", "goods.gross_weight_kg", kg(m.gross_kg, rng))
    d.add("IGST basis", "customs.export_tax_basis", c.export_tax_basis)
    if c.export_tax_basis == "IGST PAID":
        igst = (m.total_amount * c.exchange_rate * Decimal("0.18")).quantize(Decimal("0.01"))
        d.add("IGST amount (INR)", "customs.export_tax_amount", lakh(igst))
    d.add("RoDTEP declaration", "customs.duty_remission_claimed", "Y")
    d.add("Exporter's declaration", "customs.exporter_declaration", "Y")
    cols = [
        ("Description", "line.description"), ("RITC", "line.hs_code"), ("Qty", "line.quantity"),
        ("Value", "line.amount"), ("Scheme", "line.scheme_code"),
        ("RoDTEP (INR)", "line.duty_remission_amount"), ("DBK (INR)", "line.drawback_amount"),
        ("DBK Sr", "line.drawback_serial_no"),
    ]  # fmt: skip
    rows = [
        [
            ln.product.description,
            hs(ln.product.hs_code, rng),
            f"{ln.quantity:,.2f} {ln.product.unit}",
            money(ln.amount),
            claim.scheme_code,
            lakh(claim.duty_remission_amount),
            lakh(claim.drawback_amount) if claim.scheme_code == "19" else "",
            claim.drawback_serial_no,
        ]
        for ln, claim in zip(m.lines, c.claims, strict=True)
    ]
    d.tables.append(Table("line", cols, rows))
    return d


def customs_checklist(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    return _customs_reading(m, rng, "CUSTOMS_CHECKLIST", "CHECKLIST FOR SHIPPING BILL")


def shipping_bill(m: ShipmentMaster, rng: random.Random) -> SynthDocument:
    return _customs_reading(m, rng, "EXPORT_DECL", "SHIPPING BILL FOR EXPORT")


BUILDERS = {
    "PI": proforma,
    "CI": commercial_invoice,
    "PL": packing_list,
    "BL_DRAFT": bl_draft,
    "BKG": booking_confirmation,
    "COA": certificate_of_analysis,
    "PHYTO": phytosanitary,
    "COO": certificate_of_origin,
    "LC": mt700,
    "DGD": dg_declaration,
    "PAYMENT_ADVICE": payment_advice,
    "CUSTOMS_CHECKLIST": customs_checklist,
    "EXPORT_DECL": shipping_bill,
}


def document_set(m: ShipmentMaster) -> list[str]:
    """Which documents this shipment has (by industry, DG, LC)."""
    kinds = ["PI", "CI", "PL", "BKG", "BL_DRAFT", "COO", "PAYMENT_ADVICE"]
    if m.industry.name in ("chemicals", "pharma", "spices"):
        kinds.append("COA")
    if m.industry.plant_origin:
        kinds.append("PHYTO")
    if m.dg is not None:
        kinds.append("DGD")
    if m.lc is not None:
        kinds.append("LC")
    if m.pol.country == "IN":
        kinds += ["CUSTOMS_CHECKLIST", "EXPORT_DECL"]
    return kinds


def build(m: ShipmentMaster, kind: str, rng: random.Random) -> SynthDocument:
    return BUILDERS[kind](m, rng)
