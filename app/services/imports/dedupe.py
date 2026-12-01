"""Duplicate detection for imported parties and products: tax id, email domain, fuzzy name.

Safer for customer data: a duplicate is reported and left alone (never merged or overwritten);
the person decides. Name matches only count within the same country, because "Global Trading LLC"
in Dubai and in Mumbai are different companies.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.core.text import ascii_fold
from app.packs.base import normalize_tax_id
from app.services.intake.screening import FREE_MAIL_DOMAINS

NAME_THRESHOLD = 0.92

# Legal-form words that don't distinguish companies (many jurisdictions).
LEGAL_FORMS = frozenset(
    {
        "ltd", "limited", "llc", "inc", "incorporated", "corp", "corporation", "co", "company",
        "gmbh", "ag", "kg", "ohg", "ug", "sa", "sarl", "sas", "srl", "spa", "bv", "nv", "plc",
        "pvt", "private", "pte", "pty", "llp", "lp", "fze", "fzc", "fzco", "fzllc", "est",
        "establishment", "the", "and", "ve", "y", "et", "und", "sl", "sae", "jsc", "ojsc",
        "pjsc", "kk", "oy", "ab", "as", "aps", "spzoo", "sp", "zoo", "ltda", "cia", "eireli",
    }
)  # fmt: skip


def normalize_name(name: str) -> str:
    # Dots go first so "G.m.b.H." and "S.A." collapse to their legal-form words.
    text = ascii_fold(name).casefold().replace("&", " and ").replace(".", "")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    tokens = [t for t in text.split() if t not in LEGAL_FORMS]
    return " ".join(tokens)


def name_similarity(a: str, b: str) -> float:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    direct = SequenceMatcher(None, na, nb).ratio()
    sorted_a, sorted_b = " ".join(sorted(na.split())), " ".join(sorted(nb.split()))
    tokens = SequenceMatcher(None, sorted_a, sorted_b).ratio()
    compact = SequenceMatcher(None, na.replace(" ", ""), nb.replace(" ", "")).ratio()
    return max(direct, tokens, compact)


def business_domain(email_or_domain: str | None) -> str | None:
    if not email_or_domain:
        return None
    domain = email_or_domain.rsplit("@", 1)[-1].strip().lower().removeprefix("www.")
    if "." not in domain or domain in FREE_MAIL_DOMAINS:
        return None
    return domain


@dataclass(frozen=True, slots=True)
class PartyKey:
    """What dedupe compares: an existing party, or a row about to be imported."""

    id: uuid.UUID | None
    legal_name: str
    country: str | None
    tax_ids: tuple[str, ...]
    domains: tuple[str, ...]


def party_key(
    *,
    id: uuid.UUID | None,
    legal_name: str,
    country: str | None,
    tax_values: Iterable[str],
    domains: Iterable[str | None],
) -> PartyKey:
    return PartyKey(
        id=id,
        legal_name=legal_name,
        country=country,
        tax_ids=tuple(t for t in (normalize_tax_id(v) for v in tax_values) if len(t) >= 4),
        domains=tuple(d for d in (business_domain(x) for x in domains) if d),
    )


@dataclass(frozen=True, slots=True)
class Duplicate:
    of: PartyKey
    reason: str


def find_party_duplicate(candidate: PartyKey, existing: Sequence[PartyKey]) -> Duplicate | None:
    for other in existing:
        if set(candidate.tax_ids) & set(other.tax_ids):
            return Duplicate(other, "same tax id")
    for other in existing:
        if set(candidate.domains) & set(other.domains):
            return Duplicate(other, "same email domain")
    best: tuple[float, PartyKey] | None = None
    for other in existing:
        if candidate.country and other.country and candidate.country != other.country:
            continue
        score = name_similarity(candidate.legal_name, other.legal_name)
        if score >= NAME_THRESHOLD and (best is None or score > best[0]):
            best = (score, other)
    if best is not None:
        return Duplicate(best[1], f"similar name ({best[1].legal_name})")
    return None


@dataclass(frozen=True, slots=True)
class ProductKey:
    id: uuid.UUID | None
    sku: str
    name: str
    hs_code: str | None


def find_product_duplicate(
    candidate: ProductKey, existing: Sequence[ProductKey]
) -> tuple[ProductKey, str] | None:
    sku = candidate.sku.strip().upper()
    for other in existing:
        if other.sku.strip().upper() == sku:
            return other, "same SKU"
    for other in existing:
        same_hs = candidate.hs_code and other.hs_code and candidate.hs_code[:6] == other.hs_code[:6]
        if same_hs and name_similarity(candidate.name, other.name) >= 0.97:
            return other, f"same product ({other.sku})"
    return None
