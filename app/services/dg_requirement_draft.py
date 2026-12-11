"""Resolvers of the `product_dg` and `party_document_requirements` draft kinds (ADR 0456; #695).

Every dangerous-goods fact is read from the source (an SDS section 14), never filled from the DG
list or a model's knowledge: code parses what was read, keeps a value only when a verified quote
itself writes it, and checks UN number, class and packing group against the DG list
(`check_dg_consistency`). A buyer's document requirement gets its `document_type_code` from our
document catalogue (`copy.DOCUMENT_TYPES`), its legalisation from the `Legalisation` words the quote
writes, and whole numbers for counts and lead time. Each function runs after the paths the person
filled were dropped from the offers (lesson s11) and reads the person's value first
(`checks.prefer_current`). They mutate `offers` and return the gaps. Pure: no database.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from pydantic import JsonValue

from app.ai.drafts import checks
from app.ai.drafts.checks import Gap, MissingReason, Offer
from app.core import copy
from app.core.copy.draft_with_ai import AI_DRAFTS
from app.core.execution_constants import Legalisation
from app.validators.codes import ValidationCode
from app.validators.dg import (
    DgTable,
    check_dg_consistency,
    normalize_hazard_class,
    normalize_packing_group,
    normalize_un_number,
)

# ---------------------------------------------------------------- shared


def _quotes(offer: Offer) -> list[str]:
    return [e.quote for e in offer.evidence if e.quote]


def _quoted(offer: Offer, pattern: re.Pattern[str]) -> bool:
    """A quote of the offer's evidence writes the value (the model's value alone is not trusted)."""
    return any(pattern.search(q) for q in _quotes(offer))


def _drop(offers: dict[str, Offer], path: str, reason: MissingReason, gaps: list[Gap]) -> None:
    if offers.pop(path, None) is not None:
        gaps.append(Gap(path, reason))


def _text(value: JsonValue) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


# ---------------------------------------------------------------- product_dg


def _digits(un: str) -> str:
    return un.removeprefix("UN")


def _class_pattern(cls: str) -> re.Pattern[str]:
    """The class written after "class", "division" or "risk" ("Class 8, PG 3" never quotes 3)."""
    return re.compile(
        rf"\b(?:class|division|div\.|risk)\W{{0,3}}{re.escape(cls)}(?![\dA-Za-z]|\.\d)",
        re.IGNORECASE,
    )


_ARABIC_PG = {"I": "1", "II": "2", "III": "3"}


def _pg_pattern(pg: str) -> re.Pattern[str]:
    arabic = _ARABIC_PG[pg]
    return re.compile(
        rf"(?<![A-Za-z]){pg}(?![A-Za-z])|(?:PG|group)\W{{0,3}}{arabic}(?!\d)", re.IGNORECASE
    )


_TEMPERATURE = re.compile(
    # A sign only when it touches the digits (an en dash or a spaced dash is punctuation); the
    # unit is a lone C or F (the F of an EmS code like "F-E" is not one).
    r"(?<![\d.,])(?P<n>[-\u2212]?\d+(?:[.,]\d+)?)\s*(?:°|º|deg\.?\s*|degrees\s+)?(?P<u>[CF])(?![A-Za-z-])",
    re.IGNORECASE,
)
_HUNDREDTH = Decimal("0.01")


def _flash_point(offer: Offer) -> tuple[str, str] | None:
    """The flash point in °C (value, display) when a quote writes the read number with its unit;
    a °F figure is converted by code. None when no quote writes it with a unit."""
    try:
        read = Decimal(offer.value)
    except InvalidOperation:
        return None
    for quote in _quotes(offer):
        for m in _TEMPERATURE.finditer(quote):
            raw = re.sub(r"\s", "", m.group("n")).replace("\u2212", "-")
            try:
                number = Decimal(raw.replace(",", "."))
            except InvalidOperation:
                continue
            if number != read:
                continue
            if m.group("u").upper() == "C":
                return offer.value, f"{offer.value} °C"
            celsius = ((number - 32) * 5 / 9).quantize(_HUNDREDTH, rounding=ROUND_HALF_UP)
            text = f"{celsius.normalize():f}"
            if text == "-0":
                text = "0"
            shown = AI_DRAFTS["flash_point_converted"].format(
                celsius=text, fahrenheit=f"{number.normalize():f}"
            )
            return text, shown
    return None


def _parse_dg(offers: dict[str, Offer], gaps: list[Gap]) -> None:
    """Each DG value in its canonical form, kept only when a verified quote writes it."""
    un = offers.get("un_number")
    if un is not None:
        result = normalize_un_number(un.value)
        digits = _digits(result.value) if result.value else None
        if digits is None or not _quoted(un, re.compile(rf"(?<!\d){digits}(?!\d)")):
            _drop(offers, "un_number", "invalid_value", gaps)
        else:
            offers["un_number"] = replace(un, value=digits, display=f"UN {digits}")
    for path in [p for p in offers if p == "imdg_class" or p.startswith("subsidiary_risks.")]:
        offer = offers[path]
        cls = normalize_hazard_class(offer.value).value
        if cls is None or not _quoted(offer, _class_pattern(cls)):
            _drop(offers, path, "invalid_value", gaps)
        else:
            offers[path] = replace(offer, value=cls, display=cls)
    pg = offers.get("packing_group")
    if pg is not None:
        group = normalize_packing_group(pg.value).value
        if group is None or not _quoted(pg, _pg_pattern(group)):
            _drop(offers, "packing_group", "invalid_value", gaps)
        else:
            offers["packing_group"] = replace(pg, value=group, display=group)
    flash = offers.get("flash_point_c")
    if flash is not None:
        found = _flash_point(flash)
        if found is None:
            _drop(offers, "flash_point_c", "invalid_value", gaps)
        else:
            offers["flash_point_c"] = replace(flash, value=found[0], display=found[1])


def dg_values(
    offers: dict[str, Offer], current: Mapping[str, JsonValue] | None, table: DgTable
) -> list[Gap]:
    """Parse the DG values, then check them against the DG list with the person's UN number and
    class first. An unknown UN number offers neither class nor packing group; a class or packing
    group the list does not give that UN number is `invalid_value`."""
    gaps: list[Gap] = []
    _parse_dg(offers, gaps)
    raw_un = _text(checks.prefer_current(current, offers, "un_number"))
    un = normalize_un_number(raw_un).value if raw_un else None
    if un is None:
        return gaps  # no UN number anywhere: nothing to check against the list
    entries = table.lookup(un)
    if not entries:
        for path in ("un_number", "imdg_class", "packing_group"):
            _drop(offers, path, "un_number_unknown", gaps)
        return gaps
    raw_cls = _text(checks.prefer_current(current, offers, "imdg_class"))
    cls = normalize_hazard_class(raw_cls).value if raw_cls else None
    raw_pg = _text(checks.prefer_current(current, offers, "packing_group"))
    pg = normalize_packing_group(raw_pg).value if raw_pg else None
    candidates = list(entries)
    if cls is not None:
        verdict = check_dg_consistency(un, cls, pg, table)
        if verdict.code is ValidationCode.DG_CLASS_MISMATCH:
            _drop(offers, "imdg_class", "invalid_value", gaps)
        else:
            # The entries of that class ('1.4' matches '1.4G', as `check_dg_consistency` does).
            same = [
                e
                for e in entries
                if e.hazard_class == cls or (len(cls) == 3 and e.hazard_class.startswith(cls))
            ]
            candidates = same or candidates
    if "packing_group" in offers and pg is not None:
        allowed = frozenset().union(*(e.packing_groups for e in candidates))
        if pg not in allowed:
            _drop(offers, "packing_group", "invalid_value", gaps)
    return gaps


# ---------------------------------------------------------------- party_document_requirements

# Short names buyers use for a catalogue document whose catalogue name carries a qualifier.
DOCUMENT_ALIASES: dict[str, str] = {
    "certificate of origin": "COO",
    "non-preferential certificate of origin": "COO",
    "preferential certificate of origin": "COO_PREF",
    "fumigation certificate": "FUMIG",
    "bill of exchange": "DRAFT",
    "material safety data sheet": "SDS",
}
# Codes that are also plain words: "Draft" or "Other" written by a buyer is not the code.
WORD_CODES = frozenset({"DRAFT", "OTHER", "HEALTH", "HALAL", "QUOTATION"})
_QUALIFIER = re.compile(r"\s*\([^)]*\)\s*$")


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def document_code(name: str, catalogue: Mapping[str, str]) -> str | None:
    """The catalogue code a document name means: the code itself (not a word code), a catalogue name, a known short
    name, else a catalogue name without its bracketed qualifier when exactly one has it. When two
    codes share a name (`SDS`, `MSDS`), the first in the catalogue is the one."""
    key = _fold(name)
    code = name.strip().upper().replace(" ", "_")
    if code in catalogue and code not in WORD_CODES:
        return code
    by_name: dict[str, str] = {}
    for k, v in catalogue.items():
        by_name.setdefault(_fold(v), k)  # two codes with one name: the catalogue's first
    if key in by_name:
        return by_name[key]
    alias = DOCUMENT_ALIASES.get(key)
    if alias is not None and alias in catalogue:
        return alias
    base = [k for k, v in catalogue.items() if _fold(_QUALIFIER.sub("", v)) == key]
    return base[0] if len(base) == 1 else None


_LEGALISATION_WORDS: tuple[tuple[Legalisation, tuple[str, ...]], ...] = (
    (
        Legalisation.NONE,
        (
            "NO LEGALISATION",
            "NO LEGALIZATION",
            "NOT LEGALISED",
            "NOT LEGALIZED",
            "LEGALISATION NOT REQUIRED",
            "LEGALIZATION NOT REQUIRED",
        ),
    ),
    (Legalisation.CHAMBER_OF_COMMERCE, ("CHAMBER",)),
    (Legalisation.APOSTILLE, ("APOSTILLE",)),
    (Legalisation.EMBASSY, ("EMBASSY",)),
    (Legalisation.CONSULATE, ("CONSULATE", "CONSULAR")),
    (Legalisation.NOTARY, ("NOTARY", "NOTARISED", "NOTARIZED", "NOTARIAL")),
)


def _words_in(text: str, words: Iterable[str]) -> bool:
    upper = " ".join(text.upper().replace("_", " ").split())
    return any(w in upper for w in words)


def legalisation_of(offer: Offer) -> list[Legalisation]:
    """Every `Legalisation` both the read value and a quote of its evidence name."""
    return [
        how
        for how, words in _LEGALISATION_WORDS
        if _words_in(offer.value, words) and any(_words_in(q, words) for q in _quotes(offer))
    ]


_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_COUNTS = ("originals", "copies", "lead_time_days")


def _whole(offer: Offer) -> int | None:
    """The read count when it is a whole number a quote writes (digits or a word up to twelve)."""
    try:
        number = Decimal(offer.value)
    except InvalidOperation:
        return None
    if number != number.to_integral_value() or number < 0:
        return None
    n = int(number)
    words = [w for w, v in _NUMBER_WORDS.items() if v == n]
    pattern = rf"(?<![\d.,]){n}(?![\d]|[.,]\d)"
    if words:
        pattern += rf"|\b{words[0]}\b"
    return n if _quoted(offer, re.compile(pattern, re.IGNORECASE)) else None


def requirement_values(
    offers: dict[str, Offer], current: Mapping[str, JsonValue] | None
) -> list[Gap]:
    """`document_type_code` from the catalogue (the name must be what a quote writes), the
    legalisation the quote names, and whole-number counts. `current` was applied already: the
    person's filled paths are not in `offers`."""
    del current  # the person's paths were dropped before; nothing here depends on another path
    gaps: list[Gap] = []
    doc = offers.get("document_type_code")
    if doc is not None:
        if not any(checks.quote_found(doc.value, q) for q in _quotes(doc)):
            _drop(offers, "document_type_code", "invalid_value", gaps)
        else:
            code = document_code(doc.value, copy.DOCUMENT_TYPES)
            if code is None:
                _drop(offers, "document_type_code", "document_type_unknown", gaps)
            else:
                offers["document_type_code"] = replace(
                    doc, value=code, display=copy.DOCUMENT_TYPES[code]
                )
    how = offers.get("legalisation")
    if how is not None:
        found = legalisation_of(how)
        if len(found) == 1:
            offers["legalisation"] = replace(
                how, value=found[0].value, display=copy.LEGALISATION_LABELS[found[0].value]
            )
        else:  # who legalises it is not written, or several are: the person picks
            _drop(offers, "legalisation", "invalid_value" if found else "not_stated", gaps)
    for path in _COUNTS:
        o = offers.get(path)
        if o is None:
            continue
        n = _whole(o)
        if n is None:
            _drop(offers, path, "invalid_value", gaps)
        else:
            offers[path] = replace(o, value=str(n), display=str(n))
    return gaps
