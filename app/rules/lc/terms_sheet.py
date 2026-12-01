"""LC terms sheets (ADR 0137): the letter-of-credit clauses we can comply with, built before the
buyer opens the LC, and the deviations of the LC that arrives. Pure: no I/O, `today` passed in.

**Building** (`build_terms`) from the sales order and the documents the rule packs require, with
UCP 600 defaults where the order says nothing:

- 32B the order's currency and total; 39A ±5% when the goods are sold by weight, volume or length
  (UCP 600 art. 30(b) allows 5% more or less quantity for such goods, and the amount must follow),
  else none;
- 44C the order's latest shipment date; 48 the UCP 600 art. 14(c) default of 21 days; 31D expiry
  = latest shipment + the presentation period, in our country;
- 43P / 43T from the order (allowed when it says nothing: the beneficiary-friendly choice);
- 44E / 44F the ports given, else "any port" in our / the buyer's country;
- 42C at sight (usance when the order is paid by usance LC, as its payment terms say);
- 45A the order's lines, its PI and Incoterm; 46A the rule-pack documents we can present (not
  the buyer's or the carrier's booking papers), worded as banks expect; 47A conditions that
  protect the beneficiary.

Every clause records where it came from (`TermSource`). A person may change any of it.

**Comparing** (`deviations`) the received LC with the sheet: anything less favourable to us than
what we asked for is a deviation, keyed by the scrutiny clause it belongs to (`32B`, `46A.3`), so
LC scrutiny (ADR 0099 §4) can flag it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.rules_constants import ShipmentTerm
from app.core.sell_constants import DeviationSeverity, TermSource
from app.rules.lc.terms import UCP_DEFAULT_PRESENTATION_DAYS
from app.validators.units import Dimension, unit

BULK_TOLERANCE_PCT = Decimal(5)
# Sold by measure rather than by count: UCP 600 art. 30(b) tolerance applies.
_BULK_DIMENSIONS = frozenset({Dimension.MASS, Dimension.VOLUME, Dimension.LENGTH})
# Documents never presented under an LC (booking papers, internal records, the buyer's own).
_NOT_PRESENTED = frozenset(
    {
        "PO", "PI", "BKG", "SI", "VGM", "BL_DRAFT", "ARRIVAL_NOTICE", "DO", "FREIGHT_INV",
        "LC", "LC_AMD", "PAYMENT_ADVICE", "CUSTOMS_DEC", "CUSTOMS_CHECKLIST", "OTHER", "DRAFT",
        "LC_COVER", "LC_TERMS", "QUOTATION", "SUPPLIER_PO",
    }
)  # fmt: skip
_COPIES: dict[str, tuple[int, int]] = {"CI": (3, 0), "PL": (3, 0), "INS": (2, 0), "BL": (3, 0)}
_SAME: dict[str, str] = {"SDS": "MSDS", "SWB": "BL", "BL_DRAFT": "BL"}

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


class SheetDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{0,31}$")]
    name: Short
    wording: Text
    originals: int = Field(default=1, ge=0, le=10)
    copies: int = Field(default=0, ge=0, le=20)


class LcTermsSheetTerms(BaseModel):
    """The clauses, MT700-shaped (tags in comments)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    form: Short = "Irrevocable"  # 40A
    applicable_rules: Short  # 40E
    applicant: Text  # 50
    beneficiary: Text  # 59
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]  # 32B
    amount: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=4)]  # 32B
    tolerance_plus_pct: Annotated[Decimal, Field(ge=0, le=20, decimal_places=2)] = Decimal(0)
    tolerance_minus_pct: Annotated[Decimal, Field(ge=0, le=20, decimal_places=2)] = Decimal(0)
    available_with_by: Short  # 41a
    draft_terms: Short  # 42C
    partial_shipments: ShipmentTerm  # 43P
    transhipment: ShipmentTerm  # 43T
    port_of_loading: Short  # 44E
    port_of_discharge: Short  # 44F
    latest_shipment_date: date | None = None  # 44C
    expiry_date: date | None = None  # 31D
    expiry_place: Short  # 31D
    # The country the LC should expire in (ISO), to compare a received 31D with.
    expiry_country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")] | None = None
    presentation_days: int = Field(default=UCP_DEFAULT_PRESENTATION_DAYS, ge=1, le=90)  # 48
    confirmation: Short  # 49
    charges: Text  # 71D
    goods_description: Text  # 45A
    incoterm: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None
    incoterm_place: Short | None = None
    documents: Annotated[list[SheetDocument], Field(max_length=30)] = Field(default_factory=list)
    additional_conditions: Annotated[list[Text], Field(max_length=20)] = Field(default_factory=list)


