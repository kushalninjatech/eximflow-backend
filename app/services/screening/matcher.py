"""Deterministic name matching for screening (ADR 0234 §4). Pure: no I/O, no model (hard rule 6).

`score(query, candidate)` compares two normalised names and returns 0..1:

- **1.0** when the names are the same after normalisation, in any word order, or the same once
  spaces are removed ("Petro Trade" / "Petrotrade").
- Two adjacent tokens that the other name writes as one word are joined first ("Petro Trade" /
  "Petrotrade Kolvex").
- Otherwise tokens are paired one to one, each with its best unused partner: equal (1.0), close
  in spelling (Jaro-Winkler ≥ 0.90 for tokens of 4+ letters) or the same consonant skeleton with a
  Jaro-Winkler ≥ 0.80 (0.92: Mohammed / Muhammad). Generic business words weigh 0.25.
  - **Dice**: 2 * matched weight / (query weight + candidate weight). Word order never matters.
  - **Containment**: when at least two distinctive tokens pair up and one name is wholly inside
    the other ("Acme Petrochemical" in "Acme Petrochemical Industries Kish"), 0.90 * coverage.
  The score is the larger of the two.

`classify` turns a score into a match type; below `POSSIBLE_AT` there is no match. A weak alias
counts only when the names are the same after normalisation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from app.core.screening_constants import AliasStrength, MatchType
from app.services.screening.names import NormalisedName, skeleton, weight

EXACT: Final = 1.0
STRONG_AT: Final = 0.92
POSSIBLE_AT: Final = 0.85
CONTAINMENT_FACTOR: Final = 0.90
TOKEN_JW_AT: Final = 0.90
SKELETON_JW_AT: Final = 0.80
SKELETON_SIM: Final = 0.92
# Tokens this short pair only when equal ("abc" vs "abd" are different companies).
MIN_FUZZY_LEN: Final = 4


@dataclass(frozen=True)
class Score:
    value: float
    match_type: MatchType | None


def jaro_winkler(a: str, b: str, *, prefix_scale: float = 0.1) -> float:
    """Jaro-Winkler similarity (Winkler 1990), common prefix up to 4 characters."""
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    window = max(max(la, lb) // 2 - 1, 0)
    a_flags = [False] * la
    b_flags = [False] * lb
    matches = 0
    for i, ch in enumerate(a):
        lo, hi = max(0, i - window), min(lb, i + window + 1)
        for j in range(lo, hi):
            if not b_flags[j] and b[j] == ch:
                a_flags[i] = b_flags[j] = True
                matches += 1
                break
    if not matches:
        return 0.0
    a_seq = [ch for ch, f in zip(a, a_flags, strict=True) if f]
    b_seq = [ch for ch, f in zip(b, b_flags, strict=True) if f]
    transpositions = sum(x != y for x, y in zip(a_seq, b_seq, strict=True)) / 2
    jaro = (matches / la + matches / lb + (matches - transpositions) / matches) / 3
    prefix = 0
    for x, y in zip(a[:4], b[:4], strict=False):
        if x != y:
            break
        prefix += 1
    return jaro + prefix * prefix_scale * (1 - jaro)


def token_similarity(a: str, b: str) -> float:
    """1.0 equal; the Jaro-Winkler value when close in spelling; 0.92 for the same skeleton
    with a Jaro-Winkler ≥ 0.80; else 0."""
    if a == b:
        return 1.0
    if len(a) < MIN_FUZZY_LEN or len(b) < MIN_FUZZY_LEN:
        return 0.0
    if a.isdigit() or b.isdigit():
        return 0.0
    jw = jaro_winkler(a, b)
    if jw >= TOKEN_JW_AT:
        return jw
    sa, sb = skeleton(a), skeleton(b)
    if sa is not None and sa == sb and jw >= SKELETON_JW_AT:
        return SKELETON_SIM
    return 0.0


def _pairs(query: tuple[str, ...], candidate: tuple[str, ...]) -> list[tuple[str, str, float]]:
    """One-to-one pairing, best similarity first (ties: heavier token, then input order)."""
    options = [
        (sim, weight(q), -qi, -ci, q, c)
        for qi, q in enumerate(query)
        for ci, c in enumerate(candidate)
        if (sim := token_similarity(q, c)) > 0
    ]
    options.sort(reverse=True)
    used_q: set[int] = set()
    used_c: set[int] = set()
    out: list[tuple[str, str, float]] = []
    for sim, _w, nqi, nci, q, c in options:
        if -nqi in used_q or -nci in used_c:
            continue
        used_q.add(-nqi)
        used_c.add(-nci)
        out.append((q, c, sim))
    return out


def merge_compounds(tokens: tuple[str, ...], other: tuple[str, ...]) -> tuple[str, ...]:
    """Join two adjacent tokens that the other name writes as one word ("petro trade" against
    "petrotrade"), so a compound pairs as one token."""
    words = set(other)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if i + 1 < len(tokens) and tokens[i] + tokens[i + 1] in words:
            out.append(tokens[i] + tokens[i + 1])
            i += 2
        else:
            out.append(tokens[i])
            i += 1
    return tuple(out)


def same_name(query: NormalisedName, candidate: NormalisedName) -> bool:
    if query.is_empty or candidate.is_empty:
        return False
    return query.sorted_text == candidate.sorted_text or query.joined == candidate.joined


def score(query: NormalisedName, candidate: NormalisedName) -> float:
    if query.is_empty or candidate.is_empty:
        return 0.0
    if same_name(query, candidate):
        return EXACT
    q_tokens = merge_compounds(query.tokens, candidate.tokens)
    c_tokens = merge_compounds(candidate.tokens, q_tokens)
    pairs = _pairs(q_tokens, c_tokens)
    if not pairs:
        return 0.0
    w_q = sum(weight(t) for t in q_tokens)
    w_c = sum(weight(t) for t in c_tokens)
    matched = sum(min(weight(q), weight(c)) * sim for q, c, sim in pairs)
    dice = 2 * matched / (w_q + w_c)
    distinctive_pairs = [p for p in pairs if weight(p[0]) == 1.0 and weight(p[1]) == 1.0]
    contained = 0.0
    if len(distinctive_pairs) >= 2:
        coverage = max(matched / w_q, matched / w_c)
        contained = CONTAINMENT_FACTOR * min(coverage, 1.0)
    # Never 1.0 unless the names are the same: 1.0 means "exact" to a reviewer.
    return min(max(dice, contained), 0.999)


def classify(value: float) -> MatchType | None:
    if value >= EXACT:
        return MatchType.EXACT
    if value >= STRONG_AT:
        return MatchType.STRONG
    if value >= POSSIBLE_AT:
        return MatchType.POSSIBLE
    return None


def compare(query: NormalisedName, candidate: NormalisedName, *, strength: AliasStrength) -> Score:
    """The match between a party's name and one listed name, or `Score(…, None)`."""
    if strength is AliasStrength.WEAK:
        exact = same_name(query, candidate)
        return Score(EXACT if exact else 0.0, MatchType.EXACT if exact else None)
    value = score(query, candidate)
    return Score(value, classify(value))
