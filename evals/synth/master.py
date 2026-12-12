"""Randomised but valid master data for synthetic shipments (CLAUDE.md rule 10: no real data).

Every party, product and number is invented. Values are valid where validators can tell:
container numbers carry correct ISO 6346 check digits, HS codes have real chapters, ports are
UN/LOCODEs, UN numbers match their IMDG class, currencies are ISO 4217, dates are in order.
"""

from __future__ import annotations

import random
import string
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.validators.checksums import ALNUM36, luhn_check_char
from app.validators.container import container_check_digit

AS_OF = date(2026, 12, 1)


@dataclass(frozen=True)
class Port:
    name: str
    locode: str
    country: str

    @property
    def printed(self) -> str:
        return f"{self.name} ({self.locode})"


@dataclass(frozen=True)
class Party:
    name: str
    address: str
    country: str


@dataclass(frozen=True)
class Product:
    description: str
    hs_code: str  # 8 digits, national
    unit: str  # printed unit (KGS, PCS, MTS)
    unit_price: Decimal
    kg_per_package: Decimal
    package_type: str
    dg: tuple[str, str, str] | None = None  # UN number, class, packing group
    botanical_name: str | None = None


@dataclass(frozen=True)
class Industry:
    name: str
    products: tuple[Product, ...]
    equipment: str  # ISO 6346 size/type code
    origins: tuple[Port, ...]
    destinations: tuple[Port, ...]
    plant_origin: bool = False


ORIGINS = (
    Port("Nhava Sheva", "INNSA", "IN"),
    Port("Mundra", "INMUN", "IN"),
    Port("Chennai", "INMAA", "IN"),
    Port("Ho Chi Minh City", "VNSGN", "VN"),
    Port("Laem Chabang", "THLCH", "TH"),
    Port("Shanghai", "CNSHA", "CN"),
)
DESTINATIONS = (
    Port("Busan", "KRPUS", "KR"),
    Port("Jebel Ali", "AEJEA", "AE"),
    Port("Hamburg", "DEHAM", "DE"),
    Port("Houston", "USHOU", "US"),
    Port("Rotterdam", "NLRTM", "NL"),
    Port("Felixstowe", "GBFXT", "GB"),
    Port("Durban", "ZADUR", "ZA"),
)

INDUSTRIES: tuple[Industry, ...] = (
    Industry(
        "textiles",
        (
            Product("Combed cotton yarn Ne 30/1 for knitting", "52052310", "KGS", Decimal("2.45"),
                    Decimal("25"), "BALES"),
            Product("Cotton terry towels 500 GSM", "63026000", "PCS", Decimal("3.10"),
                    Decimal("18"), "CARTONS"),
        ),
        "45G1", ORIGINS[:4], DESTINATIONS,
    ),
    Industry(
        "spices",
        (
            Product("Cumin seeds Singapore quality 99 percent purity", "09093129", "KGS",
                    Decimal("3.20"), Decimal("25"), "BAGS", botanical_name="Cuminum cyminum"),
            Product("Black pepper whole 550 GL", "09041120", "KGS", Decimal("6.40"),
                    Decimal("25"), "BAGS", botanical_name="Piper nigrum"),
        ),
        "22G1", ORIGINS[:3], DESTINATIONS, plant_origin=True,
    ),
    Industry(
        "chemicals",
        (
            Product("Acetone 99.5 percent technical grade in 200 ltr drums", "29141100", "KGS",
                    Decimal("1.05"), Decimal("160"), "DRUMS", dg=("UN1090", "3", "II")),
            Product("Ethyl acetate in IBC tanks", "29153100", "KGS", Decimal("1.30"),
                    Decimal("900"), "IBCS", dg=("UN1173", "3", "II")),
        ),
        "22G1", ORIGINS, DESTINATIONS[2:],
    ),
    Industry(
        "engineering",
        (
            Product("Stainless steel hex bolts M12 x 60 grade A2-70", "73181500", "PCS",
                    Decimal("0.42"), Decimal("30"), "CARTONS"),
            Product("Cast iron pipe fittings DN100", "73071900", "PCS", Decimal("7.80"),
                    Decimal("40"), "PALLETS"),
        ),
        "20G1", ORIGINS, DESTINATIONS,
    ),
    Industry(
        "pharma",
        (
            Product("Amoxicillin trihydrate USP compacted", "29411000", "KGS",
                    Decimal("38.00"), Decimal("25"), "DRUMS"),
        ),
        "22R1", ORIGINS[:3], DESTINATIONS[2:6],
    ),
    Industry(
        "ceramics",
        (
            Product("Glazed porcelain floor tiles 600 x 600 mm", "69072100", "MTK",
                    Decimal("6.90"), Decimal("28"), "BOXES"),
        ),
        "20G1", ORIGINS[:2], DESTINATIONS,
    ),
)  # fmt: skip