# ---------------------------------------------------------------- building


@dataclass(frozen=True, slots=True)
class OrderLine:
    description: str
    quantity: Decimal
    unit: str


@dataclass(frozen=True, slots=True)
class RequiredDoc:
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class OrderFacts:
    ref: str
    pi_number: str | None
    pi_date: date | None
    currency: str
    total: Decimal
    incoterm: str | None
    incoterm_place: str | None
    payment_method: str | None
    payment_terms: str | None
    latest_ship_date: date | None
    partial_shipment_allowed: bool | None
    transhipment_allowed: bool | None
    lines: tuple[OrderLine, ...]
    seller_name: str
    seller_country: str
    seller_country_name: str
    buyer_name: str
    buyer_country_name: str
    documents: tuple[RequiredDoc, ...]
    port_of_loading: str | None = None
    port_of_discharge: str | None = None


@dataclass(frozen=True, slots=True)
class Wording:
    """Display texts (from `app.core.copy`) the builder needs; rules don't import copy tables."""

    rules: str
    available: str
    confirmation: str
    charges: str
    expiry_place: str  # "{country}"
    any_port: str  # "{country}"
    conditions: tuple[str, ...]


def _is_bulk(code: str) -> bool:
    try:
        return unit(code).dimension in _BULK_DIMENSIONS
    except ValueError:
        return False


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _document_wording(doc: RequiredDoc, facts: OrderFacts) -> str:
    originals, copies = _COPIES.get(doc.code, (1, 1))
    freight = "prepaid" if facts.incoterm and facts.incoterm[0] in ("C", "D") else "collect"
    match doc.code:
        case "CI":
            return f"Signed commercial invoice in {originals} originals."
        case "PL":
            return f"Packing list in {originals} originals."
        case "BL":
            return (
                "Full set of clean on board ocean bills of lading made out to order and blank "
                f"endorsed, marked freight {freight}, notify applicant."
            )
        case "INS":
            clauses = "(A)" if facts.incoterm == "CIP" else "(C)"
            basis = facts.incoterm if facts.incoterm in ("CIF", "CIP") else "invoice"
            return (
                f"Insurance policy or certificate for 110% of the {basis} value, Institute Cargo "
                f"Clauses {clauses}, blank endorsed."
            )
        case "COO":
            return (
                "Certificate of origin issued by a chamber of commerce or other competent body "
                f"in {facts.seller_country_name}."
            )
        case _:
            return f"{doc.name}, {originals} original(s) and {copies} cop{'y' if copies == 1 else 'ies'}."


def _documents(facts: OrderFacts) -> list[SheetDocument]:
    wanted: list[RequiredDoc] = []
    seen: set[str] = set()
    base = [RequiredDoc("CI", "Commercial invoice"), RequiredDoc("PL", "Packing list")]
    base.append(RequiredDoc("BL", "Bill of lading"))
    if facts.incoterm in ("CIF", "CIP"):
        base.append(RequiredDoc("INS", "Insurance certificate"))
    for doc in (*base, *facts.documents):
        code = _SAME.get(doc.code, doc.code)
        if code in _NOT_PRESENTED or code in seen:
            continue
        seen.add(code)
        wanted.append(RequiredDoc(code, doc.name))
    out: list[SheetDocument] = []
    for doc in wanted:
        originals, copies = _COPIES.get(doc.code, (1, 1))
        out.append(
            SheetDocument(
                code=doc.code,
                name=doc.name[:300],
                wording=_document_wording(doc, facts),
                originals=originals,
                copies=copies,
            )
        )
    return out


