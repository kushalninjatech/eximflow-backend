"""Local sparse vectors for hybrid search (ADR 0014).

Term frequencies over hashed tokens; the collection's sparse vector uses Qdrant's server-side IDF
modifier, which turns dot products into BM25-like scores. Tokens are NFKC-normalised, case-folded
word runs (any script), plus character bigrams for scripts written without spaces (CJK, Thai), so
document numbers, HS codes and container numbers match exactly.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter

from app.clients.vectors.base import SparseVector

HASH_SPACE = 1 << 24
_WORD = re.compile(r"\w+", re.UNICODE)
_NO_SPACE_SCRIPTS = re.compile(r"[฀-๿぀-ヿ㐀-鿿가-힯]")


def tokenize(text: str) -> list[str]:
    normalised = unicodedata.normalize("NFKC", text).casefold()
    tokens: list[str] = []
    for word in _WORD.findall(normalised):
        if _NO_SPACE_SCRIPTS.search(word) and len(word) > 2:
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
        else:
            tokens.append(word)
    return tokens


def token_index(token: str) -> int:
    digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big") % HASH_SPACE


def encode_sparse(text: str) -> SparseVector:
    counts: Counter[int] = Counter(token_index(t) for t in tokenize(text))
    indices = tuple(sorted(counts))
    return SparseVector(indices=indices, values=tuple(float(counts[i]) for i in indices))
