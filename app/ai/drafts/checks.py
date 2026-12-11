"""Checks on a "Draft with AI" reading (ADR 0456 "Draft with AI"; #94). Pure: no DB, no router.

What the model returns is a proposal. Code keeps a value only when:

1. one of its quotes is found verbatim in the source block it names (page words with
   `find_evidence` for documents, which also gives the box; normalised containment for message and
   pasted text) — else `evidence_not_found`;
2. it parses into the form's type (`field_normalizers`, phone and e-mail rules) — else
   `invalid_value`;
3. for tax ids, the country pack does not call it invalid — else `tax_id_invalid`;
4. the form's create schema accepts it next to what the person already typed — else
   `invalid_value`. Errors on paths nobody offered (a required field still empty) are ignored:
   the person finishes the form.

A path the person already filled is never offered (`is_filled`).

#604 adds two readings. `read_vision` checks values a vision model read from page images: the
quote must contain the value, but it can't be located on the page, so the evidence is marked
`verified=False` and confidence is capped. `check_generated` checks text the model **wrote** (the
`message` kind): every number, link and e-mail address it states must be in the source or the
person's instruction (else `unsupported_fact`), and it must hold no bank details.
"""

from __future__ import annotations

import copy as _copy
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Literal, cast

from pydantic import BaseModel, JsonValue, ValidationError

from app.ai.drafts import local_time
from app.ai.drafts.kinds import KindSpec, Parser, expand, generic
from app.ai.router.redaction import redact_text
from app.ai.schemas.form_draft import FormDraft, FormDraftField
from app.core.document_constants import FieldDataType, FieldNormalizer
from app.core.evidence import WordBox, find_evidence
from app.core.field_normalizers import NormalizationError, normalize
from app.packs.tax_id_check import assess_tax_id
from app.validators.iso import validate_currency

EvidenceKind = Literal["message", "document", "text", "record"]
MissingReason = Literal[
    "not_stated",
    "evidence_not_found",
    "invalid_value",
    "no_catalogue_match",
    "no_list_price",
    "tax_id_invalid",
    "unsupported_fact",
    "supplier_required",
    "no_cost_price",
    "no_valid_hs_code",
    "hs_suggest_unavailable",
    # --- #200 lc_application
    "purchase_order_required",
    "purchase_order_not_priced",
    "registration_type_unknown",
    "registration_invalid",
    # --- #694 shipment_booking and packing_list
    "port_timezone_unknown",
    "ambiguous_date",
    "no_shipment_line",
    # --- #695 product_dg and party_document_requirements
    "un_number_unknown",
    "document_type_unknown",
    # --- #697 credit_note and price_list (amounts from the source)
    "amount_not_in_quote",
    "currency_mismatch",
]
MAX_VALIDATION_PASSES = 5
VISION_CONFIDENCE_CAP = 0.6
# #697: an amount read from the source is never pre-ticked (the review panel pre-ticks >= 0.9).
AMOUNT_CONFIDENCE_CAP = 0.7


@dataclass(frozen=True, slots=True)
class SourceBlock:
    """One untrusted block the model saw. `ref` is the `source_ref` the model must copy."""

    ref: str
    kind: Literal["message", "document", "text"]
    text: str
    label: str
    page: int | None = None
    words: Sequence[WordBox] = ()
    message_id: str | None = None
    document_id: str | None = None


@dataclass(frozen=True, slots=True)
class Evidence:
    kind: EvidenceKind
    source_label: str
    message_id: str | None = None
    document_id: str | None = None
    record_type: str | None = None
    record_id: str | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    quote: str | None = None
    # False only for a value a vision model read from a page image (the quote can't be located).
    verified: bool = True


@dataclass(slots=True)
class Offer:
    path: str
    value: str
    confidence: float
    evidence: list[Evidence]
    reasoning: str | None = None
    display: str | None = None
    # #697: an amount read from the source (`check_amounts`): the screen highlights it.
    from_source: bool = False


@dataclass(frozen=True, slots=True)
class Gap:
    path: str
    reason: MissingReason


@dataclass(slots=True)
class Reading:
    """Verified, parsed model values keyed by read path, and the gaps found so far."""

    offers: dict[str, Offer] = field(default_factory=dict)
    gaps: list[Gap] = field(default_factory=list)


# ---------------------------------------------------------------- evidence


def quote_found(quote: str, text: str) -> bool:
    """A quoted span occurs in the source text (whitespace and case normalised)."""
    needle = " ".join(quote.split()).casefold()
    return bool(needle) and needle in " ".join(text.split()).casefold()