_COMPANY_WORDS = (
    "Meridian", "Saffron", "Indus", "Northwind", "Coral", "Granite", "Lotus", "Harbor",
    "Silverline", "Monsoon", "Evergreen", "Crescent", "Summit", "Aurora", "Delta", "Pioneer",
)  # fmt: skip
_SECTORS = ("Exports", "Trading", "Industries", "Global", "Imports", "Supply", "Foods", "Chem")
_SUFFIXES: dict[str, tuple[str, ...]] = {
    "IN": ("Pvt. Ltd.", "Private Limited", "LLP"),
    "VN": ("Co., Ltd.", "JSC"),
    "TH": ("Co., Ltd.",),
    "CN": ("Co., Ltd.",),
    "KR": ("Co., Ltd.",),
    "AE": ("L.L.C.", "FZE"),
    "DE": ("GmbH", "AG"),
    "US": ("Inc.", "LLC"),
    "NL": ("B.V.",),
    "GB": ("Limited", "Ltd."),
    "ZA": ("(Pty) Ltd",),
}
_STREETS = ("Harbour Road", "Industrial Estate", "Market Street", "Ring Road", "Dock Lane")
_CITIES: dict[str, str] = {
    "IN": "Mumbai", "VN": "Ho Chi Minh City", "TH": "Bangkok", "CN": "Shanghai", "KR": "Busan",
    "AE": "Dubai", "DE": "Hamburg", "US": "Houston", "NL": "Rotterdam", "GB": "London",
    "ZA": "Durban",
}  # fmt: skip
CARRIERS = ("Synthetic Ocean Line", "Bluewater Container Line", "Polaris Shipping")
VESSELS = ("SYN AURORA", "MSC SYNTHIA", "BLUE HORIZON", "POLAR STAR", "OCEAN MERIDIAN")


def party(rng: random.Random, country: str, *, used: set[str]) -> Party:
    while True:
        base = f"{rng.choice(_COMPANY_WORDS)} {rng.choice(_SECTORS)}"
        name = f"{base} {rng.choice(_SUFFIXES.get(country, ('Ltd.',)))}"
        if name not in used:
            used.add(name)
            break
    address = (
        f"{rng.randint(1, 250)} {rng.choice(_STREETS)}, {_CITIES.get(country, 'Port City')}, "
        f"{country}"
    )
    return Party(name, address, country)


def container_number(rng: random.Random, owner: str = "SYN") -> str:
    first_ten = f"{owner}U{rng.randint(0, 999999):06d}"
    return first_ten + str(container_check_digit(first_ten))


def reference(rng: random.Random, prefix: str, digits: int = 6) -> str:
    return f"{prefix}{''.join(rng.choice(string.digits) for _ in range(digits))}"


@dataclass(frozen=True)
class Line:
    product: Product
    quantity: Decimal
    packages: int
    net_kg: Decimal
    gross_kg: Decimal

    @property
    def amount(self) -> Decimal:
        return (self.quantity * self.product.unit_price).quantize(Decimal("0.01"))


@dataclass(frozen=True)
class Container:
    number: str
    seal: str
    size_type: str
    packages: int
    gross_kg: Decimal


@dataclass(frozen=True)
class LetterOfCredit:
    number: str
    issue_date: date
    expiry_date: date
    latest_shipment: date
    tolerance_pct: int
    issuing_bic: str


