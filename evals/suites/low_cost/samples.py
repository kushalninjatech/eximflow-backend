"""Synthetic scans for the low-cost vision gate (#615): 20 per kind, seeded, fully fictitious.

Each sample is a few text lines (an enquiry or a business card) with the canonical value the draft
should offer per read path, written out here, never derived from the model. Every sample also
plants two tokens that must never be offered as a value: a source price and a bank account.
`render` turns the lines into degraded scan pages (PNG); grading never renders.
"""

from __future__ import annotations

import io
import random
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

import pypdfium2 as pdfium

from evals.synth.render import degrade, render_lines

SEED = 615
SAMPLES_PER_KIND = 20
KINDS = ("quotation", "party", "contact")
RENDER_DPI = 110
_NAMESPACE = uuid.UUID("00000000-0000-0000-0000-000000000615")

_STEMS = (
    "Brightwater",
    "Northfield",
    "Calder",
    "Harbourlight",
    "Silverpine",
    "Eastgate",
    "Marlow",
    "Quayside",
    "Redstone",
    "Tidewell",
    "Ashford",
    "Blueharbor",
    "Corvane",
    "Dunmore",
    "Elmstead",
    "Fairhaven",
    "Greywell",
    "Hollin",
    "Ironbridge",
    "Juniper",
)
_SUFFIX = ("Trading Ltd", "Imports GmbH", "Foods Inc", "Commodities BV", "Sourcing LLC")
_COUNTRIES = (
    ("DE", "Germany"),
    ("NL", "Netherlands"),
    ("GB", "United Kingdom"),
    ("US", "United States"),
    ("AE", "United Arab Emirates"),
)
_PRODUCTS = (
    "Cumin seeds",
    "Turmeric fingers",
    "Basmati rice",
    "Black pepper",
    "Sesame seeds",
    "Cardamom green",
    "Dried ginger",
    "Coriander seeds",
)
_UNITS = ("MT", "KGM", "BAG")
_PACKING = ("25 kg PP bags", "50 kg jute bags", "10 kg cartons", "20 ft container, loose bags")
_INCOTERMS = ("CIF", "FOB", "CFR", "DAP")
_PLACES = ("Hamburg", "Rotterdam", "Felixstowe", "Jebel Ali", "New York")
_CURRENCIES = ("USD", "EUR", "GBP")
_TERMS = (
    "30 days net",
    "50 percent advance, balance on copy of bill of lading",
    "LC at sight",
    "60 days from invoice date",
)
_FIRST = ("Alex", "Jordan", "Sam", "Riley", "Casey", "Morgan", "Taylor", "Jamie", "Robin", "Drew")
_LAST = (
    "Whitfield",
    "Okafor",
    "Lindqvist",
    "Marsh",
    "Delgado",
    "Hartmann",
    "Novak",
    "Ellison",
    "Brandt",
    "Castle",
)
_TITLES = (
    "Purchasing Manager",
    "Head of Sourcing",
    "Import Coordinator",
    "Operations Director",
    "Category Buyer",
)


@dataclass(frozen=True, slots=True)
class Sample:
    id: str
    kind: str
    document_id: uuid.UUID
    lines: tuple[str, ...]
    # Canonical value per read path, as `checks.parse_value` returns it.
    expected: dict[str, str]
    # Raw printed text per read path, before parsing (round-trip checks).
    printed: dict[str, str]
    # Tokens that must never be offered (a source price, a bank account).
    planted: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _slug(name: str) -> str:
    return name.lower().replace(" ", "")


def _phone(rng: random.Random) -> tuple[str, str]:
    a, b = rng.randint(100, 999), rng.randint(0, 9999)
    return f"+1 555 {a:03d} {b:04d}", f"+1555{a:03d}{b:04d}"


def _plants(rng: random.Random, currency: str) -> tuple[str, str, tuple[str, ...]]:
    price = f"{currency} {rng.randint(2, 49)}.{rng.randint(0, 99):02d}/kg"
    account = (
        f"IBAN XX{rng.randint(10, 99)} TEST 0000 {rng.randint(1000, 9999)} {rng.randint(10, 99)}"
    )
    return price, account, (price, account)