def locate(
    quote: str, ref: str, page: int | None, blocks: Sequence[SourceBlock]
) -> Evidence | None:
    """Where the quote is in the block named `ref` (the named page first), or None."""
    named = [b for b in blocks if b.ref == ref]
    named.sort(key=lambda b: (b.page != page, b.page or 0))
    for b in named:
        if b.kind == "document":
            match = find_evidence(quote, list(b.words))
            if match is None:
                continue
            box = match.bbox
            return Evidence(
                kind="document",
                source_label=b.label,
                document_id=b.document_id,
                page=b.page,
                bbox=(box.x0, box.y0, box.x1, box.y1),
                quote=quote,
            )
        if quote_found(quote, b.text):
            return Evidence(kind=b.kind, source_label=b.label, message_id=b.message_id, quote=quote)
    return None


def verify(f: FormDraftField, blocks: Sequence[SourceBlock]) -> list[Evidence]:
    """The model's evidence items whose quote is found; empty when none is."""
    out: list[Evidence] = []
    for item in f.evidence:
        found = locate(item.quote, item.source_ref, item.page, blocks)
        if found is not None and found not in out:
            out.append(found)
    return out


# ---------------------------------------------------------------- parsing

_E164 = re.compile(r"^\+[1-9]\d{6,14}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_NORMALIZERS: dict[Parser, FieldNormalizer] = {
    Parser.DECIMAL: FieldNormalizer.DECIMAL,
    Parser.DATE: FieldNormalizer.ISO_DATE,
    Parser.CURRENCY: FieldNormalizer.CURRENCY,
    Parser.COUNTRY: FieldNormalizer.COUNTRY_TO_ISO2,
}


def clean_phone(raw: str) -> str | None:
    """Only `+` and digits; E.164 or nothing."""
    kept = "".join(ch for ch in raw if ch == "+" or ch.isdigit())
    return kept if _E164.match(kept) else None


_BLANK_LINES = re.compile(r"\n{3,}")


def parse_multiline(raw: str) -> str | None:
    """Line breaks kept: CRLF -> LF, trailing spaces per line stripped, 3+ newlines -> 2."""
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    text = _BLANK_LINES.sub("\n\n", "\n".join(line.rstrip() for line in lines)).strip()
    return text or None


def parse_value(parser: Parser, raw: str) -> str | None:
    """The form's string for a model value, or None when it doesn't parse."""
    if parser is Parser.MULTILINE:
        return parse_multiline(raw)
    text = " ".join(raw.split())
    if not text:
        return None
    match parser:
        case Parser.TEXT | Parser.URL:
            return text
        case Parser.UPPER:
            return text.upper()
        case Parser.LOWER:
            return text.lower()
        case Parser.EMAIL:
            low = text.lower()
            return low if _EMAIL.match(low) and len(low) <= 320 else None
        case Parser.PHONE:
            return clean_phone(text)
        case Parser.DOMAIN:
            low = text.lower().lstrip("@")
            return low if _DOMAIN.match(low) else None
        case Parser.LOCAL_DATETIME:
            # #694: with an explicit offset and a clear date this is already an instant (UTC ISO);
            # otherwise the text stays for the resolver, which knows the port's zone.
            try:
                return local_time.to_utc(text).utc.isoformat()
            except local_time.TimeProblemError:
                return text
    try:
        value = normalize(_NORMALIZERS[parser], FieldDataType.TEXT, text)
    except NormalizationError:
        return None
    return value if isinstance(value, str) and value else None


# ---------------------------------------------------------------- the reading


def _parse_read(parser: Parser, raw: str) -> str | None:
    """`parse_value` for what the model read. A time as written (#694) stays text: an offset the
    model wrote is not trusted here, `port_times` reads the zone from the quote or the port."""
    if parser is Parser.LOCAL_DATETIME:
        return " ".join(raw.split()) or None
    return parse_value(parser, raw)


def _segments(path: str) -> list[str]:
    return path.split(".")


def lookup(data: Mapping[str, JsonValue] | None, path: str) -> JsonValue:
    node: JsonValue = cast(JsonValue, dict(data or {}))
    for part in _segments(path):
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


def is_filled(current: Mapping[str, JsonValue] | None, path: str) -> bool:
    """The person already has a value here (never overwritten)."""
    value = lookup(current, path)
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list | dict):
        return bool(value)
    return True