@dataclass(frozen=True)
class LineClaim:
    """One item's export scheme and what is claimed on it (India, INR)."""

    scheme_code: str  # "19" (drawback and RoDTEP) or "60" (RoDTEP only)
    duty_remission_amount: Decimal
    drawback_amount: Decimal
    drawback_serial_no: str


@dataclass(frozen=True)
class ExportCustoms:
    """Invented Indian exporter ids and export-declaration figures (only IN-origin masters)."""

    iec: str  # PAN format
    gstin: str  # valid state code, the IEC's PAN, check character
    ad_code: str  # 14 digits
    exchange_rate: Decimal  # INR per invoice currency unit, 2-4 dp
    export_tax_basis: str  # "LUT" or "IGST PAID"
    shipping_bill_number: str  # 7 digits
    claims: tuple[LineClaim, ...]  # one per master line


_GST_STATES = ("24", "27", "29", "33", "07", "06")


def make_export_customs(seed: int, lines: tuple[Line, ...]) -> ExportCustoms:
    """Derived from the seed with its own generator, so the master's other values never move."""
    rng = random.Random(seed * 104729 + 31)
    letters = string.ascii_uppercase
    pan = (
        "".join(rng.choice(letters) for _ in range(3))
        + rng.choice("CF")
        + rng.choice(letters)
        + f"{rng.randint(1, 9999):04d}"
        + rng.choice(letters)
    )
    body = rng.choice(_GST_STATES) + pan + str(rng.randint(1, 9)) + "Z"
    gstin = body + luhn_check_char(body, ALNUM36)
    exchange_rate = (
        Decimal(rng.randint(8000, 9400)) / 100
        if rng.random() < 0.5
        else Decimal(rng.randint(80000, 94000)) / 1000
    ).quantize(Decimal("0.001") if rng.random() < 0.5 else Decimal("0.01"))
    cents = Decimal("0.01")
    claims = []
    for ln in lines:
        scheme = rng.choice(("19", "60"))
        inr = ln.amount * exchange_rate  # a small rate of the item's INR value, never above it
        remission = (inr * Decimal(rng.randint(5, 40)) / 1000).quantize(cents)  # 0.5-4.0 %
        drawback = (inr * Decimal(rng.randint(2, 20)) / 1000).quantize(cents)  # 0.2-2.0 %
        serial = f"{rng.randint(100, 9999):04d}{rng.choice('ABC')}"
        # Scheme 60 is RoDTEP only: no drawback amount or serial number.
        claims.append(
            LineClaim(scheme, remission, drawback, serial)
            if scheme == "19"
            else LineClaim(scheme, remission, Decimal("0.00"), "")
        )
    return ExportCustoms(
        iec=pan,
        gstin=gstin,
        ad_code=f"0{rng.randint(10, 99)}{rng.randint(0, 10**11 - 1):011d}",
        exchange_rate=exchange_rate,
        export_tax_basis=rng.choice(("LUT", "IGST PAID")),
        shipping_bill_number=f"{rng.randint(1000000, 9999999)}",
        claims=tuple(claims),
    )


@dataclass(frozen=True)
class ShipmentMaster:
    """One shipment's truth: what every document should say."""

    seed: int
    industry: Industry
    shipper: Party
    consignee: Party
    notify: Party
    forwarder: str
    carrier: str
    pol: Port
    pod: Port
    lines: tuple[Line, ...]
    containers: tuple[Container, ...]
    currency: str
    incoterm: str
    invoice_number: str
    proforma_number: str
    po_number: str
    booking_number: str
    bl_number: str
    vessel: str
    voyage: str
    invoice_date: date
    etd: date
    eta: date
    lc: LetterOfCredit | None = None
    customs: ExportCustoms | None = None  # IN-origin only
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def total_amount(self) -> Decimal:
        return sum((ln.amount for ln in self.lines), Decimal(0))

    @property
    def gross_kg(self) -> Decimal:
        return sum((ln.gross_kg for ln in self.lines), Decimal(0))

    @property
    def net_kg(self) -> Decimal:
        return sum((ln.net_kg for ln in self.lines), Decimal(0))

    @property
    def packages(self) -> int:
        return sum(ln.packages for ln in self.lines)

    @property
    def hs_code(self) -> str:
        return self.lines[0].product.hs_code

    @property
    def description(self) -> str:
        return self.lines[0].product.description

    @property
    def dg(self) -> tuple[str, str, str] | None:
        return self.lines[0].product.dg