def _goods(facts: OrderFacts) -> str:
    parts = [f"{_plain(ln.quantity)} {ln.unit} {ln.description}" for ln in facts.lines]
    text = "; ".join(parts)
    if facts.pi_number:
        dated = f" dated {facts.pi_date.isoformat()}" if facts.pi_date else ""
        text += f", as per proforma invoice {facts.pi_number}{dated}"
    if facts.incoterm:
        place = f" {facts.incoterm_place}" if facts.incoterm_place else ""
        text += f", {facts.incoterm}{place} (Incoterms 2020)"
    return text[:4000]


def build_terms(
    facts: OrderFacts, wording: Wording
) -> tuple[LcTermsSheetTerms, dict[str, TermSource]]:
    """The terms sheet for an order and where each clause came from."""
    sources: dict[str, TermSource] = {
        "32B": TermSource.ORDER,
        "45A": TermSource.ORDER,
        "40E": TermSource.DEFAULT,
        "41A": TermSource.DEFAULT,
        "49": TermSource.DEFAULT,
        "71D": TermSource.DEFAULT,
        "47A": TermSource.DEFAULT,
        "48": TermSource.UCP_600,
        "46A": TermSource.RULE_PACK if facts.documents else TermSource.DEFAULT,
    }
    bulk = bool(facts.lines) and all(_is_bulk(ln.unit) for ln in facts.lines)
    tolerance = BULK_TOLERANCE_PCT if bulk else Decimal(0)
    sources["39A"] = TermSource.UCP_600 if bulk else TermSource.DEFAULT
    days = UCP_DEFAULT_PRESENTATION_DAYS
    expiry = (
        facts.latest_ship_date + timedelta(days=days)
        if facts.latest_ship_date is not None
        else None
    )
    sources["44C"] = TermSource.ORDER
    sources["31D"] = TermSource.UCP_600
    usance = facts.payment_method == "lc_usance"
    draft = (
        f"Usance as per the payment terms: {facts.payment_terms}"[:300]
        if usance and facts.payment_terms
        else "At sight"
    )
    sources["42C"] = TermSource.ORDER if usance else TermSource.DEFAULT

    def term(allowed: bool | None, key: str) -> ShipmentTerm:
        sources[key] = TermSource.ORDER if allowed is not None else TermSource.DEFAULT
        return ShipmentTerm.NOT_ALLOWED if allowed is False else ShipmentTerm.ALLOWED

    pol = facts.port_of_loading or wording.any_port.format(country=facts.seller_country_name)
    pod = facts.port_of_discharge or wording.any_port.format(country=facts.buyer_country_name)
    sources["44E"] = TermSource.ORDER if facts.port_of_loading else TermSource.DEFAULT
    sources["44F"] = TermSource.ORDER if facts.port_of_discharge else TermSource.DEFAULT
    terms = LcTermsSheetTerms(
        applicable_rules=wording.rules,
        applicant=facts.buyer_name,
        beneficiary=facts.seller_name,
        currency=facts.currency,
        amount=facts.total,
        tolerance_plus_pct=tolerance,
        tolerance_minus_pct=tolerance,
        available_with_by=wording.available,
        draft_terms=draft,
        partial_shipments=term(facts.partial_shipment_allowed, "43P"),
        transhipment=term(facts.transhipment_allowed, "43T"),
        port_of_loading=pol[:300],
        port_of_discharge=pod[:300],
        latest_shipment_date=facts.latest_ship_date,
        expiry_date=expiry,
        expiry_place=wording.expiry_place.format(country=facts.seller_country_name)[:300],
        expiry_country=facts.seller_country,
        presentation_days=days,
        confirmation=wording.confirmation,
        charges=wording.charges,
        goods_description=_goods(facts),
        incoterm=facts.incoterm,
        incoterm_place=facts.incoterm_place,
        documents=_documents(facts),
        additional_conditions=list(wording.conditions),
    )
    return terms, sources