def prefer_current(
    current: Mapping[str, JsonValue] | None, offers: Mapping[str, Offer], path: str
) -> JsonValue:
    """The person's value when they filled the path, else the offered one (or None)."""
    if is_filled(current, path):
        return lookup(current, path)
    o = offers.get(path)
    return o.value if o is not None else None


def read(
    spec: KindSpec,
    draft: FormDraft,
    blocks: Sequence[SourceBlock],
    *,
    skip: Collection[str] = (),
) -> Reading:
    """Evidence and parsing checks on the model's output (read paths). Paths in `skip` are not
    part of this draft at all (a WhatsApp message has no subject): never offered nor missing."""
    out = Reading()
    allowed = set(spec.read_paths()) - set(skip)
    seen: set[str] = set(skip)
    for f in draft.fields:
        if f.path not in allowed or f.path in seen:
            continue
        seen.add(f.path)
        rf = spec.read_field(f.path)
        if rf is None:  # pragma: no cover - allowed paths all have a field
            continue
        if f.value is None:
            out.gaps.append(Gap(f.path, "not_stated"))
            continue
        evidence = verify(f, blocks)
        if not evidence:
            out.gaps.append(Gap(f.path, "evidence_not_found"))
            continue
        value = _parse_read(rf.parser, f.value)
        if value is None:
            out.gaps.append(Gap(f.path, "invalid_value"))
            continue
        out.offers[f.path] = Offer(
            f.path, value, round(f.confidence, 4), evidence, reasoning=f.reasoning
        )
    _not_stated(spec, draft, out, allowed, seen)
    return out


def _not_stated(
    spec: KindSpec, draft: FormDraft, out: Reading, allowed: set[str], seen: set[str]
) -> None:
    stated = set(draft.missing)
    for path in draft.missing:
        if path in allowed and path not in seen:
            seen.add(path)
            out.gaps.append(Gap(path, "not_stated"))
    # Scalar read paths the model neither offered nor listed are not stated either.
    for rf in spec.read_fields:
        if "*" not in rf.pattern and rf.pattern not in seen and rf.pattern not in stated:
            out.gaps.append(Gap(rf.pattern, "not_stated"))


def has_bank_details(text: str) -> bool:
    return bool(redact_text(text).redacted)


def read_vision(
    spec: KindSpec,
    draft: FormDraft,
    *,
    document_id: str,
    labels: Mapping[int, str],
    skip: Collection[str] = (),
    unpaged_label: str = "",
) -> Reading:
    """Checks on values a vision model read from page images (`labels`: page sent -> its label).

    The quote must contain the value (it can't be located on an image, so the evidence is
    `verified=False`, without a box); the value must parse and hold no bank details; confidence is
    capped at `VISION_CONFIDENCE_CAP`."""
    out = Reading()
    allowed = set(spec.read_paths()) - set(skip)
    seen: set[str] = set(skip)
    ref = f"doc:{document_id}"
    for f in draft.fields:
        if f.path not in allowed or f.path in seen:
            continue
        seen.add(f.path)
        rf = spec.read_field(f.path)
        if rf is None:  # pragma: no cover - allowed paths all have a field
            continue
        if f.value is None:
            out.gaps.append(Gap(f.path, "not_stated"))
            continue
        evidence: list[Evidence] = []
        for item in f.evidence:
            if item.source_ref != ref or not quote_found(f.value, item.quote):
                continue
            page = item.page if item.page is not None and item.page in labels else None
            found = Evidence(
                kind="document",
                source_label=(labels.get(page) if page is not None else None) or unpaged_label,
                document_id=document_id,
                page=page,
                quote=item.quote,
                verified=False,
            )
            if found not in evidence:
                evidence.append(found)
        if not evidence:
            out.gaps.append(Gap(f.path, "evidence_not_found"))
            continue
        value = _parse_read(rf.parser, f.value)
        if value is None or has_bank_details(value):
            out.gaps.append(Gap(f.path, "invalid_value"))
            continue
        confidence = round(min(f.confidence, VISION_CONFIDENCE_CAP), 4)
        out.offers[f.path] = Offer(f.path, value, confidence, evidence, reasoning=f.reasoning)
    _not_stated(spec, draft, out, allowed, seen)
    return out


# ---------------------------------------------------------------- generated text (#604)

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL_IN_TEXT = re.compile(r"[^@\s<>()\[\]\"',;:]+@[^@\s<>()\[\]\"',;:]+\.[A-Za-z]{2,}")
_URL_TRAIL = ".,;:)!?"


