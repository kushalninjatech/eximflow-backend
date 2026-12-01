"""PII redaction before text reaches a model (BUILD_PROMPT §7 PII policy).

Bank account numbers, IBANs and payment card numbers are replaced unless the task is allowed to
read them (`allow_bank_details` in tasks.yaml — e.g. reading a payment advice). Matching is
deliberately broad: a false positive costs a little context, a false negative leaks an account.
SWIFT/BIC codes identify banks, not accounts, and are kept (document checks need them).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

IBAN_MARK = "[IBAN REDACTED]"
ACCOUNT_MARK = "[ACCOUNT NUMBER REDACTED]"
CARD_MARK = "[CARD NUMBER REDACTED]"

# Country code, check digits, then 11-30 alphanumerics, optionally grouped by spaces/hyphens.
_IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?:[ \-]?[A-Z0-9]){11,30})\b", re.IGNORECASE)
_ACCOUNT_WORDS = (
    r"account|acct|a/c|ac\.? ?no|acc\.? ?no|accno|beneficiary|kontonummer|konto|cuenta|conta"
    r"|compte|rekening|numero de cuenta|número de cuenta|खाता|حساب|账户|账号|口座"
)
_ACCOUNT = re.compile(
    rf"(?P<label>(?<!\w)(?:{_ACCOUNT_WORDS})(?!\w)[^\d\n]{{0,30}}?)(?P<number>\d(?:[ \-]?\d){{5,19}})",
    re.IGNORECASE,
)
_CARD = re.compile(r"\b(\d(?:[ \-]?\d){12,18})\b")


@dataclass(frozen=True)
class RedactionResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def redacted(self) -> bool:
        return bool(self.counts)


def _iban_valid(candidate: str) -> bool:
    compact = re.sub(r"[ \-]", "", candidate).upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    digits = "".join(str(int(c, 36)) for c in rearranged)
    return int(digits) % 97 == 1


def _luhn_valid(candidate: str) -> bool:
    digits = [int(c) for c in candidate if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact_text(text: str) -> RedactionResult:
    counts: Counter[str] = Counter()

    def iban(m: re.Match[str]) -> str:
        # The pattern is greedy and may swallow a following word ("... 0130 00 OR"); take the
        # longest prefix that passes the mod-97 check.
        candidate = m.group(1)
        for end in range(len(candidate), 14, -1):
            if candidate[end - 1] in " -":
                continue
            if _iban_valid(candidate[:end]):
                counts["iban"] += 1
                return IBAN_MARK + candidate[end:]
        return m.group(0)

    def account(m: re.Match[str]) -> str:
        counts["account_number"] += 1
        return m.group("label") + ACCOUNT_MARK

    def card(m: re.Match[str]) -> str:
        if _luhn_valid(m.group(1)):
            counts["card_number"] += 1
            return CARD_MARK
        return m.group(0)

    out = _IBAN.sub(iban, text)
    out = _ACCOUNT.sub(account, out)
    out = _CARD.sub(card, out)
    return RedactionResult(out, dict(counts))