# ---------------------------------------------------------------- comparing with the received LC


@dataclass(frozen=True, slots=True)
class ReceivedDocument:
    position: int
    code: str


@dataclass(frozen=True, slots=True)
class ReceivedLC:
    currency: str
    amount: Decimal
    tolerance_plus_pct: Decimal
    tolerance_minus_pct: Decimal
    expiry_date: date
    expiry_place: str | None
    latest_shipment_date: date | None
    presentation_days: int
    partial_shipments: ShipmentTerm | None
    transhipment: ShipmentTerm | None
    port_of_loading: str | None
    port_of_discharge: str | None
    draft_terms: str | None
    goods_description: str | None
    documents: tuple[ReceivedDocument, ...] = ()


@dataclass(frozen=True, slots=True)
class Deviation:
    clause_key: str
    field: str
    severity: DeviationSeverity
    expected: str | None
    found: str | None


D = Deviation
B, W, INFO = DeviationSeverity.BLOCKING, DeviationSeverity.WARNING, DeviationSeverity.INFO


def _norm(value: str | None) -> str:
    if not value:
        return ""
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()
    return " ".join(re.sub(r"[^\w%/]+", " ", folded).split())


def _at_sight(value: str) -> bool:
    """ "At sight", not "90 days after sight"."""
    text = _norm(value)
    return "sight" in text and re.search(r"\d+\s*days?", text) is None


def _any_port(value: str) -> bool:
    return _norm(value).startswith("any port")


def _term_text(value: ShipmentTerm | None) -> str | None:
    return value.value.replace("_", " ") if value is not None else None