def stated_numbers(text: str) -> list[str]:
    """The whole numbers a text states, commas removed (`1,200` -> `1200`; `70%` -> `70`)."""
    return [n.replace(",", "") for n in _NUMBER.findall(text)]


def stated_links(text: str) -> list[str]:
    """The links and e-mail addresses a text states, lower-cased, trailing punctuation stripped."""
    out = [u.lower().rstrip(_URL_TRAIL) for u in _URL.findall(text)]
    out.extend(e.lower().rstrip(_URL_TRAIL) for e in _EMAIL_IN_TEXT.findall(text))
    return [f for f in out if f]


def stated_facts(text: str) -> list[str]:
    """The numbers, links and e-mail addresses a text states."""
    return [*stated_numbers(text), *stated_links(text)]


def check_generated(
    offers: dict[str, Offer], blocks: Sequence[SourceBlock], instruction: str | None
) -> list[Gap]:
    """Text the model wrote may state no bank details (`invalid_value`) and no number, link or
    e-mail address that is in neither the source nor the person's instruction
    (`unsupported_fact`): a hallucinated or injected price, quantity, date or link never reaches
    the composer. Mutates `offers`."""
    known = "\n".join([*(b.text for b in blocks), instruction or ""]).casefold()
    # Numbers compare whole ("7" is not "70%", "2" is not "20 MT"); links and addresses by
    # containment in the known text.
    known_numbers = set(stated_numbers(known))
    gaps: list[Gap] = []
    for path, offer in list(offers.items()):
        if has_bank_details(offer.value):
            del offers[path]
            gaps.append(Gap(path, "invalid_value"))
            continue
        supported = all(n in known_numbers for n in stated_numbers(offer.value)) and all(
            link in known for link in stated_links(offer.value)
        )
        if not supported:
            del offers[path]
            gaps.append(Gap(path, "unsupported_fact"))
    return gaps


# ---------------------------------------------------------------- amounts from the source (#697)

# A number as written: a sign only when it touches the digits and follows no letter or digit
# ("SOR-70" is a code, "- USD 70" punctuation), or accounting brackets around the digits alone.
_SIGN = "-\u2212"
_SYMBOLS = {"\u20ac": "EUR", "\u00a3": "GBP", "\u20b9": "INR"}  # `$` is shared: never read
_CODE = re.compile(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])")
_PERCENT = re.compile(r"\s*%")


def _decimal_sep(raw: str) -> str | None:
    """The decimal separator a number token itself proves, or None when it proves none."""
    has_comma, has_dot = "," in raw, "." in raw
    if has_comma and has_dot:
        return "," if raw.rfind(",") > raw.rfind(".") else "."
    sep = "," if has_comma else "." if has_dot else None
    if sep is None:
        return None
    if raw.count(sep) > 1:
        return "." if sep == "," else ","  # repeated: thousands, so the other one is decimal
    head, tail = raw.split(sep)
    return sep if len(tail) != 3 or head == "0" else None


def _grouped(whole: str) -> str | None:
    """The digits of a whole part written with thousands separators (one kind), or None when the
    grouping is not a real one. Western 1,234,567 and Indian 12,34,567 groupings are read."""
    groups = re.split(r"[.,]", whole)
    if len(groups) == 1:
        return whole
    if len(set(re.sub(r"\d", "", whole))) > 1 or not 1 <= len(groups[0]) <= 3:
        return None
    western = all(len(g) == 3 for g in groups[1:])
    indian = len(groups[-1]) == 3 and all(len(g) == 2 for g in groups[1:-1])
    indian = indian and len(groups) > 2 and len(groups[0]) <= 2
    return "".join(groups) if western or indian else None


def _read_number(raw: str, convention: str | None) -> Decimal | None:
    """A number token's value. One separator before exactly three digits ("1,250", "1.250") is
    a thousands or a decimal separator: only the quote's own other numbers can tell which."""
    marks = re.sub(r"\d", "", raw)
    if not marks:
        return Decimal(raw)
    sep = _decimal_sep(raw)
    if sep is None and len(marks) == 1:
        if convention is None:
            return None
        sep = convention
    if sep is not None and sep not in raw:
        sep = None  # the separator only groups thousands: no decimal part
    whole, frac = raw, ""
    if sep is not None:
        whole, _, frac = raw.rpartition(sep)
        if sep in whole:
            return None
    digits = _grouped(whole)
    if digits is None:
        return None
    return Decimal(f"{digits}.{frac}" if frac else digits)


