"""A buyer's layout switches and the amount in words (ADR 0358, ticket #311).

`LayoutOptions` is the typed form of a buyer variant's six switches; its defaults are what built-in
templates always did, so a document without a variant renders byte for byte as before.
`amount_in_words` is deterministic and English only: other languages return None (and the document
records `amount_in_words_unavailable`).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from pydantic import BaseModel, ConfigDict

from app.services.compose.formatting import currency_digits, integer_in_words, round_money
from app.validators.iso import currency as iso_currency

UNAVAILABLE_NOTE: Final = "amount_in_words_unavailable"
WORDING_SLOTS: Final = ("declaration", "payment_note", "marks_note", "footer")


class LayoutOptions(BaseModel):
    """Which columns and blocks a built-in template prints. Defaults = today's behaviour."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    show_hs_codes: bool = True
    show_net_weight: bool = True
    show_origin_per_line: bool = False
    show_unit_prices: bool = False  # the packing list only; CI and PI always print prices
    show_buyer_po: bool = True
    amount_in_words: bool = False


# Major and minor unit names for the currencies trade documents most often carry. Any other
# currency prints its ISO name and "MINOR UNITS".
_NAMES: Final[dict[str, tuple[str, str]]] = {
    "USD": ("US DOLLARS", "CENTS"),
    "EUR": ("EUROS", "CENTS"),
    "GBP": ("POUNDS STERLING", "PENCE"),
    "AED": ("UAE DIRHAMS", "FILS"),
    "INR": ("INDIAN RUPEES", "PAISE"),
    "AUD": ("AUSTRALIAN DOLLARS", "CENTS"),
    "CAD": ("CANADIAN DOLLARS", "CENTS"),
    "SGD": ("SINGAPORE DOLLARS", "CENTS"),
    "HKD": ("HONG KONG DOLLARS", "CENTS"),
    "CHF": ("SWISS FRANCS", "RAPPEN"),
    "JPY": ("JAPANESE YEN", "SEN"),
    "CNY": ("CHINESE YUAN", "FEN"),
    "SAR": ("SAUDI RIYALS", "HALALAS"),
    "ZAR": ("SOUTH AFRICAN RAND", "CENTS"),
}


def _names(code: str) -> tuple[str, str]:
    if code in _NAMES:
        return _NAMES[code]
    found = iso_currency(code)
    return (found.name.upper() if found else code), "MINOR UNITS"


def amount_in_words(amount: Decimal, currency: str, language: str = "en") -> str | None:
    """`US DOLLARS ONE HUNDRED FOUR THOUSAND AND CENTS FIFTY ONLY`, or None when `language` has no
    number-to-words yet (TODO(#311 follow-up, E06/E14): other languages). The amount is rounded
    like every printed amount (half up, the currency's minor unit); the minor part is always
    printed, `ZERO` included, so nothing can be appended to it; a currency without a minor unit
    prints none."""
    if language.split("-", 1)[0].lower() != "en":
        return None
    if amount < 0:
        raise ValueError("amounts in words are never negative")
    rounded = round_money(amount, currency)
    digits = currency_digits(currency)
    whole = int(rounded)
    major, minor = _names(currency)
    text = f"{major} {integer_in_words(whole)}"
    if digits:
        fraction = int((rounded - whole).scaleb(digits))
        text += f" AND {minor} {integer_in_words(fraction)}"
    return f"{text} ONLY"
