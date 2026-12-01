"""Small text helpers shared by search code."""

from __future__ import annotations

import unicodedata

# Letters NFKD does not decompose into an ASCII base letter.
_SPECIAL = str.maketrans(
    {
        "ø": "o",
        "Ø": "O",
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "ß": "ss",
        "đ": "d",
        "Đ": "D",
        "ł": "l",
        "Ł": "L",
        "\u0131": "i",  # dotless i (Turkish)
        "þ": "th",
        "Þ": "Th",
        "ð": "d",
        "Ð": "D",
    }
)


def ascii_fold(value: str) -> str:
    """'Göteborg' -> 'Goteborg', 'Østerby' -> 'Osterby'. Characters with no ASCII form are dropped."""
    decomposed = unicodedata.normalize("NFKD", value.translate(_SPECIAL))
    return decomposed.encode("ascii", "ignore").decode("ascii")