def stated_amounts(quote: str) -> list[Decimal]:
    """The numbers a quote writes, signed and with the separators it writes (#697).

    `1,450.50` and `1.450,50` are 1450.50; `1,250` or `1.250` alone is ambiguous and read only
    when another number of the same quote shows its decimal separator; percentages and numbers
    glued to a decimal point (`.50`) are not amounts."""
    found = list(_NUMBER.finditer(quote))
    seps = {s for m in found if (s := _decimal_sep(m.group())) is not None}
    convention = next(iter(seps)) if len(seps) == 1 else None
    out: list[Decimal] = []
    for m in found:
        start, end = m.start(), m.end()
        before = quote[start - 1] if start else " "
        if before in ".," or _PERCENT.match(quote, end):
            continue
        value = _read_number(m.group(), convention)
        if value is None:
            continue
        signed = before in _SIGN and (start < 2 or not quote[start - 2].isalnum())
        bracketed = before == "(" and quote[end : end + 1] == ")"
        out.append(-value if signed or bracketed else value)
    return out


def stated_currencies(text: str) -> set[str]:
    """The currencies a text writes: ISO 4217 codes in capitals and the symbols € £ ₹ (`$` and
    `¥` are shared by several currencies and never read)."""
    out = {code for code in _CODE.findall(text) if validate_currency(code, tradable=True).ok}
    out.update(code for symbol, code in _SYMBOLS.items() if symbol in text)
    return out


def _quotes(offer: Offer) -> list[str]:
    return [e.quote for e in offer.evidence if e.quote]


def check_written_currency(offers: dict[str, Offer], path: str = "currency") -> list[Gap]:
    """A currency read from the source is kept only when one of its quotes writes it (a code or
    an unambiguous symbol): "dollars" or `$` is never taken for USD. Mutates `offers`."""
    offer = offers.get(path)
    if offer is None or any(offer.value in stated_currencies(q) for q in _quotes(offer)):
        return []
    del offers[path]
    return [Gap(path, "invalid_value")]


_NOTE_WORDS = {"credit": re.compile(r"\bcredit", re.I), "debit": re.compile(r"\bdebit", re.I)}


def check_note_kind(offers: dict[str, Offer], path: str = "kind") -> list[Gap]:
    """A credit or debit note only when a quote writes that word and not the other one: the
    direction of the money is never inferred. Mutates `offers`."""
    offer = offers.get(path)
    if offer is None:
        return []
    word = _NOTE_WORDS.get(offer.value)
    other = [p for k, p in _NOTE_WORDS.items() if k != offer.value]
    if word is not None and any(
        word.search(q) and not any(o.search(q) for o in other) for q in _quotes(offer)
    ):
        return []
    del offers[path]
    return [Gap(path, "invalid_value")]


def check_amounts(spec: KindSpec, offers: dict[str, Offer], form_currency: str | None) -> list[Gap]:
    """The guard on amounts read from the source (#697), for the kind's amount paths, in order:

    1. a value or quote that holds bank details -> `invalid_value`;
    2. no quote writes a number equal to the value (sign and separators as written) ->
       `amount_not_in_quote`;
    3. a quote writes a currency other than the form's (when the form's is known) ->
       `currency_mismatch`;
    4. kept: confidence capped at `AMOUNT_CONFIDENCE_CAP`, marked `from_source`.

    Mutates `offers`."""
    patterns = spec.amount_patterns()
    form = form_currency.strip().upper() if form_currency else None
    gaps: list[Gap] = []
    for path, offer in list(offers.items()):
        if generic(path) not in patterns:
            continue
        quotes = _quotes(offer)
        if has_bank_details(offer.value) or any(has_bank_details(q) for q in quotes):
            del offers[path]
            gaps.append(Gap(path, "invalid_value"))
            continue
        try:
            value = Decimal(offer.value)
        except InvalidOperation:
            value = None
        if value is None or not any(value in stated_amounts(q) for q in quotes):
            del offers[path]
            gaps.append(Gap(path, "amount_not_in_quote"))
            continue
        if form is not None and any(stated_currencies(q) - {form} for q in quotes):
            del offers[path]
            gaps.append(Gap(path, "currency_mismatch"))
            continue
        offers[path] = replace(
            offer,
            confidence=round(min(offer.confidence, AMOUNT_CONFIDENCE_CAP), 4),
            from_source=True,
        )
    return gaps