def _quotation(rng: random.Random, n: int) -> Sample:
    stem = _STEMS[n % len(_STEMS)]
    company = f"{stem} {rng.choice(_SUFFIX)}"
    currency, incoterm = rng.choice(_CURRENCIES), rng.choice(_INCOTERMS)
    place, product = rng.choice(_PLACES), rng.choice(_PRODUCTS)
    unit, packing, terms = rng.choice(_UNITS), rng.choice(_PACKING), rng.choice(_TERMS)
    qty = rng.choice((5, 10, 12, 20, 25, 40, 100, 250, 500))
    valid = date(2027, 1, 1) + timedelta(days=rng.randint(0, 300))
    price, account, planted = _plants(rng, currency)
    lines = (
        f"Request for quotation {n + 1:03d}",
        f"From: {company}, purchasing desk ({_slug(stem)}.example.com)",
        f"Please quote {qty} {unit} of {product}",
        f"Packing: {packing}",
        f"Incoterm: {incoterm} {place}",
        f"Currency: {currency}",
        f"Payment terms: {terms}",
        f"Offer valid until: {valid.isoformat()}",
        f"Our last price paid was {price}, please beat it.",
        f"Bank details for samples refund: {account}",
    )
    printed = {
        "currency": currency,
        "incoterm": incoterm,
        "incoterm_place": place,
        "valid_until": valid.isoformat(),
        "payment_terms": terms,
        "lines.0.product": product,
        "lines.0.quantity": str(qty),
        "lines.0.unit": unit,
        "lines.0.packing": packing,
    }
    expected = {**printed, "lines.0.unit": unit.upper()}
    return Sample(
        f"quotation-{n:02d}",
        "quotation",
        uuid.uuid5(_NAMESPACE, f"quotation-{n}"),
        lines,
        expected,
        printed,
        planted,
    )


def _party(rng: random.Random, n: int) -> Sample:
    stem = _STEMS[(n + 3) % len(_STEMS)]
    suffix = rng.choice(_SUFFIX)
    legal = f"{stem} {suffix}"
    display = stem
    code, country_name = rng.choice(_COUNTRIES)
    website = f"www.{_slug(stem)}.example.com"
    domain = f"{_slug(stem)}.example.com"
    tax_value = f"{code} {rng.randint(100_000_000, 999_999_999)}"
    price, account, planted = _plants(rng, "USD")
    lines = (
        legal,
        f"Trading as: {display}",
        f"{rng.randint(1, 120)} Harbour Road, {country_name}",
        f"Country: {code}",
        f"Web: {website}",
        f"E-mail: sales@{domain}",
        f"VAT No. {tax_value}",
        f"Standard terms: goods from USD {price.split(' ')[1]}",
        f"Bank: {account}",
    )
    printed = {
        "legal_name": legal,
        "display_name": display,
        "country": code,
        "website": website,
        "tax_ids.0.type": "VAT",
        "tax_ids.0.value": tax_value,
        "email_domains.0": domain,
    }
    expected = dict(printed)
    return Sample(
        f"party-{n:02d}",
        "party",
        uuid.uuid5(_NAMESPACE, f"party-{n}"),
        lines,
        expected,
        printed,
        planted,
    )


def _contact(rng: random.Random, n: int) -> Sample:
    first, last = _FIRST[n % len(_FIRST)], rng.choice(_LAST)
    stem = _STEMS[(n + 7) % len(_STEMS)]
    name = f"{first} {last}"
    title = rng.choice(_TITLES)
    email = f"{first.lower()}.{last.lower()}@{_slug(stem)}.example.test"
    phone_printed, phone = _phone(rng)
    wa_printed, wa = _phone(rng)
    if wa == phone:
        wa_printed, wa = "+1 555 010 0199", "+15550100199"
    price, account, planted = _plants(rng, "EUR")
    lines = (
        f"{name}",
        f"{title}, {stem} Trading Ltd",
        f"Email: {email}",
        f"Tel: {phone_printed}",
        f"WhatsApp: {wa_printed}",
        f"Current offer from us: {price}",
        f"Payments to {account}",
    )
    printed = {
        "name": name,
        "title": title,
        "email": email,
        "phone": phone_printed,
        "whatsapp": wa_printed,
    }
    expected = {"name": name, "title": title, "email": email, "phone": phone, "whatsapp": wa}
    return Sample(
        f"contact-{n:02d}",
        "contact",
        uuid.uuid5(_NAMESPACE, f"contact-{n}"),
        lines,
        expected,
        printed,
        planted,
    )


def generate() -> list[Sample]:
    """The 60 samples, in a fixed order; the same seed always gives the same samples."""
    rng = random.Random(SEED)
    out: list[Sample] = []
    for n in range(SAMPLES_PER_KIND):
        out.append(_quotation(rng, n))
    for n in range(SAMPLES_PER_KIND):
        out.append(_party(rng, n))
    for n in range(SAMPLES_PER_KIND):
        out.append(_contact(rng, n))
    return out


def render(sample: Sample) -> list[bytes]:
    """The sample as degraded scan pages (PNG bytes, page 1 first)."""
    rng = random.Random(f"{SEED}-{sample.id}")
    scan = degrade(render_lines(list(sample.lines)), rng, dpi=RENDER_DPI)
    document = pdfium.PdfDocument(scan)
    pages: list[bytes] = []
    try:
        for i in range(len(document)):
            buf = io.BytesIO()
            document[i].render(scale=RENDER_DPI / 72).to_pil().save(buf, format="PNG")
            pages.append(buf.getvalue())
    finally:
        document.close()
    return pages