def make_master(
    seed: int, *, industry: str | None = None, with_lc: bool | None = None
) -> ShipmentMaster:
    rng = random.Random(seed)
    ind = next(i for i in INDUSTRIES if i.name == industry) if industry else rng.choice(INDUSTRIES)
    pol = rng.choice(ind.origins)
    pod = rng.choice([p for p in ind.destinations if p.country != pol.country])
    used: set[str] = set()
    shipper = party(rng, pol.country, used=used)
    consignee = party(rng, pod.country, used=used)
    notify = consignee if rng.random() < 0.4 else party(rng, pod.country, used=used)
    products = rng.sample(ind.products, k=min(len(ind.products), rng.randint(1, 2)))
    lines = []
    for product in products:
        packages = rng.randint(20, 400)
        net = (product.kg_per_package * packages).quantize(Decimal("0.001"))
        gross = (net * Decimal("1.04")).quantize(Decimal("0.001"))
        quantity = (
            net if product.unit in ("KGS", "MTS") else Decimal(packages * rng.randint(10, 50))
        )
        lines.append(Line(product, quantity, packages, net, gross))
    n_containers = rng.randint(1, 3)
    total_packages = sum(ln.packages for ln in lines)
    total_gross = sum((ln.gross_kg for ln in lines), Decimal(0))
    containers = []
    remaining_p, remaining_g = total_packages, total_gross
    for i in range(n_containers):
        last = i == n_containers - 1
        p = remaining_p if last else total_packages // n_containers
        g = remaining_g if last else (total_gross / n_containers).quantize(Decimal("0.001"))
        remaining_p -= p
        remaining_g -= g
        containers.append(
            Container(
                container_number(rng), f"SL{rng.randint(1000000, 9999999)}", ind.equipment, p, g
            )
        )
    invoice_date = AS_OF + timedelta(days=rng.randint(0, 10))
    etd = invoice_date + timedelta(days=rng.randint(3, 9))
    eta = etd + timedelta(days=rng.randint(12, 35))
    currency = (
        rng.choice(("USD", "USD", "EUR", "GBP")) if pod.country in ("GB", "DE", "NL") else "USD"
    )
    has_lc = with_lc if with_lc is not None else rng.random() < 0.35
    lc = (
        LetterOfCredit(
            number=reference(rng, "LC", 8),
            issue_date=AS_OF - timedelta(days=20),
            expiry_date=etd + timedelta(days=45),
            latest_shipment=etd + timedelta(days=10),
            tolerance_pct=rng.choice((0, 5, 10)),
            issuing_bic=rng.choice(("SYNBKRSE", "SYNBAEAD", "SYNBDEFF")),
        )
        if has_lc
        else None
    )
    return ShipmentMaster(
        seed=seed,
        industry=ind,
        shipper=shipper,
        consignee=consignee,
        notify=notify,
        forwarder=f"{rng.choice(_COMPANY_WORDS)} Logistics {rng.choice(_SUFFIXES[pol.country])}",
        carrier=rng.choice(CARRIERS),
        pol=pol,
        pod=pod,
        lines=tuple(lines),
        containers=tuple(containers),
        currency=currency,
        incoterm=rng.choice(("FOB", "CIF", "CFR", "FCA")),
        invoice_number=reference(rng, "INV/26/", 4),
        proforma_number=reference(rng, "PI/26/", 4),
        po_number=reference(rng, "PO-", 5),
        booking_number=reference(rng, "BKG", 8),
        bl_number=reference(rng, "SYNL", 9),
        vessel=rng.choice(VESSELS),
        voyage=f"{rng.randint(100, 999)}{rng.choice('EWNS')}",
        invoice_date=invoice_date,
        etd=etd,
        eta=eta,
        lc=lc,
        customs=make_export_customs(seed, tuple(lines)) if pol.country == "IN" else None,
    )
