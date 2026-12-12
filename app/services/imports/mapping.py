"""Column mapping: deterministic header matching first, the AI proposal only for the rest.

1. Headers are normalised (accents and punctuation removed, case folded; non-Latin scripts kept)
   and matched against a multilingual synonyms table. An exact synonym wins over a synonym the
   header merely contains; among contained synonyms the longest wins.
2. Known ambiguous headers ("Notify", "Contact", "Ref"...) are flagged, with alternatives; a few
   generic words mean one field in one kind only ("Name" in a contacts sheet is the person).
3. Columns without a header match are sniffed by their values (emails, phones, URLs, currency
   codes, HS codes).
4. What is still unmapped, weak or ambiguous goes to the `import_column_mapping` reader; its answer
   is merged here. An AI answer never clears a deterministic ambiguity on its own unless it is
   confident and agrees with one of the alternatives.
5. Two columns claiming one field: the stronger keeps it, the other is flagged.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from app.core.integration_constants import ImportField, ImportKind, fields_for
from app.schemas.imports import MappingSource

F = ImportField

# Normalised synonyms per field. Multilingual: English, Hindi/Hinglish, Arabic, Spanish, French,
# German, Portuguese, Chinese, Turkish (common trade spreadsheets).
SYNONYMS: dict[ImportField, tuple[str, ...]] = {
    F.LEGAL_NAME: (
        "company name", "company", "legal name", "party name", "customer name", "supplier name",
        "buyer name", "vendor name", "name of company", "firm name", "firm", "business name",
        "registered name", "account name", "organisation", "organization", "organisation name",
        "organization name", "razon social", "nombre de la empresa", "empresa", "raison sociale",
        "nom de l entreprise", "societe", "firmenname", "unternehmen", "nome da empresa",
        "company ka naam", "kampani", "कंपनी का नाम", "कंपनी", "फर्म का नाम", "اسم الشركة",
        "الشركة", "公司名称", "公司", "企业名称", "客户名称", "sirket adi", "firma adi",
    ),
    F.DISPLAY_NAME: (
        "short name", "display name", "trading name", "trade name", "alias", "nick name",
        "nickname", "brand name", "dba", "nombre comercial", "nom commercial", "kurzname",
        "nome fantasia", "简称", "الاسم التجاري",
    ),
    F.ROLES: (
        "type", "party type", "category", "role", "roles", "customer supplier", "relationship",
        "party category", "partner type", "tipo", "tipo de cliente", "type de partenaire",
        "partnertyp", "art", "प्रकार", "النوع", "类型", "tur",
    ),
    F.COUNTRY: (
        "country", "country name", "nation", "country code", "pais", "pays", "land", "देश",
        "الدولة", "البلد", "国家", "ulke",
    ),
    F.TAX_ID: (
        "tax id", "tax no", "tax number", "tax registration", "vat", "vat no", "vat number",
        "vat id", "gstin", "gst", "gst no", "gst number", "ein", "tin", "eori", "trn", "cnpj",
        "rfc", "nif", "cif", "ust idnr", "steuernummer", "tva", "numero de tva", "uid",
        "jiao shui", "जीएसटी", "الرقم الضريبي", "税号", "vergi no",
    ),
    F.EMAIL: (
        "email", "e mail", "email id", "email address", "mail", "mail id", "correo",
        "correo electronico", "courriel", "e mail adresse", "ईमेल", "البريد الالكتروني",
        "البريد الإلكتروني", "邮箱", "电子邮件", "e posta",
    ),
    F.WEBSITE: (
        "website", "web", "url", "site", "web site", "homepage", "sitio web", "site web",
        "webseite", "网站", "الموقع",
    ),
    F.PHONE: (
        "phone", "telephone", "tel", "mobile", "mobile no", "mobile number", "cell", "contact no",
        "contact number", "phone number", "phone no", "tel no", "telefono", "telephone fixe",
        "telefon", "handy", "celular", "फोन", "मोबाइल", "هاتف", "جوال", "电话", "手机",
    ),
    F.WHATSAPP: ("whatsapp", "whatsapp no", "whatsapp number", "wa number", "whats app"),
    F.CONTACT_NAME: (
        "contact person", "contact name", "attention", "attn", "person", "representative",
        "persona de contacto", "contacto", "interlocuteur", "ansprechpartner",
        "pessoa de contato", "संपर्क व्यक्ति", "جهة الاتصال", "联系人", "yetkili",
    ),
    F.ADDRESS_LINE1: (
        "address", "address 1", "address line 1", "street", "street address", "addr",
        "direccion", "adresse", "anschrift", "strasse", "endereco", "पता", "العنوان", "地址",
        "billing address", "registered address", "adres",
    ),
    F.ADDRESS_LINE2: ("address 2", "address line 2", "addr2", "address2"),
    F.CITY: (
        "city", "town", "ciudad", "ville", "stadt", "ort", "cidade", "शहर", "المدينة", "城市",
        "sehir",
    ),
    F.REGION: (
        "state", "province", "region", "county", "state or region", "state province", "estado", "provincia", "bundesland", "राज्य",
        "المنطقة", "省", "emirate",
    ),
    F.POSTAL_CODE: (
        "zip", "zip code", "postal code", "postcode", "pin", "pin code", "pincode",
        "codigo postal", "code postal", "plz", "postleitzahl", "cep", "पिन कोड",
        "الرمز البريدي", "邮编", "posta kodu",
    ),
    F.DEFAULT_CURRENCY: (
        "currency", "curr", "ccy", "moneda", "devise", "wahrung", "waehrung", "moeda", "मुद्रा",
        "العملة", "币种", "货币", "para birimi",
    ),
    F.PAYMENT_TERMS_DAYS: (
        "payment terms", "credit days", "credit period", "terms days", "payment days",
        "credit terms", "dias de credito", "plazo de pago", "delai de paiement", "zahlungsziel",
        "prazo de pagamento", "क्रेडिट दिन", "مدة الائتمان", "账期", "vade",
    ),
    F.NOTES: (
        "notes", "remarks", "comments", "note", "remark", "observaciones", "remarques",
        "bemerkungen", "anmerkungen", "observacoes", "टिप्पणी", "ملاحظات", "备注", "notlar",
    ),
    F.SKU: (
        "sku", "item code", "product code", "code", "article no", "article number", "part no",
        "part number", "item no", "item number", "codigo", "reference", "artikelnummer",
        "art nr", "codigo do produto", "货号", "编码", "urun kodu",
    ),
    F.NAME: (
        "product name", "item name", "name", "product", "item", "producto",
        "nombre del producto", "produit", "designation", "artikel", "bezeichnung", "produto",
        "उत्पाद", "المنتج", "品名", "产品名称", "urun adi",
    ),
    F.DESCRIPTION: (
        "description", "desc", "details", "specification", "spec", "descripcion",
        "beschreibung", "descricao", "विवरण", "الوصف", "描述", "规格", "aciklama",
    ),
    F.CATEGORY: (
        "category", "product category", "group", "product group", "family", "categoria",
        "categorie", "kategorie", "warengruppe", "श्रेणी", "الفئة", "类别", "kategori",
    ),
    F.HS_CODE: (
        "hs code", "hs", "hsn", "hsn code", "tariff code", "customs code", "commodity code",
        "hts", "hts code", "taric", "cn code", "ncm", "harmonized code", "itc hs",
        "codigo arancelario", "zolltarifnummer", "海关编码", "hs编码", "gtip",
    ),
    F.UNIT: (
        "unit", "uom", "unit of measure", "units", "unidad", "unite", "einheit", "unidade",
        "इकाई", "الوحدة", "单位", "birim",
    ),
    F.NET_WEIGHT_PER_UNIT: (
        "net weight", "net wt", "weight", "nett weight", "peso neto", "poids net",
        "nettogewicht", "peso liquido", "净重", "net agirlik",
    ),
    F.WEIGHT_UNIT: ("weight unit", "wt unit", "weight uom"),
    F.ORIGIN_COUNTRY: (
        "origin", "country of origin", "coo", "made in", "origin country", "pais de origen",
        "pays d origine", "ursprungsland", "pais de origem", "原产地", "mense",
    ),
    F.DEFAULT_PACKING: (
        "packing", "packaging", "pack", "package", "pack type", "embalaje", "emballage",
        "verpackung", "embalagem", "包装", "ambalaj",
    ),
    F.IS_DG: (
        "dg", "dangerous goods", "hazardous", "hazmat", "imdg", "mercancia peligrosa",
        "gefahrgut", "危险品",
    ),
    F.TITLE: (
        "title", "job title", "designation", "position", "job", "cargo", "puesto", "poste",
        "fonction", "funktion", "positie", "पद", "المسمى الوظيفي", "职位", "职务", "unvan",
    ),
    F.IS_PRIMARY: (
        "primary", "primary contact", "main contact", "is primary", "default contact",
        "principal", "contacto principal", "contact principal", "hauptkontakt",
        "contato principal", "主要联系人", "ana kisi",
    ),
    # open balances (ADR 0112)
    F.BUYER: (
        "buyer", "buyer name", "customer", "customer name", "client", "client name", "importer",
        "party", "bill to", "sold to", "kunde", "cliente", "comprador", "acheteur", "खरीदार",
        "المشتري", "买方", "客户", "alici",
    ),
    F.BUYER_TAX_ID: (
        "buyer tax id", "customer tax id", "buyer vat", "buyer gstin", "customer vat",
        "customer gstin", "tax id", "vat", "vat no", "gstin", "tax number", "trn", "ein",
    ),
    F.CURRENCY: (
        "currency", "curr", "ccy", "invoice currency", "order currency", "lc currency",
        "price currency", "moneda", "devise", "wahrung", "waehrung", "moeda", "मुद्रा", "العملة",
        "币种", "货币", "para birimi",
    ),
    F.INCOTERM: (
        "incoterm", "incoterms", "inco term", "delivery terms", "terms of delivery",
        "trade terms", "price basis", "basis", "lieferbedingung", "condicion de entrega",
    ),
    F.INCOTERM_PLACE: (
        "incoterm place", "named place", "incoterm location", "incoterms place", "place",
        "delivery place",
    ),
    F.PRICE_LIST_NAME: (
        "price list", "price list name", "pricelist", "list name", "list", "tariff name",
        "lista de precios", "liste de prix", "preisliste", "价格表",
    ),
    F.VALID_FROM: (
        "valid from", "effective from", "from date", "start date", "valid since", "from",
        "gultig ab", "valido desde", "valable a partir de",
    ),
    F.VALID_TO: (
        "valid to", "valid until", "valid till", "effective to", "to date", "end date", "until",
        "gultig bis", "valido hasta", "valable jusqu au",
    ),
    F.COUNTRIES: ("countries", "markets", "country list", "for countries", "market"),
    F.MOQ: (
        "moq", "minimum order quantity", "min order qty", "min qty", "minimum quantity",
        "minimum order",
    ),
    F.UNIT_PRICE: (
        "unit price", "price", "price per unit", "unit rate", "selling price", "rate",
        "precio unitario", "precio", "prix unitaire", "prix", "stuckpreis", "einzelpreis",
        "preis", "preco unitario", "单价", "birim fiyat",
    ),
    F.PRICE_BREAKS: (
        "quantity breaks", "price breaks", "breaks", "volume breaks", "tiered prices",
        "slab rates", "slabs", "staffelpreise",
    ),
    F.ACTIVE: ("active", "is active", "status", "in use", "enabled"),
    F.ORDER_NUMBER: (
        "order number", "order no", "order", "so number", "so no", "sales order",
        "sales order number", "order ref", "order reference", "contract number", "contract no",
        "pedido", "numero de pedido", "commande", "auftrag", "auftragsnummer", "订单号",
        "siparis no",
    ),
    F.CUSTOMER_PO_NUMBER: (
        "buyer po number", "buyer po", "po number", "po no", "customer po", "customer po number",
        "purchase order", "purchase order number", "buyer reference", "customer reference",
        "your reference", "buyer ref",
    ),
    F.CUSTOMER_PO_DATE: ("buyer po date", "po date", "customer po date", "purchase order date"),
    F.PI_NUMBER: (
        "pi number", "pi no", "proforma number", "proforma invoice number", "proforma no",
        "proforma", "pi",
    ),
    F.PI_DATE: ("pi date", "proforma date", "proforma invoice date"),
    F.PAYMENT_TERM: (
        "payment term", "payment terms", "terms of payment", "terms", "condiciones de pago",
        "conditions de paiement", "zahlungsbedingungen", "付款方式",
    ),
    F.PAYMENT_METHOD: (
        "payment method", "payment mode", "mode of payment", "payment type", "forma de pago",
        "mode de paiement", "zahlungsart",
    ),
    F.LATEST_SHIP_DATE: (
        "latest shipment date", "latest ship date", "last shipment date", "ship by",
        "shipment date", "lsd", "44c",
    ),
    F.QUANTITY: (
        "quantity", "qty", "order qty", "ordered quantity", "ordered qty", "cantidad",
        "quantite", "menge", "quantidade", "数量", "miktar",
    ),
    F.SHIPPED_QUANTITY: (
        "shipped quantity", "shipped qty", "qty shipped", "quantity shipped", "dispatched qty",
        "dispatched quantity", "delivered qty", "shipped",
    ),
    F.SHIPMENT_NUMBER: (
        "shipment number", "shipment no", "shipment", "shipment ref", "file number", "file no",
        "job number", "job no", "shipment id", "envio", "expedition", "sendung",
    ),
    F.TRADE_DIRECTION: ("direction", "export import", "trade direction", "exp imp", "imp exp"),
    F.MODE: ("mode", "transport mode", "mode of transport", "shipping mode", "via"),
    F.POL: (
        "port of loading", "pol", "loading port", "origin port", "load port", "puerto de carga",
        "port de chargement", "verladehafen",
    ),
    F.POD: (
        "port of discharge", "pod", "discharge port", "destination port", "port of destination",
        "puerto de descarga", "port de dechargement", "loschhafen",
    ),
    F.DESTINATION_COUNTRY: (
        "destination country", "country of destination", "destination", "to country",
        "pais de destino", "pays de destination", "bestimmungsland",
    ),
    F.ETD: (
        "etd", "departure", "departure date", "sailing date", "date of departure",
        "estimated departure",
    ),
    F.ETA: ("eta", "arrival", "arrival date", "estimated arrival", "date of arrival"),
    F.CONTAINER_NUMBERS: (
        "container numbers", "container number", "containers", "container no", "container nos",
        "cntr no", "container",
    ),
    F.BL_NUMBER: (
        "bl number", "bl no", "b l number", "b l no", "bill of lading", "bill of lading number",
        "awb", "awb number", "mbl", "hbl", "bl",
    ),
    F.OPS_STATE: (
        "operations status", "ops status", "shipment status", "status", "cargo status", "stage",
    ),
    F.DOCUMENTS_STATE: ("documents status", "document status", "docs status"),
    F.MONEY_STATE: ("money status", "payment status", "finance status", "collection status"),
    F.REGULATORY_STATE: (
        "customs status", "regulatory status", "clearance status", "customs",
    ),
    F.INVOICE_NUMBER: (
        "invoice number", "invoice no", "invoice", "inv no", "inv number", "bill number",
        "bill no", "factura", "numero de factura", "facture", "rechnung", "rechnungsnummer",
        "发票号", "fatura no",
    ),
    F.INVOICE_DATE: (
        "invoice date", "inv date", "bill date", "fecha de factura", "date de facture",
        "rechnungsdatum",
    ),
    F.DUE_DATE: (
        "due date", "due on", "payment due", "due", "maturity date", "vencimiento", "echeance",
        "falligkeit",
    ),
    F.INVOICE_AMOUNT: (
        "invoice amount", "invoice value", "invoice total", "total", "total amount", "value",
        "gross amount", "importe", "montant", "betrag",
    ),
    F.OUTSTANDING_AMOUNT: (
        "outstanding amount", "outstanding", "balance", "balance due", "amount due", "unpaid",
        "open amount", "pending amount", "saldo", "solde", "offener betrag",
    ),
    F.FX_RATE: (
        "exchange rate", "fx rate", "rate", "conversion rate", "roe", "rate of exchange",
        "tipo de cambio", "taux de change", "wechselkurs",
    ),
    F.FX_RATE_DATE: ("rate date", "fx date", "exchange rate date", "fx rate date"),
    F.REALISED_AMOUNT: (
        "realised amount", "realized amount", "amount realised", "amount realized",
        "realised value", "realized value", "amount received", "received amount", "amount",
    ),
    F.REALISED_ON: (
        "realised on", "realized on", "realisation date", "realization date",
        "date of realisation", "payment date", "received on", "value date",
    ),
    F.PAYMENT_REFERENCE: (
        "payment reference", "payment ref", "bank reference", "utr", "swift reference",
        "transaction reference", "remittance reference",
    ),
    F.REALISATION_STAGE: (
        "realisation stage", "realization stage", "stage", "status", "realisation status",
        "realization status", "ebrc status", "brc status",
    ),
    F.STAGE_REFERENCE: (
        "stage reference", "fira number", "fira no", "irm number", "irm no", "advice number",
        "ebrc number", "ebrc no", "brc number",
    ),
    F.STAGE_DATE: ("stage date", "fira date", "irm date", "advice date", "ebrc date"),
    F.DECLARATION_NUMBER: (
        "export declaration number", "declaration number", "shipping bill number",
        "shipping bill no", "sb number", "sb no", "shipping bill", "declaration no",
        "customs declaration", "export declaration",
    ),
    F.DECLARATION_DATE: (
        "export declaration date", "declaration date", "shipping bill date", "sb date",
    ),
    F.LC_NUMBER: (
        "lc number", "lc no", "l c number", "l c no", "letter of credit number",
        "letter of credit", "credit number", "documentary credit number", "lc", "dc number",
    ),
    F.APPLICANT: ("applicant", "lc applicant", "opener", "ordering customer"),
    F.ISSUING_BANK: ("issuing bank", "opening bank", "lc bank", "issuer"),
    F.LC_AMOUNT: ("lc amount", "lc value", "credit amount", "32b"),
    F.TOLERANCE_PLUS: (
        "tolerance plus", "plus tolerance", "tolerance", "tolerance plus pct", "39a",
    ),
    F.TOLERANCE_MINUS: ("tolerance minus", "minus tolerance", "tolerance minus pct"),
    F.ISSUE_DATE: ("issue date", "date of issue", "issued on", "lc date", "opening date", "31c"),
    F.EXPIRY_DATE: ("expiry date", "expiry", "date of expiry", "expires", "valid until", "31d"),
    F.EXPIRY_PLACE: ("expiry place", "place of expiry"),
    F.PRESENTATION_DAYS: ("presentation days", "presentation period", "days for presentation"),
    F.PARTIAL_SHIPMENTS: ("partial shipments", "partial shipment", "part shipments", "43p"),
    F.DRAWN_AMOUNT: (
        "drawn amount", "drawn", "utilised", "utilized", "utilised amount", "utilized amount",
        "amount drawn", "availed",
    ),
    F.SETTLED_AMOUNT: ("settled amount", "settled", "paid by bank", "amount settled"),
    F.LC_STATUS: ("lc status", "status"),
}  # fmt: skip

# Headers that could mean several fields; the person must choose (BUILD_PROMPT §13 example).
AMBIGUOUS: dict[ImportKind, dict[str, tuple[ImportField, ...]]] = {
    ImportKind.PARTIES: {
        "notify": (F.LEGAL_NAME, F.CONTACT_NAME, F.EMAIL),
        "notify party": (F.LEGAL_NAME, F.CONTACT_NAME, F.EMAIL),
        "contact": (F.CONTACT_NAME, F.PHONE, F.EMAIL),
        "contact details": (F.CONTACT_NAME, F.PHONE, F.EMAIL),
        "ref": (F.TAX_ID, F.NOTES),
        "reference": (F.TAX_ID, F.NOTES),
        "number": (F.TAX_ID, F.PHONE),
        "no": (F.TAX_ID, F.PHONE),
        "id": (F.TAX_ID, F.NOTES),
        "details": (F.NOTES, F.ADDRESS_LINE1),
    },
    ImportKind.PRODUCTS: {
        "ref": (F.SKU, F.DESCRIPTION),
        "number": (F.SKU, F.HS_CODE),
        "no": (F.SKU, F.HS_CODE),
        "id": (F.SKU,),
    },
    ImportKind.CONTACTS: {
        "ref": (F.TAX_ID, F.NOTES),
        "reference": (F.TAX_ID, F.NOTES),
        "number": (F.PHONE, F.TAX_ID),
        "no": (F.PHONE, F.TAX_ID),
        "id": (F.TAX_ID, F.NOTES),
    },
    ImportKind.PRICE_LISTS: {
        "name": (F.PRICE_LIST_NAME, F.SKU),
        "date": (F.VALID_FROM, F.VALID_TO),
    },
    ImportKind.OPEN_ORDERS: {
        "number": (F.ORDER_NUMBER, F.CUSTOMER_PO_NUMBER, F.PI_NUMBER),
        "no": (F.ORDER_NUMBER, F.CUSTOMER_PO_NUMBER, F.PI_NUMBER),
        "ref": (F.ORDER_NUMBER, F.CUSTOMER_PO_NUMBER),
        "reference": (F.ORDER_NUMBER, F.CUSTOMER_PO_NUMBER),
        "date": (F.CUSTOMER_PO_DATE, F.PI_DATE, F.LATEST_SHIP_DATE),
    },
    ImportKind.OPEN_SHIPMENTS: {
        "number": (F.SHIPMENT_NUMBER, F.ORDER_NUMBER, F.BL_NUMBER),
        "no": (F.SHIPMENT_NUMBER, F.ORDER_NUMBER, F.BL_NUMBER),
        "ref": (F.SHIPMENT_NUMBER, F.ORDER_NUMBER),
        "reference": (F.SHIPMENT_NUMBER, F.ORDER_NUMBER),
        "date": (F.ETD, F.ETA),
        "port": (F.POL, F.POD),
        "country": (F.DESTINATION_COUNTRY, F.ORIGIN_COUNTRY),
    },
    ImportKind.OPEN_INVOICES: {
        "number": (F.INVOICE_NUMBER, F.ORDER_NUMBER, F.SHIPMENT_NUMBER),
        "no": (F.INVOICE_NUMBER, F.ORDER_NUMBER, F.SHIPMENT_NUMBER),
        "ref": (F.INVOICE_NUMBER, F.CUSTOMER_PO_NUMBER),
        "reference": (F.CUSTOMER_PO_NUMBER, F.INVOICE_NUMBER),
        "amount": (F.INVOICE_AMOUNT, F.OUTSTANDING_AMOUNT),
        "date": (F.INVOICE_DATE, F.DUE_DATE, F.FX_RATE_DATE),
    },
    ImportKind.OPEN_REALISATIONS: {
        "number": (F.INVOICE_NUMBER, F.DECLARATION_NUMBER, F.STAGE_REFERENCE),
        "no": (F.INVOICE_NUMBER, F.DECLARATION_NUMBER, F.STAGE_REFERENCE),
        "ref": (F.PAYMENT_REFERENCE, F.STAGE_REFERENCE),
        "reference": (F.PAYMENT_REFERENCE, F.STAGE_REFERENCE),
        "date": (F.REALISED_ON, F.STAGE_DATE, F.DECLARATION_DATE),
    },
    ImportKind.OPEN_LCS: {
        "amount": (F.LC_AMOUNT, F.DRAWN_AMOUNT, F.SETTLED_AMOUNT),
        "date": (F.ISSUE_DATE, F.EXPIRY_DATE, F.LATEST_SHIP_DATE),
        "number": (F.LC_NUMBER, F.ORDER_NUMBER, F.SHIPMENT_NUMBER),
        "no": (F.LC_NUMBER, F.ORDER_NUMBER, F.SHIPMENT_NUMBER),
    },
}

# Generic headers that mean one field in one kind, matched only as the whole header ("Contact
# Email" must still be the email): in a contacts sheet "Name" and "Contact" are the person.
EXACT_ONLY: dict[ImportKind, dict[str, ImportField]] = {
    ImportKind.PARTIES: {},
    ImportKind.PRODUCTS: {},
    ImportKind.CONTACTS: {
        "name": F.CONTACT_NAME,
        "full name": F.CONTACT_NAME,
        "person name": F.CONTACT_NAME,
        "contact": F.CONTACT_NAME,
        "nombre": F.CONTACT_NAME,
        "nom": F.CONTACT_NAME,
        "nome": F.CONTACT_NAME,
        "姓名": F.CONTACT_NAME,
        "नाम": F.CONTACT_NAME,
        "الاسم": F.CONTACT_NAME,
    },
    ImportKind.PRICE_LISTS: {},
    ImportKind.OPEN_ORDERS: {},
    ImportKind.OPEN_SHIPMENTS: {},
    ImportKind.OPEN_INVOICES: {},
    ImportKind.OPEN_REALISATIONS: {},
    ImportKind.OPEN_LCS: {},
}

EXACT_CONFIDENCE = 0.97
CONTAINS_CONFIDENCE = 0.85
VALUES_CONFIDENCE = 0.8
AI_TRUST_THRESHOLD = 0.9  # an AI answer this strong may resolve a deterministic ambiguity
AI_AMBIGUOUS_BELOW = 0.6
SEND_TO_AI_BELOW = 0.8


def normalize_header(header: str) -> str:
    text = unicodedata.normalize("NFKD", header)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = text.replace("ß", "ss")
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE).replace("_", " ")
    return " ".join(text.split())


def _norm_synonyms() -> dict[ImportField, tuple[str, ...]]:
    return {f: tuple(normalize_header(s) for s in syns) for f, syns in SYNONYMS.items()}


_NORMALIZED = _norm_synonyms()


@dataclass(frozen=True, slots=True)
class Proposal:
    column: int
    header: str
    field: ImportField | None
    confidence: float
    source: MappingSource
    ambiguous: bool = False
    alternatives: tuple[ImportField, ...] = ()
    examples: tuple[str, ...] = ()
    note: str | None = None
    model: str | None = None
    prompt_version: str | None = None

    @property
    def mapped(self) -> bool:
        return self.field is not None and self.field is not F.IGNORE and not self.ambiguous

    @property
    def needs_ai(self) -> bool:
        return self.field is None or self.ambiguous or self.confidence < SEND_TO_AI_BELOW


def _contains(header_tokens: Sequence[str], header: str, synonym: str) -> bool:
    """Whole-token containment for Latin text; substring for scripts without spaces (CJK)."""
    if not synonym:
        return False
    if re.search(r"[一-鿿]", synonym):
        return synonym in header
    syn_tokens = synonym.split()
    n = len(syn_tokens)
    return any(
        list(header_tokens[i : i + n]) == syn_tokens for i in range(len(header_tokens) - n + 1)
    )


def match_header(header: str, kind: ImportKind) -> Proposal:
    norm = normalize_header(header)
    allowed = fields_for(kind)
    only = EXACT_ONLY[kind].get(norm)
    if only is not None:
        return Proposal(-1, header, only, EXACT_CONFIDENCE, "synonym")
    ambiguous = AMBIGUOUS[kind].get(norm)
    if ambiguous is not None:
        return Proposal(
            column=-1,
            header=header,
            field=ambiguous[0],
            confidence=0.4,
            source="synonym",
            ambiguous=True,
            alternatives=ambiguous,
        )
    exact = [f for f in allowed if norm in _NORMALIZED.get(f, ())]
    if len(exact) == 1:
        return Proposal(-1, header, exact[0], EXACT_CONFIDENCE, "synonym")
    if len(exact) > 1:
        return Proposal(-1, header, exact[0], 0.5, "synonym", True, tuple(exact))
    tokens = norm.split()
    best: list[tuple[int, ImportField]] = []
    for f in allowed:
        for syn in _NORMALIZED.get(f, ()):
            if _contains(tokens, norm, syn):
                best.append((len(syn), f))
    if not best:
        return Proposal(-1, header, None, 0.0, "none")
    best.sort(key=lambda x: -x[0])
    top_len = best[0][0]
    top = list(dict.fromkeys(f for n, f in best if n == top_len))
    if len(top) == 1:
        return Proposal(-1, header, top[0], CONTAINS_CONFIDENCE, "synonym")
    return Proposal(-1, header, top[0], 0.5, "synonym", True, tuple(top))


# ---------------------------------------------------------------- values

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_URL = re.compile(r"^(?:https?://|www\.)\S+$", re.IGNORECASE)
_PHONE = re.compile(r"^\+?[\d\s\-().]{7,20}$")
_HS = re.compile(r"^\d{4}(?:\.?\d{2}){1,4}$")
_CURRENCIES = frozenset(
    [
        "USD",
        "EUR",
        "INR",
        "AED",
        "GBP",
        "JPY",
        "CNY",
        "SAR",
        "QAR",
        "KWD",
        "OMR",
        "BHD",
        "SGD",
        "HKD",
        "AUD",
        "CAD",
        "CHF",
        "ZAR",
        "KES",
        "NGN",
        "EGP",
        "MAD",
        "BRL",
        "MXN",
        "KRW",
        "VND",
        "IDR",
        "THB",
        "BDT",
        "TRY",
        "RUB",
        "PKR",
        "LKR",
    ]
)


def sniff_values(values: Sequence[str], kind: ImportKind) -> ImportField | None:
    sample = [v.strip() for v in values if v and v.strip()][:30]
    if len(sample) < 2:
        return None

    def share(pred: re.Pattern[str] | frozenset[str]) -> float:
        if isinstance(pred, frozenset):
            return sum(1 for v in sample if v.upper() in pred) / len(sample)
        return sum(1 for v in sample if pred.match(v)) / len(sample)

    allowed = fields_for(kind)
    checks: list[tuple[ImportField, re.Pattern[str] | frozenset[str]]] = [
        (F.EMAIL, _EMAIL),
        (F.WEBSITE, _URL),
        (F.DEFAULT_CURRENCY, _CURRENCIES),
        (F.CURRENCY, _CURRENCIES),
        (F.HS_CODE, _HS),
        (F.PHONE, _PHONE),
    ]
    for target, pred in checks:
        if target in allowed and share(pred) >= 0.8:
            if target is F.PHONE and not all(sum(c.isdigit() for c in v) >= 7 for v in sample):
                continue
            return target
    return None


# ---------------------------------------------------------------- proposal


def deterministic_proposal(
    headers: Sequence[str], samples: Mapping[int, Sequence[str]], kind: ImportKind
) -> list[Proposal]:
    out: list[Proposal] = []
    for index, header in enumerate(headers):
        values = list(samples.get(index, ()))
        p = replace(match_header(header, kind), column=index, examples=tuple(values[:3]))
        sniffed = sniff_values(values, kind)
        if p.field is None and sniffed is not None:
            p = replace(p, field=sniffed, confidence=VALUES_CONFIDENCE, source="values")
        elif p.ambiguous and sniffed is not None and sniffed in p.alternatives:
            # The values settle it ("Contact" holding only email addresses).
            p = replace(
                p, field=sniffed, confidence=VALUES_CONFIDENCE, ambiguous=False, source="values"
            )
        out.append(p)
    return out


@dataclass(frozen=True, slots=True)
class AISuggestion:
    column: int
    field: ImportField
    confidence: float
    ambiguous: bool
    alternatives: tuple[ImportField, ...] = ()
    reason: str = ""


def merge_ai(
    proposals: Sequence[Proposal],
    suggestions: Sequence[AISuggestion],
    kind: ImportKind,
    *,
    model: str | None,
    prompt_version: str | None,
) -> list[Proposal]:
    allowed = fields_for(kind) | {F.IGNORE}
    by_column = {s.column: s for s in suggestions}
    merged: list[Proposal] = []
    for p in proposals:
        s = by_column.get(p.column)
        if s is None or not p.needs_ai or s.field not in allowed:
            merged.append(p)
            continue
        alternatives = tuple(a for a in s.alternatives if a in allowed and a is not s.field)
        ai_ambiguous = s.ambiguous or s.confidence < AI_AMBIGUOUS_BELOW
        if p.ambiguous:
            settled = (
                not ai_ambiguous
                and s.confidence >= AI_TRUST_THRESHOLD
                and s.field in p.alternatives
            )
            merged.append(
                replace(
                    p,
                    field=s.field if settled or p.field is None else p.field,
                    confidence=s.confidence if settled else min(p.confidence, s.confidence),
                    ambiguous=not settled,
                    alternatives=tuple(dict.fromkeys((*p.alternatives, *alternatives))),
                    source="ai" if settled else p.source,
                    note=s.reason[:200] or None,
                    model=model,
                    prompt_version=prompt_version,
                )
            )
            continue
        merged.append(
            replace(
                p,
                field=s.field,
                confidence=s.confidence,
                ambiguous=ai_ambiguous,
                alternatives=alternatives,
                source="ai",
                note=s.reason[:200] or None,
                model=model,
                prompt_version=prompt_version,
            )
        )
    return resolve_conflicts(merged)


def resolve_conflicts(proposals: Sequence[Proposal]) -> list[Proposal]:
    """One column per field: the most confident keeps it, the others are flagged ambiguous."""
    winner: dict[ImportField, Proposal] = {}
    for p in proposals:
        if p.field is None or p.field is F.IGNORE or p.ambiguous:
            continue
        current = winner.get(p.field)
        if current is None or p.confidence > current.confidence:
            winner[p.field] = p
    out: list[Proposal] = []
    for p in proposals:
        if (
            p.field is not None
            and p.field is not F.IGNORE
            and not p.ambiguous
            and winner[p.field].column != p.column
        ):
            p = replace(
                p,
                ambiguous=True,
                alternatives=(p.field,),
                note=f"Another column also looks like {p.field.value}.",
            )
        out.append(p)
    return out


# --- #316 leads: marketplace lead exports ("Sender Name", "Query ID", "Requirement"...).
SYNONYMS.update(
    {
        F.MESSAGE: (
            "message",
            "requirement",
            "requirement details",
            "enquiry",
            "inquiry",
            "query",
            "query message",
            "buyer message",
            "enquiry details",
            "inquiry details",
            "mensaje",
            "nachricht",
            "संदेश",
            "الرسالة",
            "留言",
        ),
        F.LEAD_REFERENCE: (
            "lead reference",
            "lead id",
            "lead no",
            "lead number",
            "enquiry id",
            "inquiry id",
            "query id",
            "unique query id",
            "enquiry no",
            "inquiry no",
        ),
        F.LEAD_SOURCE: ("lead source", "source", "channel", "marketplace", "portal"),
    }
)
_NORMALIZED.update(
    {
        f: tuple(normalize_header(s) for s in SYNONYMS[f])
        for f in (F.MESSAGE, F.LEAD_REFERENCE, F.LEAD_SOURCE)
    }
)
EXACT_ONLY[ImportKind.LEADS] = {
    "name": F.CONTACT_NAME,
    "full name": F.CONTACT_NAME,
    "sender name": F.CONTACT_NAME,
    "buyer name": F.CONTACT_NAME,
    "sender company": F.LEGAL_NAME,
    "sender email": F.EMAIL,
    "sender mobile": F.PHONE,
    "product": F.NAME,
    "query product name": F.NAME,
}
AMBIGUOUS[ImportKind.LEADS] = {}
