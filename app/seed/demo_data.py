"""The synthetic Meridian Exports demo workspace (BUILD_PROMPT §15, ADR 0064): pure data.

Every company, person, address, phone number, email domain and reference here is invented. Email
domains use the reserved `.example` TLD. Nothing is real (CLAUDE.md rule 10).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from app.core.constants import Role

DEMO_ORG = "org_demo_meridian"
DEMO_SLUG = "meridian-exports-demo"
EU_ORG = "org_demo_nordhafen"
EU_SLUG = "nordhafen-handel-demo"


@dataclass(frozen=True)
class DemoUser:
    key: str
    name: str
    email: str
    role: Role

    @property
    def subject(self) -> str:
        return f"demo_{self.key}"


USERS: tuple[DemoUser, ...] = (
    DemoUser("owner", "Asha Mehta", "asha@meridian-exports.example", Role.OWNER),
    DemoUser("admin", "Vikram Rao", "vikram@meridian-exports.example", Role.ADMIN),
    DemoUser("ops", "Priya Nair", "priya@meridian-exports.example", Role.OPS),
    DemoUser("ops2", "Rahul Desai", "rahul@meridian-exports.example", Role.OPS),
    DemoUser("sales", "Kiran Shah", "kiran@meridian-exports.example", Role.SALES),
    DemoUser("purchasing", "Arjun Pillai", "arjun@meridian-exports.example", Role.PURCHASING),
    DemoUser("finance", "Meera Iyer", "meera@meridian-exports.example", Role.FINANCE),
    DemoUser("viewer", "Neha Kulkarni", "neha@meridian-exports.example", Role.VIEWER),
)


@dataclass(frozen=True)
class DemoContact:
    name: str
    email: str | None = None
    title: str | None = None
    whatsapp: str | None = None
    preferred_channel: str | None = None
    language: str | None = None
    primary: bool = False


@dataclass(frozen=True)
class DemoParty:
    key: str
    legal_name: str
    display_name: str
    roles: tuple[str, ...]
    country: str
    domain: str
    contacts: tuple[DemoContact, ...]
    currency: str | None = None
    terms_days: int | None = None
    preferred_channel: str | None = None
    language: str | None = None
    notes: str | None = None


def _c(name: str, domain: str, user: str, **kw: object) -> DemoContact:
    return DemoContact(name=name, email=f"{user}@{domain}", **kw)  # type: ignore[arg-type]


PARTIES: tuple[DemoParty, ...] = (
    # ------------------------------------------------------------------ customers
    DemoParty(
        "rhein", "Rhein Chemie GmbH", "Rhein Chemie", ("customer",), "DE",
        "rheinchemie-synth.example",
        (_c("Anna Keller", "rheinchemie-synth.example", "anna.keller", title="Purchasing",
            primary=True, language="de"),
         _c("Jonas Brandt", "rheinchemie-synth.example", "accounts", title="Accounts payable")),
        currency="EUR", terms_days=60, language="de",
    ),
    DemoParty(
        "veldhuis", "Veldhuis Pharma B.V.", "Veldhuis Pharma", ("customer",), "NL",
        "veldhuispharma-synth.example",
        (_c("Sanne de Vries", "veldhuispharma-synth.example", "sanne", title="Sourcing",
            primary=True),),
        currency="EUR", terms_days=45,
    ),
    DemoParty(
        "busan", "Busan Textile Co., Ltd.", "Busan Textile", ("customer",), "KR",
        "busantextile-synth.example",
        (_c("Min-jun Park", "busantextile-synth.example", "minjun", title="Import manager",
            primary=True, whatsapp="+821055501234"),),
        currency="USD", terms_days=30, preferred_channel="email",
    ),
    DemoParty(
        "alnoor", "Al Noor Foodstuff Trading L.L.C.", "Al Noor Foodstuff", ("customer",), "AE",
        "alnoorfood-synth.example",
        (_c("Omar Haddad", "alnoorfood-synth.example", "omar", title="Buyer", primary=True,
            whatsapp="+971555501234", preferred_channel="whatsapp"),),
        currency="USD", terms_days=30, preferred_channel="whatsapp",
    ),
    DemoParty(
        "savannah", "Savannah Auto Parts Inc.", "Savannah Auto Parts", ("customer",), "US",
        "savannahauto-synth.example",
        (_c("Laura Mitchell", "savannahauto-synth.example", "laura", title="Procurement",
            primary=True),),
        currency="USD", terms_days=60,
    ),
    DemoParty(
        "casanova", "Casa Nova Revestimentos Ltda.", "Casa Nova", ("customer",), "BR",
        "casanova-synth.example",
        (_c("Rafael Souza", "casanova-synth.example", "rafael", title="Compras", primary=True,
            language="pt"),),
        currency="USD", terms_days=90, language="pt",
    ),
    DemoParty(
        "redsea", "Red Sea Trading Est.", "Red Sea Trading", ("customer",), "SA",
        "redseatrading-synth.example",
        (_c("Faisal Al-Harbi", "redseatrading-synth.example", "faisal", primary=True),),
        currency="USD", terms_days=30,
    ),
    DemoParty(
        "scheldt", "Scheldt Chemicals N.V.", "Scheldt Chemicals", ("customer",), "BE",
        "scheldtchem-synth.example",
        (_c("Pieter Janssens", "scheldtchem-synth.example", "pieter", primary=True),),
        currency="EUR", terms_days=60,
    ),
    DemoParty(
        "nordtex", "Nordtex GmbH", "Nordtex", ("customer",), "DE",
        "nordtex-synth.example",
        (_c("Katrin Vogel", "nordtex-synth.example", "katrin", primary=True, language="de"),),
        currency="EUR", terms_days=45, language="de",
    ),
    # ------------------------------------------------------------------ suppliers
    DemoParty(
        "gujarat", "Gujarat Solvents Pvt. Ltd.", "Gujarat Solvents", ("supplier",), "IN",
        "gujaratsolvents-synth.example",
        (_c("Hitesh Patel", "gujaratsolvents-synth.example", "hitesh", primary=True,
            whatsapp="+919825501234"),),
        currency="INR", terms_days=30,
    ),
    DemoParty(
        "rajkot", "Rajkot Forge Industries", "Rajkot Forge", ("supplier",), "IN",
        "rajkotforge-synth.example",
        (_c("Bhavesh Joshi", "rajkotforge-synth.example", "bhavesh", primary=True),),
        currency="INR", terms_days=45,
    ),
    # ------------------------------------------------------------------ service providers
    DemoParty(
        "bluewave", "BlueWave Logistics Pvt. Ltd.", "BlueWave Logistics", ("freight_forwarder",),
        "IN", "bluewave-synth.example",
        (_c("Ravi Kumar", "bluewave-synth.example", "ravi", title="Documentation", primary=True,
            whatsapp="+919820501234"),
         _c("Sneha Pillai", "bluewave-synth.example", "sneha", title="Pricing")),
        preferred_channel="email",
    ),
    DemoParty(
        "shah", "Shah & Co. Customs Brokers", "Shah & Co.", ("customs_broker",), "IN",
        "shahco-synth.example",
        (_c("Nilesh Shah", "shahco-synth.example", "nilesh", primary=True),),
    ),
    DemoParty(
        "coastal", "Coastal Bank Ltd.", "Coastal Bank", ("bank",), "IN",
        "coastalbank-synth.example",
        (_c("Trade Finance Desk", "coastalbank-synth.example", "tradefinance", primary=True),),
    ),
    # ------------------------------------------------------------------ carriers
    DemoParty("hapag", "Hapag-Lloyd AG", "Hapag-Lloyd", ("shipping_line",), "DE",
              "hapag-synth.example",
              (_c("Booking Desk", "hapag-synth.example", "bookings", primary=True),)),
    DemoParty("maersk", "Maersk A/S", "Maersk", ("shipping_line",), "DK",
              "maersk-synth.example",
              (_c("Booking Desk", "maersk-synth.example", "bookings", primary=True),)),
    DemoParty("msc", "MSC Mediterranean Shipping Company S.A.", "MSC", ("shipping_line",), "CH",
              "msc-synth.example",
              (_c("Booking Desk", "msc-synth.example", "bookings", primary=True),)),
    DemoParty("cma", "CMA CGM S.A.", "CMA CGM", ("shipping_line",), "FR",
              "cmacgm-synth.example",
              (_c("Booking Desk", "cmacgm-synth.example", "bookings", primary=True),)),
    DemoParty("one", "Ocean Network Express Pte. Ltd.", "ONE", ("shipping_line",), "SG",
              "one-synth.example",
              (_c("Booking Desk", "one-synth.example", "bookings", primary=True),)),
)  # fmt: skip

CARRIER_PREFIX = {"hapag": "HLX", "maersk": "MSK", "msc": "MSC", "cma": "CMA", "one": "ONE"}


@dataclass(frozen=True)
class DemoProduct:
    key: str
    sku: str
    name: str
    category: str
    hs_code: str
    unit: str
    packing: str
    unit_price: Decimal
    is_dg: bool = False
    attributes: dict[str, str] = field(default_factory=dict)


PRODUCTS: tuple[DemoProduct, ...] = (
    DemoProduct("acetone", "CHM-ACE-995", "Acetone 99.5% technical grade", "chemicals",
                "29141100", "KGM", "160 kg MS drums", Decimal("1.0500"), True,
                {"un_number": "UN1090", "imdg_class": "3", "packing_group": "II"}),
    DemoProduct("ethyl", "CHM-ETAC-IBC", "Ethyl acetate in IBC tanks", "chemicals",
                "29153100", "KGM", "900 kg IBC", Decimal("1.3000"), True,
                {"un_number": "UN1173", "imdg_class": "3", "packing_group": "II"}),
    DemoProduct("yarn", "TEX-CY-30", "Combed cotton yarn Ne 30/1", "textiles",
                "52052310", "KGM", "25 kg bales", Decimal("2.4500")),
    DemoProduct("flange", "ENG-FLG-150", "Forged steel weld-neck flanges ASME B16.5 150#",
                "engineering", "73079190", "NAR", "wooden pallets", Decimal("18.6000")),
    DemoProduct("cumin", "SPC-CUM-SQ", "Cumin seeds Singapore quality 99%", "food",
                "09093129", "KGM", "25 kg PP bags", Decimal("3.2000")),
    DemoProduct("turmeric", "SPC-TUR-FG", "Turmeric fingers polished", "food",
                "09103020", "KGM", "50 kg jute bags", Decimal("2.1000")),
    DemoProduct("paracetamol", "PHA-PCM-API", "Paracetamol API BP/USP", "pharma",
                "29242930", "KGM", "25 kg fibre drums", Decimal("4.9000")),
    DemoProduct("tiles", "CER-PT-6060", "Glazed porcelain floor tiles 600 x 600 mm", "ceramics",
                "69072100", "MTK", "boxes on pallets", Decimal("6.9000")),
)  # fmt: skip


@dataclass(frozen=True)
class Lane:
    key: str
    customer: str
    product: str
    pol: str
    pod: str
    destination_country: str
    incoterm: str
    incoterm_place: str
    payment_method: str
    carrier: str
    equipment: str
    quantity: Decimal
    packages: int
    gross_per_package: Decimal
    supplier: str | None = None


LANES: dict[str, Lane] = {
    "dg_ham": Lane("dg_ham", "rhein", "acetone", "INMUN", "DEHAM", "DE", "CIF", "Hamburg",
                   "open_account", "hapag", "22G1", Decimal("16000"), 100, Decimal("172"),
                   supplier="gujarat"),
    "dg_anr": Lane("dg_anr", "scheldt", "ethyl", "INMUN", "BEANR", "BE", "CFR", "Antwerp",
                   "lc_sight", "msc", "22G1", Decimal("18000"), 20, Decimal("935"),
                   supplier="gujarat"),
    "yarn_pus": Lane("yarn_pus", "busan", "yarn", "INMUN", "KRPUS", "KR", "FOB", "Mundra",
                     "open_account", "one", "45G1", Decimal("9750"), 390, Decimal("26")),
    "yarn_ham": Lane("yarn_ham", "nordtex", "yarn", "INNSA", "DEHAM", "DE", "CIF", "Hamburg",
                     "cad", "maersk", "45G1", Decimal("12500"), 500, Decimal("26")),
    "flange_sav": Lane("flange_sav", "savannah", "flange", "INMUN", "USSAV", "US", "FOB",
                       "Mundra", "open_account", "cma", "20G1", Decimal("1200"), 24,
                       Decimal("950"), supplier="rajkot"),
    "cumin_jea": Lane("cumin_jea", "alnoor", "cumin", "INMUN", "AEJEA", "AE", "CFR",
                      "Jebel Ali", "advance", "maersk", "22G1", Decimal("18000"), 720,
                      Decimal("25.2")),
    "turmeric_jed": Lane("turmeric_jed", "redsea", "turmeric", "INMUN", "SAJED", "SA", "CFR",
                         "Jeddah", "cad", "cma", "22G1", Decimal("20000"), 400, Decimal("50.4")),
    "pcm_rtm": Lane("pcm_rtm", "veldhuis", "paracetamol", "INNSA", "NLRTM", "NL", "CIF",
                    "Rotterdam", "open_account", "hapag", "22G1", Decimal("5000"), 200,
                    Decimal("26.5")),
    "tiles_ssz": Lane("tiles_ssz", "casanova", "tiles", "INMUN", "BRSSZ", "BR", "FOB", "Mundra",
                      "lc_usance", "msc", "20G1", Decimal("1440"), 40, Decimal("820")),
}  # fmt: skip


# The shipment sold under a letter of credit in the demo (ADR 0124): its credit asks for a
# beneficiary certificate and a shipment advice, so the whole core document set drafts from it.
LC_SHIPMENT = 406


@dataclass(frozen=True)
class DemoShipment:
    number: int
    lane: str
    # How far the demo drives it: planning, booking, docs, customs, at_sea, arrived, payment
    # (documents presented), closed (delivered, paid, realised, closed) or on_hold.
    progress: str
    # Days from "now": negative = in the past.
    etd_days: int
    transit_days: int = 24
    # From a sales order (and invoiced when `invoice_days` is set: issue date, days from now).
    from_order: bool = False
    invoice_days: int | None = None
    # Due date (days from now) when it isn't issue date + the customer's terms.
    due_days: int | None = None
    hold_reason: str | None = None
    tracked: bool = False

    @property
    def ref(self) -> str:
        return f"EXP-{self.number:04d}"


# EXP-0384 ... EXP-0425 across every phase and lane. Older numbers sailed earlier.
SHIPMENTS: tuple[DemoShipment, ...] = (
    DemoShipment(384, "dg_ham", "closed", -95, from_order=True, invoice_days=-100),
    DemoShipment(385, "yarn_pus", "payment", -70, transit_days=14, from_order=True,
                 invoice_days=-72),
    DemoShipment(386, "cumin_jea", "payment", -140, transit_days=7, from_order=True,
                 invoice_days=-142),
    DemoShipment(387, "flange_sav", "payment", -130, transit_days=30, from_order=True,
                 invoice_days=-132),
    DemoShipment(388, "pcm_rtm", "arrived", -40, transit_days=26, from_order=True,
                 invoice_days=-42, due_days=-2),
    DemoShipment(389, "tiles_ssz", "arrived", -42, transit_days=32, from_order=True,
                 invoice_days=-45, due_days=-40),
    DemoShipment(390, "turmeric_jed", "arrived", -20, transit_days=12, from_order=True,
                 invoice_days=-22, due_days=-10),
    DemoShipment(391, "dg_anr", "arrived", -30, transit_days=24, from_order=True,
                 invoice_days=-31),
    DemoShipment(392, "yarn_ham", "at_sea", -18, transit_days=24, from_order=True,
                 invoice_days=-18, tracked=True),
    DemoShipment(393, "dg_ham", "at_sea", -15, from_order=True, invoice_days=-15, tracked=True),
    DemoShipment(394, "yarn_pus", "at_sea", -6, transit_days=14, from_order=True,
                 invoice_days=-6, tracked=True),
    DemoShipment(395, "pcm_rtm", "at_sea", -12, transit_days=26, from_order=True,
                 invoice_days=-12),
    DemoShipment(396, "flange_sav", "at_sea", -9, transit_days=30, tracked=True),
    DemoShipment(397, "cumin_jea", "at_sea", -3, transit_days=7),
    DemoShipment(398, "tiles_ssz", "at_sea", -10, transit_days=32),
    DemoShipment(399, "turmeric_jed", "at_sea", -4, transit_days=12),
    DemoShipment(400, "dg_anr", "at_sea", -8),
    DemoShipment(401, "dg_ham", "customs", 2, from_order=True),
    DemoShipment(402, "yarn_pus", "customs", 3, transit_days=14),
    DemoShipment(403, "cumin_jea", "customs", 2, transit_days=7),
    DemoShipment(404, "flange_sav", "customs", 4, transit_days=30),
    DemoShipment(405, "pcm_rtm", "customs", 3, transit_days=26),
    DemoShipment(406, "dg_anr", "docs", 4),
    DemoShipment(407, "yarn_ham", "docs", 5),
    DemoShipment(408, "turmeric_jed", "docs", 5, transit_days=12),
    # The prototype's BL draft: wrong HS code and consignee suffix (Rhein Chemie AG).
    DemoShipment(409, "dg_ham", "docs", 3, from_order=True),
    DemoShipment(410, "tiles_ssz", "docs", 6, transit_days=32),
    DemoShipment(411, "cumin_jea", "on_hold", 6, transit_days=7,
                 hold_reason="Phytosanitary certificate rejected; re-inspection booked"),
    DemoShipment(412, "yarn_pus", "docs", 7, transit_days=14),
    DemoShipment(413, "pcm_rtm", "docs", 8, transit_days=26),
    DemoShipment(414, "flange_sav", "docs", 9, transit_days=30),
    DemoShipment(415, "dg_ham", "booking", 9),
    DemoShipment(416, "yarn_ham", "booking", 10),
    DemoShipment(417, "cumin_jea", "booking", 11, transit_days=7),
    DemoShipment(418, "turmeric_jed", "booking", 12, transit_days=12),
    DemoShipment(419, "tiles_ssz", "booking", 14, transit_days=32),
    DemoShipment(420, "dg_anr", "booking", 15),
    DemoShipment(421, "yarn_pus", "planning", 20, transit_days=14),
    DemoShipment(422, "pcm_rtm", "planning", 22, transit_days=26),
    DemoShipment(423, "flange_sav", "planning", 25, transit_days=30),
    DemoShipment(424, "cumin_jea", "planning", 26, transit_days=7),
    DemoShipment(425, "dg_ham", "planning", 30),
)  # fmt: skip

BL_SHIPMENT = 409
FIRST_SHIPMENT = 384
RFQ_FIRST = 229
QUOTATION_SEQ = 114
PI_SEQ = 88
INVOICE_FIRST = 301

# Requirements RFQ-0229 ... (customer, product, quantity, destination port, incoterm).
RFQS: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("rhein", "acetone", "16000", "DEHAM", "CIF", "Hamburg"),
    ("alnoor", "cumin", "25000", "AEJEA", "CFR", "Jebel Ali"),
    ("busan", "yarn", "9750", "KRPUS", "FOB", "Mundra"),
    ("veldhuis", "paracetamol", "5000", "NLRTM", "CIF", "Rotterdam"),
    ("redsea", "turmeric", "20000", "SAJED", "CFR", "Jeddah"),
    ("savannah", "flange", "1200", "USSAV", "FOB", "Mundra"),
)
