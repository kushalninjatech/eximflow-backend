"""The "Draft with AI" kinds (ADR 0456 "Draft with AI"; #94, extended by #96 and #97).

A kind names the form the draft fills and splits its paths in two:

- **read paths**: what the model may read from the source, as strings with a verbatim quote. The
  per-call output schema is narrowed to exactly these (`narrow_choices`), so the model cannot
  name a price, an id or a bank field at all (#697: `credit_note` and `price_list` alone read
  amounts, `ReadField.amount`, under the guard of `checks.check_amounts`);
- **form paths**: what the editor receives. Most are read paths as they are; the rest are filled
  by code from records (`customer_id`, `product_id`, `unit_price` …), never from the model.

List paths are written with `*` (`lines.*.quantity`) and enumerated up to the kind's limit.
A `generated` kind (`message`, #604) has paths the model **writes** from the source rather than
reads; code still checks each one's quotes and the facts it states (`checks.check_generated`).
Pure: no database, no router.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, Field

from app.core import copy
from app.core.permissions import Permission
from app.schemas.auth import TenantUpdate
from app.schemas.common import StrictModel
from app.schemas.company import RegistrationCreate
from app.schemas.letter_of_credit import LCCreate
from app.schemas.messaging import MessageCreate
from app.schemas.orders import PurchaseOrderCreate, QuotationCreate, SalesOrderCreate
from app.schemas.party import ContactCreate, PartyCreate
from app.schemas.payments import InvoiceNoteCreate
from app.schemas.price_list import PriceListCreate, PriceListLineWrite
from app.schemas.product import DGInfoWrite, ProductCreate
from app.schemas.sales import CostSheetLineIn, LongNote, ResponseLineIn
from app.schemas.shipment import BookingCreate
from app.schemas.shipment_execution import PackingListWrite, PartyDocumentRequirementCreate


class DraftKind(StrEnum):
    QUOTATION = "quotation"
    PARTY = "party"
    CONTACT = "contact"
    MESSAGE = "message"
    SALES_ORDER = "sales_order"
    PURCHASE_ORDER = "purchase_order"
    PRODUCT = "product"
    LC_APPLICATION = "lc_application"  # --- #200
    REGISTRATION = "registration"
    COMPANY_PROFILE = "company_profile"
    SHIPMENT_BOOKING = "shipment_booking"  # --- #694
    PACKING_LIST = "packing_list"
    PRODUCT_DG = "product_dg"  # --- #695
    PARTY_DOCUMENT_REQUIREMENTS = "party_document_requirements"
    CREDIT_NOTE = "credit_note"  # --- #697
    PRICE_LIST = "price_list"
    COST_SHEET = "cost_sheet"  # --- #878
    COUNTER_OFFER = "counter_offer"


class Parser(StrEnum):
    """How code turns the model's string into the form's value (`checks.parse_value`)."""

    TEXT = "text"
    DECIMAL = "decimal"
    DATE = "date"
    CURRENCY = "currency"
    COUNTRY = "country"
    UPPER = "upper"
    EMAIL = "email"
    PHONE = "phone"
    DOMAIN = "domain"
    URL = "url"
    MULTILINE = "multiline"  # keeps line breaks (a message text)
    # #694: a date and time as written; code reads it in the port's time zone (`local_time`).
    LOCAL_DATETIME = "local_datetime"
    LOWER = "lower"  # #697: collapsed whitespace, lower-cased (a credit note's kind)


class Resolver(StrEnum):
    """Form values code fills from records (the service runs them)."""

    QUOTATION_PARTIES = "quotation_parties"  # customer_id / requirement_id
    CATALOGUE = "catalogue"  # lines.N.product -> product_id + description
    PRICE_LIST = "price_list"  # lines.N.unit_price / price_source / price_source_ref
    TAX_IDS = "tax_ids"  # tax_ids.N checked by the country pack
    # --- #96 orders
    ORDER_PARTIES = "order_parties"  # customer_id / supplier_id / sales_order_id, quotation terms
    QUOTED_PRICE = "quoted_price"  # sales order lines.N.unit_price: quotation line, else list
    COST_PRICE = "cost_price"  # purchase order lines.N.unit_price: the sales order's unit_cost
    # --- #97 product
    HS_CODES = "hs_codes"  # hs_code / hs_country from `hs_suggest`, each code checked by the pack
    # --- #200 lc_application: role, PO, supplier, amount, currency, parties and goods from the
    # import purchase order (ADR 0397), never from the source.
    IMPORT_PO = "import_po"
    # --- #693 registration and company profile
    REGISTRATION = "registration"  # type_code / number checked by the country pack, document_id
    NO_BANK_DETAILS = "no_bank_details"  # a profile text that holds bank details is not offered
    # --- #694 shipment_booking and packing_list
    BOOKING_PARTIES = "booking_parties"  # carrier_id / forwarder_id: the person's or the booking's
    PORT_TIMES = "port_times"  # cut-offs, ETD (loading port zone) and ETA (discharge) to UTC
    SHIPMENT_LINES = "shipment_lines"  # packages.N.shipment_line_id from `line_ref`
    PACKING_ROWS = "packing_rows"  # gross below net, package ranges: both values invalid
    # --- #695 product_dg and party_document_requirements
    DG = "dg"  # UN number, class, PG parsed and checked against the DG list; °F converted
    DOC_TYPE = "doc_type"  # document_type_code from the catalogue; legalisation and counts
    # --- #878 cost_sheet and counter_offer: lines.N -> the quotation's own line id
    QUOTATION_LINE = "quotation_line"


@dataclass(frozen=True, slots=True)
class ReadField:
    pattern: str  # "currency", "lines.*.quantity"
    label: str  # key in copy.AI_DRAFT_FIELDS
    parser: Parser = Parser.TEXT
    # The form path the value lands on when it differs (`lines.*.product` -> description).
    form: str | None = None
    hint: str = ""  # what the path means, for the prompt
    # #697: the value is an amount read from the source (`checks.check_amounts` guards it).
    amount: bool = False


@dataclass(frozen=True, slots=True)
class KindSpec:
    kind: DraftKind
    label: str  # key in copy.AI_DRAFTS
    create_schema: type[BaseModel]
    read_fields: tuple[ReadField, ...]
    # Form paths (with `*`) and their label keys, in form order.
    form_fields: tuple[tuple[str, str], ...]
    # #879: the permission of the route that saves the kind's form (its manual twin); drafting
    # the kind needs it (`AIDraftService.create`, `kinds(permissions)`). No default.
    permission: Permission
    list_limits: Mapping[str, int] = field(default_factory=dict)
    resolvers: tuple[Resolver, ...] = ()
    # The values are written by the model (a message), not read from the source (#604).
    generated: bool = False

    def read_paths(self) -> list[str]:
        out: list[str] = []
        for f in self.read_fields:
            out.extend(expand(f.pattern, self.list_limits))
        return out

    def amount_patterns(self) -> frozenset[str]:
        """The read patterns whose values are amounts from the source (#697)."""
        return frozenset(f.pattern for f in self.read_fields if f.amount)

    def read_field(self, path: str) -> ReadField | None:
        pattern = generic(path)
        return next((f for f in self.read_fields if f.pattern == pattern), None)

    def form_path(self, read_path: str) -> str:
        """The form path a read path fills (same index)."""
        f = self.read_field(read_path)
        if f is None or f.form is None:
            return read_path
        return _with_indices(f.form, _indices(read_path))

    def form_label(self, path: str) -> str:
        pattern = generic(path)
        key = next((k for p, k in self.form_fields if p == pattern), None)
        if key is None:
            f = self.read_field(path)
            key = f.label if f else pattern.rsplit(".", 1)[-1]
        return copy.AI_DRAFT_FIELDS.get(key, key)


_INDEX = re.compile(r"(?<=\.)\d+(?=\.|$)")


def generic(path: str) -> str:
    """`lines.3.quantity` -> `lines.*.quantity`."""
    return _INDEX.sub("*", path)


def _indices(path: str) -> list[str]:
    return _INDEX.findall(path)


def _with_indices(pattern: str, indices: list[str]) -> str:
    it = iter(indices)
    return ".".join(next(it, "0") if part == "*" else part for part in pattern.split("."))


def expand(pattern: str, limits: Mapping[str, int]) -> list[str]:
    """Every concrete path of a pattern (`lines.*.unit` -> `lines.0.unit` … `lines.19.unit`)."""
    if "*" not in pattern:
        return [pattern]
    head, _, rest = pattern.partition(".*")
    out = []
    for n in range(limits.get(head, 0)):
        out.append(f"{head}.{n}{rest}")
    return out


MAX_QUOTATION_LINES = 20
MAX_TAX_IDS = 5
MAX_EMAIL_DOMAINS = 5

QUOTATION = KindSpec(
    kind=DraftKind.QUOTATION,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_quotation",
    create_schema=QuotationCreate,
    read_fields=(
        ReadField("currency", "currency", Parser.CURRENCY, hint="the currency asked for"),
        ReadField("incoterm", "incoterm", Parser.UPPER, hint="the Incoterms 2020 code"),
        ReadField("incoterm_place", "incoterm_place", hint="the named place of the Incoterm"),
        ReadField("valid_until", "valid_until", Parser.DATE, hint="until when the offer is wanted"),
        ReadField("payment_terms", "payment_terms", hint="the payment terms asked for"),
        ReadField(
            "lines.*.product",
            "description",
            form="lines.*.description",
            hint="the product as the buyer names it (name, grade, SKU)",
        ),
        ReadField("lines.*.quantity", "quantity", Parser.DECIMAL, hint="the quantity, a number"),
        ReadField("lines.*.unit", "unit", Parser.UPPER, hint="the unit code of the quantity"),
        ReadField("lines.*.packing", "packing", hint="the packing asked for"),
    ),
    form_fields=(
        ("customer_id", "customer_id"),
        ("requirement_id", "requirement_id"),
        ("currency", "currency"),
        ("incoterm", "incoterm"),
        ("incoterm_place", "incoterm_place"),
        ("valid_until", "valid_until"),
        ("payment_terms", "payment_terms"),
        ("lines.*.product_id", "product_id"),
        ("lines.*.description", "description"),
        ("lines.*.quantity", "quantity"),
        ("lines.*.unit", "unit"),
        ("lines.*.packing", "packing"),
        ("lines.*.unit_price", "unit_price"),
        ("lines.*.price_source", "price_source"),
        ("lines.*.price_source_ref", "price_source_ref"),
    ),
    list_limits={"lines": MAX_QUOTATION_LINES},
    resolvers=(Resolver.QUOTATION_PARTIES, Resolver.CATALOGUE, Resolver.PRICE_LIST),
)

PARTY = KindSpec(
    kind=DraftKind.PARTY,
    permission=Permission.MASTER_WRITE,  # --- #879
    label="kind_party",
    create_schema=PartyCreate,
    read_fields=(
        ReadField("legal_name", "legal_name", hint="the registered company name"),
        ReadField("display_name", "display_name", hint="a shorter trading name"),
        ReadField("country", "country", Parser.COUNTRY, hint="ISO 3166 two-letter country code"),
        ReadField("website", "website", Parser.URL, hint="the company website"),
        ReadField("tax_ids.*.type", "tax_id_type", Parser.UPPER, hint="tax id type, e.g. VAT"),
        ReadField("tax_ids.*.value", "tax_id_value", hint="the tax id as printed"),
        ReadField("email_domains.*", "email_domain", Parser.DOMAIN, hint="an email domain"),
    ),
    form_fields=(
        ("legal_name", "legal_name"),
        ("display_name", "display_name"),
        ("country", "country"),
        ("website", "website"),
        ("tax_ids.*.type", "tax_id_type"),
        ("tax_ids.*.value", "tax_id_value"),
        ("email_domains.*", "email_domain"),
    ),
    list_limits={"tax_ids": MAX_TAX_IDS, "email_domains": MAX_EMAIL_DOMAINS},
    resolvers=(Resolver.TAX_IDS,),
)

CONTACT = KindSpec(
    kind=DraftKind.CONTACT,
    permission=Permission.MASTER_WRITE,  # --- #879
    label="kind_contact",
    create_schema=ContactCreate,
    read_fields=(
        ReadField("name", "name", hint="the person's full name"),
        ReadField("title", "title", hint="the person's job title"),
        ReadField("email", "email", Parser.EMAIL, hint="the person's email address"),
        ReadField("phone", "phone", Parser.PHONE, hint="phone number with country code"),
        ReadField("whatsapp", "whatsapp", Parser.PHONE, hint="WhatsApp number with country code"),
    ),
    form_fields=(
        ("name", "name"),
        ("title", "title"),
        ("email", "email"),
        ("phone", "phone"),
        ("whatsapp", "whatsapp"),
    ),
)

MESSAGE = KindSpec(
    kind=DraftKind.MESSAGE,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_message",
    create_schema=MessageCreate,
    read_fields=(
        ReadField("subject", "subject", hint="the email subject line"),
        ReadField("body", "body", Parser.MULTILINE, hint="the message text"),
    ),
    form_fields=(("subject", "subject"), ("body", "body")),
    generated=True,
)

# --- #96 sales_order and purchase_order
MAX_ORDER_LINES = 20

_ORDER_LINES = (
    ReadField(
        "lines.*.product",
        "description",
        form="lines.*.description",
        hint="the product as the document names it (name, grade, SKU)",
    ),
    ReadField("lines.*.quantity", "quantity", Parser.DECIMAL, hint="the quantity, a number"),
    ReadField("lines.*.unit", "unit", Parser.UPPER, hint="the unit code of the quantity"),
    ReadField("lines.*.packing", "packing", hint="the packing stated"),
)
_ORDER_LINE_FORM = (
    ("lines.*.product_id", "product_id"),
    ("lines.*.description", "description"),
    ("lines.*.quantity", "quantity"),
    ("lines.*.unit", "unit"),
    ("lines.*.packing", "packing"),
    ("lines.*.unit_price", "unit_price"),
)

SALES_ORDER = KindSpec(
    kind=DraftKind.SALES_ORDER,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_sales_order",
    create_schema=SalesOrderCreate,
    read_fields=(
        ReadField(
            "customer_po_number", "customer_po_number", hint="the buyer's purchase order number"
        ),
        ReadField(
            "customer_po_date", "customer_po_date", Parser.DATE, hint="the date of the buyer's PO"
        ),
        ReadField(
            "latest_ship_date",
            "latest_ship_date",
            Parser.DATE,
            hint="the latest shipment date the buyer asks for",
        ),
        ReadField("currency", "currency", Parser.CURRENCY, hint="the currency of the order"),
        ReadField("incoterm", "incoterm", Parser.UPPER, hint="the Incoterms 2020 code"),
        ReadField("incoterm_place", "incoterm_place", hint="the named place of the Incoterm"),
        ReadField("payment_terms", "payment_terms", hint="the payment terms stated"),
        *_ORDER_LINES,
    ),
    form_fields=(
        ("customer_id", "customer_id"),
        ("customer_po_number", "customer_po_number"),
        ("customer_po_date", "customer_po_date"),
        ("latest_ship_date", "latest_ship_date"),
        ("currency", "currency"),
        ("incoterm", "incoterm"),
        ("incoterm_place", "incoterm_place"),
        ("payment_terms", "payment_terms"),
        *_ORDER_LINE_FORM,
    ),
    list_limits={"lines": MAX_ORDER_LINES},
    resolvers=(Resolver.ORDER_PARTIES, Resolver.CATALOGUE, Resolver.QUOTED_PRICE),
)

PURCHASE_ORDER = KindSpec(
    kind=DraftKind.PURCHASE_ORDER,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_purchase_order",
    create_schema=PurchaseOrderCreate,
    read_fields=(
        ReadField("order_date", "order_date", Parser.DATE, hint="the date of the order"),
        ReadField(
            "cargo_ready_date",
            "cargo_ready_date",
            Parser.DATE,
            hint="when the supplier says the cargo is ready",
        ),
        ReadField("currency", "currency", Parser.CURRENCY, hint="the currency of the offer"),
        ReadField("incoterm", "incoterm", Parser.UPPER, hint="the Incoterms 2020 code"),
        ReadField("incoterm_place", "incoterm_place", hint="the named place of the Incoterm"),
        ReadField("payment_terms", "payment_terms", hint="the payment terms stated"),
        *_ORDER_LINES,
    ),
    form_fields=(
        ("supplier_id", "supplier_id"),
        ("sales_order_id", "sales_order_id"),
        ("order_date", "order_date"),
        ("cargo_ready_date", "cargo_ready_date"),
        ("currency", "currency"),
        ("incoterm", "incoterm"),
        ("incoterm_place", "incoterm_place"),
        ("payment_terms", "payment_terms"),
        *_ORDER_LINE_FORM,
    ),
    list_limits={"lines": MAX_ORDER_LINES},
    resolvers=(Resolver.ORDER_PARTIES, Resolver.CATALOGUE, Resolver.COST_PRICE),
)

# --- #97 product
PRODUCT = KindSpec(
    kind=DraftKind.PRODUCT,
    permission=Permission.MASTER_WRITE,  # --- #879
    label="kind_product",
    create_schema=ProductCreate,
    read_fields=(
        ReadField("name", "name", hint="the product's trade name"),
        ReadField("sku", "sku", Parser.UPPER, hint="the product code or article number"),
        ReadField("description", "description", hint="a short description of the product"),
        ReadField("unit", "unit", Parser.UPPER, hint="the unit the product is sold in"),
        ReadField(
            "origin_country", "origin_country", Parser.COUNTRY, hint="ISO 3166 two-letter code"
        ),
        ReadField("default_packing", "default_packing", hint="the usual packing"),
        ReadField("technical_name", "technical_name", hint="the chemical or technical name"),
        ReadField("cas_number", "cas_number", hint="the CAS registry number, as printed"),
        ReadField("grade", "grade", hint="the grade or quality, e.g. food grade"),
        ReadField(
            "customs_description", "customs_description", hint="the wording for customs documents"
        ),
        ReadField(
            "net_weight_per_unit",
            "net_weight_per_unit",
            Parser.DECIMAL,
            hint="net weight, a number",
        ),
        ReadField("weight_unit", "weight_unit", Parser.UPPER, hint="the unit of the net weight"),
    ),
    # `hs_code` and `hs_country` are not read paths: `hs_suggest` and the country pack fill them.
    form_fields=(
        ("name", "name"),
        ("sku", "sku"),
        ("description", "description"),
        ("unit", "unit"),
        ("origin_country", "origin_country"),
        ("default_packing", "default_packing"),
        ("technical_name", "technical_name"),
        ("cas_number", "cas_number"),
        ("grade", "grade"),
        ("customs_description", "customs_description"),
        ("net_weight_per_unit", "net_weight_per_unit"),
        ("weight_unit", "weight_unit"),
        ("hs_code", "hs_code"),
        ("hs_country", "hs_country"),
    ),
    resolvers=(Resolver.HS_CODES,),
)

# --- #693 registration and company_profile
REGISTRATION = KindSpec(
    kind=DraftKind.REGISTRATION,
    permission=Permission.SETTINGS_MANAGE,  # --- #879
    label="kind_registration",
    create_schema=RegistrationCreate,
    read_fields=(
        ReadField(
            "type_code",
            "type_code",
            Parser.UPPER,
            hint="the registration's code as the country's pack names it, e.g. IEC, GSTIN, EORI",
        ),
        ReadField("number", "number", hint="the registration number as printed"),
        ReadField("country", "country", Parser.COUNTRY, hint="ISO 3166 two-letter country code"),
        ReadField("issuer", "issuer", hint="the authority that issued the registration"),
        ReadField("valid_from", "valid_from", Parser.DATE, hint="the date it is valid from"),
        ReadField("valid_to", "valid_to", Parser.DATE, hint="the date it is valid until"),
    ),
    # `document_id` is the source document: code fills it. `entity_id`, `location_id` and
    # `print_on_documents` are never offered.
    form_fields=(
        ("type_code", "type_code"),
        ("number", "number"),
        ("country", "country"),
        ("issuer", "issuer"),
        ("valid_from", "valid_from"),
        ("valid_to", "valid_to"),
        ("document_id", "document_id"),
    ),
    resolvers=(Resolver.REGISTRATION,),
)

_PROFILE_READ = (
    ("legal_name", "legal_name", Parser.TEXT, "the registered company name"),
    ("trade_name", "trade_name", Parser.TEXT, "the trading name, if different"),
    ("registered_address.line1", "address_line1", Parser.TEXT, "street and number"),
    ("registered_address.line2", "address_line2", Parser.TEXT, "building, area or landmark"),
    ("registered_address.city", "address_city", Parser.TEXT, "the city or town"),
    ("registered_address.region", "address_region", Parser.TEXT, "the state or region"),
    ("registered_address.postal_code", "address_postal_code", Parser.TEXT, "postal or PIN code"),
    (
        "registered_address.country",
        "address_country",
        Parser.COUNTRY,
        "ISO 3166 two-letter country code",
    ),
)

# Only these; never `name`, `country`, `base_currency`, `timezone`, `locale`, the fiscal year,
# `trade_roles`, `signatories` or a bank detail (bank accounts are their own form, ADR 0079).
COMPANY_PROFILE = KindSpec(
    kind=DraftKind.COMPANY_PROFILE,
    permission=Permission.SETTINGS_MANAGE,  # --- #879
    label="kind_company_profile",
    create_schema=TenantUpdate,
    read_fields=tuple(ReadField(p, k, parser, hint=h) for p, k, parser, h in _PROFILE_READ),
    form_fields=tuple((p, k) for p, k, _, _ in _PROFILE_READ),
    resolvers=(Resolver.NO_BANK_DETAILS,),
)

# --- #694 shipment_booking and packing_list (subject: the shipment)
MAX_PACKING_ROWS = 33  # 15 paths a row: the model chooses among at most 500 (selector.MAX_CHOICES)

_CUTOFF_HINT = "date and time as written in the source, with the year and any zone it states"
SHIPMENT_BOOKING = KindSpec(
    kind=DraftKind.SHIPMENT_BOOKING,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_shipment_booking",
    create_schema=BookingCreate,
    read_fields=(
        ReadField("booking_number", "booking_number", hint="the carrier's booking number"),
        ReadField(
            "booking_request_ref", "booking_request_ref", hint="the booking request reference"
        ),
        ReadField("vessel_name", "vessel_name", hint="the vessel's name"),
        ReadField("vessel_imo", "vessel_imo", hint="the vessel's IMO number, 7 digits"),
        ReadField("voyage_no", "voyage_no", hint="the voyage number"),
        ReadField("service_code", "service_code", hint="the service or loop code"),
        ReadField("etd", "etd", Parser.LOCAL_DATETIME, hint=f"departure, {_CUTOFF_HINT}"),
        ReadField("eta", "eta", Parser.LOCAL_DATETIME, hint=f"arrival, {_CUTOFF_HINT}"),
        ReadField(
            "si_cutoff", "si_cutoff", Parser.LOCAL_DATETIME, hint=f"SI cut-off, {_CUTOFF_HINT}"
        ),
        ReadField(
            "vgm_cutoff", "vgm_cutoff", Parser.LOCAL_DATETIME, hint=f"VGM cut-off, {_CUTOFF_HINT}"
        ),
        ReadField(
            "doc_cutoff",
            "doc_cutoff",
            Parser.LOCAL_DATETIME,
            hint=f"documents cut-off, {_CUTOFF_HINT}",
        ),
        ReadField(
            "cy_cutoff", "cy_cutoff", Parser.LOCAL_DATETIME, hint=f"CY cut-off, {_CUTOFF_HINT}"
        ),
        ReadField(
            "dg_cutoff", "dg_cutoff", Parser.LOCAL_DATETIME, hint=f"DG cut-off, {_CUTOFF_HINT}"
        ),
        ReadField(
            "empty_pickup_depot",
            "empty_pickup_depot",
            hint="where the empty container is picked up",
        ),
        ReadField(
            "free_days_origin",
            "free_days_origin",
            Parser.DECIMAL,
            hint="free days at origin, a whole number",
        ),
        ReadField(
            "free_days_destination",
            "free_days_destination",
            Parser.DECIMAL,
            hint="free days at destination, a whole number",
        ),
    ),
    # `carrier_id` and `forwarder_id` are never read: the person's, or the current booking's.
    form_fields=(
        ("carrier_id", "carrier_id"),
        ("forwarder_id", "forwarder_id"),
        ("booking_number", "booking_number"),
        ("booking_request_ref", "booking_request_ref"),
        ("vessel_name", "vessel_name"),
        ("vessel_imo", "vessel_imo"),
        ("voyage_no", "voyage_no"),
        ("service_code", "service_code"),
        ("etd", "etd"),
        ("eta", "eta"),
        ("si_cutoff", "si_cutoff"),
        ("vgm_cutoff", "vgm_cutoff"),
        ("doc_cutoff", "doc_cutoff"),
        ("cy_cutoff", "cy_cutoff"),
        ("dg_cutoff", "dg_cutoff"),
        ("empty_pickup_depot", "empty_pickup_depot"),
        ("free_days_origin", "free_days_origin"),
        ("free_days_destination", "free_days_destination"),
    ),
    resolvers=(Resolver.BOOKING_PARTIES, Resolver.PORT_TIMES),
)

_PACK_ROWS = (
    (
        "packages.*.package_from",
        "pack_from",
        Parser.DECIMAL,
        "first package number, a whole number",
    ),
    ("packages.*.package_to", "pack_to", Parser.DECIMAL, "last package number, a whole number"),
    (
        "packages.*.package_type",
        "pack_type",
        Parser.UPPER,
        "the package type code, e.g. BG, CT, PX",
    ),
    ("packages.*.marks", "pack_marks", Parser.MULTILINE, "the marks on these packages"),
    ("packages.*.batch", "pack_batch", Parser.TEXT, "the batch or lot number"),
    (
        "packages.*.quantity_per_package",
        "pack_quantity",
        Parser.DECIMAL,
        "goods quantity per package",
    ),
    ("packages.*.quantity_unit", "pack_quantity_unit", Parser.UPPER, "the unit of that quantity"),
    ("packages.*.net_weight_per_package", "pack_net", Parser.DECIMAL, "net weight per package"),
    (
        "packages.*.gross_weight_per_package",
        "pack_gross",
        Parser.DECIMAL,
        "gross weight per package",
    ),
    ("packages.*.weight_unit", "pack_weight_unit", Parser.UPPER, "the weight unit, e.g. KGM"),
    ("packages.*.length", "pack_length", Parser.DECIMAL, "package length"),
    ("packages.*.width", "pack_width", Parser.DECIMAL, "package width"),
    ("packages.*.height", "pack_height", Parser.DECIMAL, "package height"),
    (
        "packages.*.dimension_unit",
        "pack_dimension_unit",
        Parser.UPPER,
        "the dimension unit, e.g. CMT",
    ),
)

# Totals (`total_net_weight_kg`, `total_gross_weight_kg`, `total_volume_m3`) and `override_reason`
# are not read paths: the packing-list service computes them with `packing_math`.
PACKING_LIST = KindSpec(
    kind=DraftKind.PACKING_LIST,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_packing_list",
    create_schema=PackingListWrite,
    read_fields=(
        ReadField(
            "packages.*.line_ref",
            "pack_line",
            form="packages.*.shipment_line_id",
            hint="the product or line as the packing list names it (name, SKU)",
        ),
        *(ReadField(p, k, parser, hint=h) for p, k, parser, h in _PACK_ROWS),
        ReadField("shipping_marks", "shipping_marks", Parser.MULTILINE, hint="the shipping marks"),
    ),
    form_fields=(
        ("packages.*.shipment_line_id", "pack_line"),
        *((p, k) for p, k, _, _ in _PACK_ROWS),
        ("shipping_marks", "shipping_marks"),
    ),
    list_limits={"packages": MAX_PACKING_ROWS},
    resolvers=(Resolver.SHIPMENT_LINES, Resolver.PACKING_ROWS),
)

# --- #695 product_dg (subject: the product) and party_document_requirements (the buyer)
MAX_SUBSIDIARY_RISKS = 3

# Every DG fact is read from the source (SDS section 14), never filled from the DG list: the list
# only checks what was read (`Resolver.DG`). `marine_pollutant` is never offered.
PRODUCT_DG = KindSpec(
    kind=DraftKind.PRODUCT_DG,
    permission=Permission.MASTER_WRITE,  # --- #879
    label="kind_product_dg",
    create_schema=DGInfoWrite,
    read_fields=(
        ReadField("un_number", "un_number", hint="the UN number as printed, e.g. UN 1263"),
        ReadField("proper_shipping_name", "proper_shipping_name", hint="the proper shipping name"),
        ReadField(
            "imdg_class", "imdg_class", hint="the primary hazard class or division, e.g. 3 or 2.1"
        ),
        ReadField(
            "subsidiary_risks.*",
            "subsidiary_risk",
            hint="a subsidiary risk class, e.g. 8",
        ),
        ReadField("packing_group", "packing_group", Parser.UPPER, hint="I, II or III"),
        ReadField(
            "flash_point_c",
            "flash_point_c",
            Parser.DECIMAL,
            hint="the flash point number as printed; the quote must include its unit (°C or °F)",
        ),
        ReadField("ems", "ems", hint="the EmS code, e.g. F-E, S-E"),
    ),
    form_fields=(
        ("un_number", "un_number"),
        ("proper_shipping_name", "proper_shipping_name"),
        ("imdg_class", "imdg_class"),
        ("subsidiary_risks.*", "subsidiary_risk"),
        ("packing_group", "packing_group"),
        ("flash_point_c", "flash_point_c"),
        ("ems", "ems"),
    ),
    list_limits={"subsidiary_risks": MAX_SUBSIDIARY_RISKS},
    resolvers=(Resolver.DG,),
)

# One draft is one requirement. `level`, `needed_by_stage`, `provider`, `conditions`, `is_active`
# and `name` are never offered: the person decides them.
PARTY_DOCUMENT_REQUIREMENTS = KindSpec(
    kind=DraftKind.PARTY_DOCUMENT_REQUIREMENTS,
    permission=Permission.MASTER_WRITE,  # --- #879
    label="kind_party_document_requirements",
    create_schema=PartyDocumentRequirementCreate,
    read_fields=(
        ReadField(
            "document_type",
            "document_type_code",
            form="document_type_code",
            hint="the document as the buyer names it, e.g. Certificate of origin",
        ),
        ReadField("originals", "originals", Parser.DECIMAL, hint="number of originals"),
        ReadField("copies", "copies", Parser.DECIMAL, hint="number of copies"),
        ReadField(
            "legalisation",
            "legalisation",
            Parser.UPPER,
            hint="who legalises it as written, e.g. chamber of commerce, embassy, apostille",
        ),
        ReadField("wording", "wording", hint="the wording the buyer wants on the document"),
        ReadField("labelling", "labelling", hint="the labelling the buyer asks for"),
        ReadField(
            "lead_time_days",
            "lead_time_days",
            Parser.DECIMAL,
            hint="the lead time in days, a whole number",
        ),
        ReadField("notes", "notes", hint="other instructions for this document"),
    ),
    form_fields=(
        ("document_type_code", "document_type_code"),
        ("originals", "originals"),
        ("copies", "copies"),
        ("legalisation", "legalisation"),
        ("wording", "wording"),
        ("labelling", "labelling"),
        ("lead_time_days", "lead_time_days"),
        ("notes", "notes"),
    ),
    resolvers=(Resolver.DOC_TYPE,),
)

# --- #697 credit_note (subject: the invoice, a document or none) and price_list. The only kinds
# whose amounts are read from the source (owner decision B, 2026-12-09): each amount must be a
# number its quote writes, in the form's currency, confidence capped (`checks.check_amounts`).
MAX_PRICE_LIST_LINES = 30

CREDIT_NOTE = KindSpec(
    kind=DraftKind.CREDIT_NOTE,
    permission=Permission.FINANCE_WRITE,  # --- #879
    label="kind_credit_note",
    create_schema=InvoiceNoteCreate,
    read_fields=(
        ReadField(
            "kind",
            "note_kind",
            Parser.LOWER,
            hint="credit or debit: credit lowers what the buyer owes, debit raises it",
        ),
        ReadField(
            "amount",
            "amount",
            Parser.DECIMAL,
            hint="the total of the note as written, a number",
            amount=True,
        ),
        ReadField(
            "tax_amount",
            "tax_amount",
            Parser.DECIMAL,
            hint="the tax part of the note, if stated",
            amount=True,
        ),
        ReadField("reason", "reason", hint="why the note is issued, in the source's words"),
        ReadField("note_date", "note_date", Parser.DATE, hint="the date of the note"),
    ),
    form_fields=(
        ("kind", "note_kind"),
        ("amount", "amount"),
        ("tax_amount", "tax_amount"),
        ("reason", "reason"),
        ("note_date", "note_date"),
    ),
)


class PriceListDraftLine(PriceListLineWrite):
    """A price list line as the editor holds it: `description` is the catalogue name it shows
    (never sent to the API)."""

    description: str | None = None


class PriceListDraftForm(PriceListCreate):
    """The price list editor's header and grid in one form (two requests when saved)."""

    lines: list[PriceListDraftLine] = Field(default_factory=list, max_length=MAX_PRICE_LIST_LINES)


# `buyer_ids`, `countries`, `notes`, `packing_id` and quantity breaks are never drafted. Prices are
# read from the sheet, never from an existing list (no `Resolver.PRICE_LIST`).
PRICE_LIST = KindSpec(
    kind=DraftKind.PRICE_LIST,
    permission=Permission.MASTER_WRITE,  # --- #879
    label="kind_price_list",
    create_schema=PriceListDraftForm,
    read_fields=(
        ReadField("name", "list_name", hint="the price list's name or title"),
        ReadField("currency", "currency", Parser.CURRENCY, hint="the currency of the prices"),
        ReadField("incoterm", "incoterm", Parser.UPPER, hint="the Incoterms 2020 code"),
        ReadField("incoterm_place", "incoterm_place", hint="the named place of the Incoterm"),
        ReadField("valid_from", "valid_from", Parser.DATE, hint="the date the prices start"),
        ReadField("valid_to", "valid_to", Parser.DATE, hint="the date the prices end"),
        ReadField(
            "lines.*.product",
            "description",
            form="lines.*.description",
            hint="the product as the sheet names it (name, grade, SKU)",
        ),
        ReadField("lines.*.unit", "unit", Parser.UPPER, hint="the unit the price is per"),
        ReadField("lines.*.moq", "moq", Parser.DECIMAL, hint="minimum order quantity, a number"),
        ReadField(
            "lines.*.unit_price",
            "unit_price",
            Parser.DECIMAL,
            hint="the price per unit as written, a number",
            amount=True,
        ),
    ),
    form_fields=(
        ("name", "list_name"),
        ("currency", "currency"),
        ("incoterm", "incoterm"),
        ("incoterm_place", "incoterm_place"),
        ("valid_from", "valid_from"),
        ("valid_to", "valid_to"),
        ("lines.*.product_id", "product_id"),
        ("lines.*.description", "description"),
        ("lines.*.unit", "unit"),
        ("lines.*.moq", "moq"),
        ("lines.*.unit_price", "unit_price"),
    ),
    list_limits={"lines": MAX_PRICE_LIST_LINES},
    resolvers=(Resolver.CATALOGUE,),
)

KINDS: dict[DraftKind, KindSpec] = {
    s.kind: s
    for s in (
        QUOTATION,
        PARTY,
        CONTACT,
        MESSAGE,
        SALES_ORDER,
        PURCHASE_ORDER,
        PRODUCT,
        REGISTRATION,
        COMPANY_PROFILE,
        SHIPMENT_BOOKING,
        PACKING_LIST,
        PRODUCT_DG,
        PARTY_DOCUMENT_REQUIREMENTS,
        CREDIT_NOTE,
        PRICE_LIST,
    )
}


# --- #200 lc_application (ADR 0397, AI-agentic row 128): an import LC application drafted from
# the supplier's terms (a document, message or pasted text) for an import purchase order. The
# model reads only text terms; amount, currency, the PO, the supplier, the parties and the goods
# come from the PO by code (`Resolver.IMPORT_PO`). The form is `LCCreate` with role applicant.
LC_APPLICATION = KindSpec(
    kind=DraftKind.LC_APPLICATION,
    permission=Permission.FINANCE_WRITE,  # --- #879
    label="kind_lc_application",
    create_schema=LCCreate,
    read_fields=(
        ReadField(
            "documents_required_text",
            "documents_required_text",
            Parser.MULTILINE,
            hint="the documents the supplier asks the credit to call for, one per line",
        ),
        ReadField("port_of_loading", "port_of_loading", hint="the port or place of loading"),
        ReadField("port_of_discharge", "port_of_discharge", hint="the port of discharge"),
        ReadField(
            "latest_shipment_date",
            "latest_shipment_date",
            Parser.DATE,
            hint="the latest shipment date asked for",
        ),
        ReadField(
            "partial_shipments_text",
            "partial_shipments_text",
            hint="whether partial shipments are allowed, as worded",
        ),
        ReadField("transhipment_text", "transhipment_text", hint="whether transhipment is allowed"),
    ),
    form_fields=(
        ("role", "role"),
        ("status", "status"),
        ("purchase_order_id", "purchase_order_id"),
        ("beneficiary_party_id", "beneficiary_party_id"),
        ("currency", "currency"),
        ("amount", "amount"),
        ("applicant", "applicant"),
        ("beneficiary", "beneficiary"),
        ("goods_description", "goods_description"),
        ("port_of_loading", "port_of_loading"),
        ("port_of_discharge", "port_of_discharge"),
        ("latest_shipment_date", "latest_shipment_date"),
        ("partial_shipments_text", "partial_shipments_text"),
        ("transhipment_text", "transhipment_text"),
        ("documents_required_text", "documents_required_text"),
    ),
    resolvers=(Resolver.IMPORT_PO,),
)
KINDS[DraftKind.LC_APPLICATION] = LC_APPLICATION
# --- end #200


# --- #878 cost_sheet and counter_offer (subject: the quotation, a document or none). Amounts read
# from the source under `checks.check_amounts` (owner decision B, 2026-12-09); each drafted line is
# mapped to the quotation's own line by code (`Resolver.QUOTATION_LINE`), never by the model.
MAX_QUOTATION_RESPONSE_LINES = 30


class CostSheetDraftLine(CostSheetLineIn):
    """A cost sheet line as the editor holds it: the quotation line may be unresolved, and the
    editor shows the line's description (never sent to the API)."""

    quotation_line_id: uuid.UUID | None = None  # type: ignore[assignment]
    description: str | None = None


class CostSheetDraftForm(StrictModel):
    """Only the cost sheet's lines are drafted: margin, Incoterm, elements, FX rates, incentives,
    `apply_to_quotation` and `target_unit_price` (a price to the buyer) never are."""

    lines: list[CostSheetDraftLine] = Field(
        default_factory=list, max_length=MAX_QUOTATION_RESPONSE_LINES
    )


class ResponseLineDraft(ResponseLineIn):
    """A buyer's answer on one line as the editor holds it (`ResponseLineIn`'s counter check
    still runs)."""

    line_id: uuid.UUID | None = None  # type: ignore[assignment]
    description: str | None = None


class CounterOfferDraftForm(StrictModel):
    """The buyer's response: `received_at` and `channel` are never drafted."""

    note: LongNote | None = None
    lines: list[ResponseLineDraft] = Field(
        default_factory=list, max_length=MAX_QUOTATION_RESPONSE_LINES
    )


_LINE_PRODUCT = ReadField(
    "lines.*.product",
    "description",
    form="lines.*.description",
    hint="the product or item the cost is for, as written",
)

COST_SHEET = KindSpec(
    kind=DraftKind.COST_SHEET,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_cost_sheet",
    create_schema=CostSheetDraftForm,
    read_fields=(
        _LINE_PRODUCT,
        ReadField(
            "lines.*.unit_cost",
            "unit_cost",
            Parser.DECIMAL,
            hint="the cost per unit as written, a number",
            amount=True,
        ),
        ReadField(
            "lines.*.packing_cost",
            "packing_cost",
            Parser.DECIMAL,
            hint="the packing cost per unit, if stated",
            amount=True,
        ),
        ReadField(
            "lines.*.cost_currency",
            "cost_currency",
            Parser.CURRENCY,
            hint="the currency of the costs",
        ),
    ),
    form_fields=(
        ("lines.*.quotation_line_id", "quotation_line"),
        ("lines.*.description", "description"),
        ("lines.*.unit_cost", "unit_cost"),
        ("lines.*.packing_cost", "packing_cost"),
        ("lines.*.cost_currency", "cost_currency"),
    ),
    list_limits={"lines": MAX_QUOTATION_RESPONSE_LINES},
    resolvers=(Resolver.CATALOGUE, Resolver.QUOTATION_LINE),
)

COUNTER_OFFER = KindSpec(
    kind=DraftKind.COUNTER_OFFER,
    permission=Permission.TRADE_WRITE,  # --- #879
    label="kind_counter_offer",
    create_schema=CounterOfferDraftForm,
    read_fields=(
        ReadField("note", "response_note", hint="the buyer's overall answer in their words"),
        ReadField(
            "lines.*.product",
            "description",
            form="lines.*.description",
            hint="the product or line the answer is about, as written",
        ),
        ReadField(
            "lines.*.decision",
            "decision",
            Parser.LOWER,
            hint="accepted, rejected or counter, for this line",
        ),
        ReadField(
            "lines.*.counter_unit_price",
            "counter_unit_price",
            Parser.DECIMAL,
            hint="the price per unit the buyer proposes, as written",
            amount=True,
        ),
        ReadField(
            "lines.*.counter_quantity",
            "counter_quantity",
            Parser.DECIMAL,
            hint="the quantity the buyer proposes, a number",
        ),
        ReadField("lines.*.note", "line_note", hint="what the buyer says about this line"),
    ),
    form_fields=(
        ("note", "response_note"),
        ("lines.*.line_id", "quotation_line"),
        ("lines.*.description", "description"),
        ("lines.*.decision", "decision"),
        ("lines.*.counter_unit_price", "counter_unit_price"),
        ("lines.*.counter_quantity", "counter_quantity"),
        ("lines.*.note", "line_note"),
    ),
    list_limits={"lines": MAX_QUOTATION_RESPONSE_LINES},
    resolvers=(Resolver.CATALOGUE, Resolver.QUOTATION_LINE),
)
KINDS[DraftKind.COST_SHEET] = COST_SHEET
KINDS[DraftKind.COUNTER_OFFER] = COUNTER_OFFER
# --- end #878


def spec_for(kind: DraftKind) -> KindSpec:
    return KINDS[kind]