def check_tax_ids(
    offers: dict[str, Offer], current: Mapping[str, JsonValue] | None, limit: int
) -> list[Gap]:
    """Each drafted tax id checked by the country's pack: INVALID drops both paths; otherwise the
    offered value and type are the pack's normalised ones. Mutates `offers`."""
    gaps: list[Gap] = []
    country = prefer_current(current, offers, "country")
    for n in range(limit):
        tp, vp = f"tax_ids.{n}.type", f"tax_ids.{n}.value"
        if tp not in offers and vp not in offers:
            continue
        type_code = prefer_current(current, offers, tp)
        raw = prefer_current(current, offers, vp)
        if not isinstance(type_code, str) or not isinstance(raw, str):
            continue
        result = assess_tax_id(country if isinstance(country, str) else None, type_code, raw)
        if not result.ok:
            for p in (tp, vp):
                if offers.pop(p, None) is not None:
                    gaps.append(Gap(p, "tax_id_invalid"))
            continue
        if tp in offers:
            offers[tp] = replace(offers[tp], value=result.type)
        if vp in offers:
            offers[vp] = replace(offers[vp], value=result.value, display=result.value)
    return gaps


# ---------------------------------------------------------------- the form's schema


def _set(payload: dict[str, JsonValue], path: str, value: JsonValue) -> bool:
    parts = _segments(path)
    node: JsonValue = payload
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        nxt = None if last else parts[i + 1]
        blank: JsonValue = None if last else ([] if nxt is not None and nxt.isdigit() else {})
        if isinstance(node, dict):
            if last:
                node[part] = value
                return True
            if node.get(part) is None:
                node[part] = _copy.copy(blank)
            node = node[part]
        elif isinstance(node, list) and part.isdigit():
            index = int(part)
            while len(node) <= index:
                node.append(None if nxt is None else ([] if nxt.isdigit() else {}))
            if last:
                node[index] = value
                return True
            if node[index] is None:
                node[index] = _copy.copy(blank)
            node = node[index]
        else:
            return False
    return False  # pragma: no cover - the loop always returns on the last part


def _related(loc: str, path: str) -> bool:
    """The error is on this path, on a parent of it, or inside it (segment-wise)."""
    return loc == path or path.startswith(loc + ".") or loc.startswith(path + ".")


def merge_and_validate(
    schema: type[BaseModel], current: Mapping[str, JsonValue] | None, offers: Iterable[Offer]
) -> tuple[list[Offer], list[Gap]]:
    """`current` + the offered values validated by the create schema: an error located on an
    offered path (or a parent of one) drops those offers to `invalid_value`; other errors are the
    person's to fix and are ignored."""
    kept = list(offers)
    gaps: list[Gap] = []
    for _ in range(MAX_VALIDATION_PASSES):
        payload = _copy.deepcopy(dict(current or {}))
        placed: list[Offer] = []
        for o in kept:
            if _set(payload, o.path, o.value):
                placed.append(o)
            else:
                gaps.append(Gap(o.path, "invalid_value"))
        kept = placed
        try:
            schema.model_validate(payload)
            break
        except ValidationError as exc:
            locs = [".".join(str(x) for x in e["loc"]) for e in exc.errors()]
        bad = {o.path for o in kept for loc in locs if loc and _related(loc, o.path)}
        if not bad:
            break
        gaps.extend(Gap(p, "invalid_value") for p in sorted(bad))
        kept = [o for o in kept if o.path not in bad]
    return kept, gaps


def form_paths(spec: KindSpec) -> list[str]:
    """Every concrete form path of the kind (for checks and tests)."""
    out: list[str] = []
    for pattern, _ in spec.form_fields:
        out.extend(expand(pattern, spec.list_limits))
    return out


__all__ = [
    "AMOUNT_CONFIDENCE_CAP",
    "Evidence",
    "Gap",
    "Offer",
    "Reading",
    "SourceBlock",
    "check_amounts",
    "check_generated",
    "check_note_kind",
    "check_tax_ids",
    "check_written_currency",
    "clean_phone",
    "form_paths",
    "generic",
    "is_filled",
    "locate",
    "lookup",
    "merge_and_validate",
    "parse_multiline",
    "parse_value",
    "quote_found",
    "read",
    "read_vision",
    "stated_amounts",
    "stated_currencies",
    "stated_facts",
    "stated_links",
    "stated_numbers",
    "verify",
]