def deviations(
    sheet: LcTermsSheetTerms,
    lc: ReceivedLC,
    *,
    country_names: Sequence[str] = (),
) -> list[Deviation]:
    """What the received LC grants less than the terms sheet asked for."""
    out: list[Deviation] = []
    if lc.currency != sheet.currency:
        out.append(D("32B", "currency", B, sheet.currency, lc.currency))
    elif lc.amount < sheet.amount:
        out.append(
            D(
                "32B",
                "amount",
                B,
                f"{sheet.currency} {_plain(sheet.amount)}",
                f"{lc.currency} {_plain(lc.amount)}",
            )
        )
    if (
        lc.tolerance_plus_pct < sheet.tolerance_plus_pct
        or lc.tolerance_minus_pct < sheet.tolerance_minus_pct
    ):
        out.append(
            D(
                "39A",
                "tolerance",
                W,
                f"+{_plain(sheet.tolerance_plus_pct)}% / -{_plain(sheet.tolerance_minus_pct)}%",
                f"+{_plain(lc.tolerance_plus_pct)}% / -{_plain(lc.tolerance_minus_pct)}%",
            )
        )
    if sheet.expiry_date is not None and lc.expiry_date < sheet.expiry_date:
        out.append(
            D("31D", "expiry_date", B, sheet.expiry_date.isoformat(), lc.expiry_date.isoformat())
        )
    # The LC should expire in our country: one of its names must appear in 31D's place.
    names = [_norm(n) for n in country_names if _norm(n)]
    place = _norm(lc.expiry_place)
    if names and place and not any(name in place for name in names):
        out.append(D("31D", "expiry_place", W, sheet.expiry_place, lc.expiry_place))
    if (
        sheet.latest_shipment_date is not None
        and lc.latest_shipment_date is not None
        and lc.latest_shipment_date < sheet.latest_shipment_date
    ):
        out.append(
            D(
                "44C",
                "latest_shipment_date",
                B,
                sheet.latest_shipment_date.isoformat(),
                lc.latest_shipment_date.isoformat(),
            )
        )
    if lc.presentation_days < sheet.presentation_days:
        out.append(
            D(
                "48",
                "presentation_days",
                W,
                str(sheet.presentation_days),
                str(lc.presentation_days),
            )
        )
    for key, field, wanted, got in (
        ("43P", "partial_shipments", sheet.partial_shipments, lc.partial_shipments),
        ("43T", "transhipment", sheet.transhipment, lc.transhipment),
    ):
        if wanted is ShipmentTerm.ALLOWED and got is ShipmentTerm.NOT_ALLOWED:
            out.append(D(key, field, W, _term_text(wanted), _term_text(got)))
    for key, field, wanted_port, got_port in (
        ("44E", "port_of_loading", sheet.port_of_loading, lc.port_of_loading),
        ("44F", "port_of_discharge", sheet.port_of_discharge, lc.port_of_discharge),
    ):
        a, b = _norm(wanted_port), _norm(got_port)
        if not _any_port(wanted_port) and b and a not in b and b not in a:
            out.append(D(key, field, W, wanted_port, got_port))
    if (
        lc.draft_terms
        and _norm(sheet.draft_terms) != _norm(lc.draft_terms)
        and not (_at_sight(sheet.draft_terms) and _at_sight(lc.draft_terms))
    ):
        out.append(D("42C", "draft_terms", W, sheet.draft_terms, lc.draft_terms))
    if lc.goods_description and _norm(lc.goods_description) != _norm(sheet.goods_description):
        out.append(
            D("45A", "goods_description", INFO, sheet.goods_description, lc.goods_description)
        )
    offered = {_SAME.get(d.code, d.code) for d in sheet.documents}
    for doc in lc.documents:
        code = _SAME.get(doc.code, doc.code)
        if code not in offered:
            out.append(D(f"46A.{doc.position}", "document_not_in_sheet", W, None, code))
    return out


# ---------------------------------------------------------------- printing


@dataclass(frozen=True, slots=True)
class PrintedClause:
    tag: str
    label: str
    text: str


def _shipment_term(value: ShipmentTerm) -> str:
    return {"allowed": "Allowed", "not_allowed": "Not allowed"}.get(value.value, "Conditional")


def printed_clauses(terms: LcTermsSheetTerms, labels: dict[str, str]) -> list[PrintedClause]:
    """The header clauses as the terms sheet prints them, in MT700 order (46A and 47A are
    printed as lists)."""
    tolerance = (
        f"+{_plain(terms.tolerance_plus_pct)}% / -{_plain(terms.tolerance_minus_pct)}%"
        if terms.tolerance_plus_pct or terms.tolerance_minus_pct
        else "None"
    )
    expiry = " ".join(
        p
        for p in ((terms.expiry_date.isoformat() if terms.expiry_date else ""), terms.expiry_place)
        if p
    )
    rows: list[tuple[str, str]] = [
        ("40E", terms.applicable_rules),
        ("32B", f"{terms.currency} {_plain(terms.amount)}"),
        ("39A", tolerance),
        ("31D", expiry),
        ("41A", terms.available_with_by),
        ("42C", terms.draft_terms),
        ("43P", _shipment_term(terms.partial_shipments)),
        ("43T", _shipment_term(terms.transhipment)),
        ("44E", terms.port_of_loading),
        ("44F", terms.port_of_discharge),
        ("44C", terms.latest_shipment_date.isoformat() if terms.latest_shipment_date else ""),
        ("45A", terms.goods_description),
        ("48", f"{terms.presentation_days} days after the date of shipment, within the validity"),
        ("49", terms.confirmation),
        ("71D", terms.charges),
    ]
    return [PrintedClause(tag, labels.get(tag, tag), text) for tag, text in rows if text]
