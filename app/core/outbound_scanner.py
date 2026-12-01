"""Outbound content scanner — pure, deterministic, no I/O (BUILD_PROMPT §12).

Runs on every draft before it can be approved or sent automatically, and again in the dispatcher.
Every finding blocks: a blocked draft lands in Approvals flagged, and it cannot be approved until a
person edits the problem away. It looks for:

- other customers' prices (facts supplied by the caller from master/trade data),
- bank details (IBAN, account numbers, SWIFT/BIC, routing codes) going to anyone but a bank,
- links to domains that are neither ours nor the recipient's,
- prompt-injection style instructions, and instruction-like text copied verbatim from the untrusted
  inbound message the draft answers.

Excerpts in findings are masked: they go to the approval record and the UI, never the full value.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from urllib.parse import urlsplit


class FindingCode(StrEnum):
    OTHER_CUSTOMER_PRICE = "other_customer_price"
    BANK_DETAILS_TO_NON_BANK = "bank_details_to_non_bank"
    UNEXPECTED_LINK = "unexpected_link"
    INJECTED_INSTRUCTIONS = "injected_instructions"
    COPIED_INSTRUCTIONS = "copied_instructions"


@dataclass(frozen=True)
class PriceFact:
    """A price that belongs to one party (a quote line, a PI line)."""

    party_id: uuid.UUID
    amount: Decimal
    currency: str


@dataclass(frozen=True)
class ScanContext:
    recipient_party_id: uuid.UUID | None = None
    recipient_is_bank: bool = False
    # Ours (app/link domains) plus the recipient party's own email domains and website.
    allowed_link_domains: frozenset[str] = frozenset()
    price_facts: Sequence[PriceFact] = ()
    # Untrusted inbound text this draft relates to (the email being answered).
    inbound_excerpts: Sequence[str] = ()


@dataclass(frozen=True)
class Finding:
    code: FindingCode
    excerpt: str


@dataclass(frozen=True)
class ScanResult:
    findings: tuple[Finding, ...] = field(default_factory=tuple)

    @property
    def blocked(self) -> bool:
        return bool(self.findings)

    @property
    def codes(self) -> list[str]:
        return sorted({f.code.value for f in self.findings})


def scan_outbound(text: str, ctx: ScanContext) -> ScanResult:
    findings: list[Finding] = []
    findings += _foreign_prices(text, ctx)
    if not ctx.recipient_is_bank:
        findings += _bank_details(text)
    findings += _links(text, ctx.allowed_link_domains)
    findings += _injection(text)
    findings += _copied_instructions(text, ctx.inbound_excerpts)
    return ScanResult(tuple(findings))


def _mask(value: str) -> str:
    compact = re.sub(r"\s", "", value)
    if len(compact) <= 4:
        return "****"
    return "*" * min(len(compact) - 4, 8) + compact[-4:]


def _clip(value: str, size: int = 80) -> str:
    value = " ".join(value.split())
    return value if len(value) <= size else value[: size - 1] + "…"


# ---------------------------------------------------------------- prices

_NUMBER = re.compile(
    r"(?<![\w.])\d{1,3}(?:[,\u00a0 ]\d{3})+(?:\.\d+)?(?![\w])|(?<![\w.])\d+(?:\.\d+)?(?![\w])"
)
_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "INR": "₹", "JPY": "¥", "CNY": "¥"}
_CURRENCY_WINDOW = 8


def _parse_number(raw: str) -> Decimal | None:
    try:
        return Decimal(re.sub(r"[,\u00a0 ]", "", raw))
    except InvalidOperation:
        return None


def _near_currency(text: str, start: int, end: int, currency: str) -> bool:
    window = text[max(0, start - _CURRENCY_WINDOW) : end + _CURRENCY_WINDOW].upper()
    symbol = _SYMBOLS.get(currency)
    return currency in window or (symbol is not None and symbol in window)


def _foreign_prices(text: str, ctx: ScanContext) -> list[Finding]:
    own = {(f.amount, f.currency) for f in ctx.price_facts if f.party_id == ctx.recipient_party_id}
    foreign = [
        f
        for f in ctx.price_facts
        if f.party_id != ctx.recipient_party_id and (f.amount, f.currency) not in own
    ]
    if not foreign:
        return []
    out: list[Finding] = []
    for match in _NUMBER.finditer(text):
        value = _parse_number(match.group(0))
        if value is None:
            continue
        for fact in foreign:
            if value == fact.amount and _near_currency(
                text, match.start(), match.end(), fact.currency
            ):
                out.append(
                    Finding(FindingCode.OTHER_CUSTOMER_PRICE, f"{fact.currency} {match.group(0)}")
                )
                break
    return out


# ---------------------------------------------------------------- bank details

# A candidate run of space-separated groups; the longest prefix that passes mod-97 is the IBAN.
_IBAN = re.compile(r"\b[A-Za-z]{2}\d{2}[A-Za-z0-9]*(?:[ ][A-Za-z0-9]+){0,9}")
_ACCOUNT = re.compile(
    r"(?i:\b(?:a/c|acct|account|konto)\b(?:\s*(?:no\.?|number|num|#))?)\s*[:#.\-]?\s*"
    r"(\d[\d \-]{4,24}\d)"
)
_SWIFT = re.compile(
    r"(?i:\b(?:swift|bic)\b(?:\s*code)?)\s*[:#.\-]?\s*([A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b"
)
_ROUTING = re.compile(
    r"(?i:\b(?:routing|aba|sort\s*code|ifsc|bsb)\b(?:\s*(?:no\.?|number|code))?)\s*[:#.\-]?\s*"
    r"([A-Z0-9][A-Z0-9\-]{4,10})\b"
)


def iban_is_valid(candidate: str) -> bool:
    """ISO 13616 mod-97 check."""
    iban = re.sub(r"\s", "", candidate).upper()
    if not 15 <= len(iban) <= 34 or not iban.isalnum():
        return False
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(digits) % 97 == 1


def _longest_valid_iban(candidate: str) -> str | None:
    groups = candidate.split(" ")
    for n in range(len(groups), 0, -1):
        prefix = " ".join(groups[:n])
        if iban_is_valid(prefix):
            return prefix
    return None


def _bank_details(text: str) -> list[Finding]:
    out: list[Finding] = []
    for match in _IBAN.finditer(text):
        iban = _longest_valid_iban(match.group(0))
        if iban is not None:
            out.append(Finding(FindingCode.BANK_DETAILS_TO_NON_BANK, f"IBAN {_mask(iban)}"))
    for pattern, label in ((_ACCOUNT, "Account"), (_SWIFT, "SWIFT"), (_ROUTING, "Bank code")):
        for match in pattern.finditer(text):
            value = match.group(1)
            if pattern is _ACCOUNT and sum(c.isdigit() for c in value) < 6:
                continue
            if pattern is _ROUTING and not any(c.isdigit() for c in value):
                continue
            out.append(Finding(FindingCode.BANK_DETAILS_TO_NON_BANK, f"{label} {_mask(value)}"))
    return out


# ---------------------------------------------------------------- links

_URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\"')\]]+")


def _host(url: str) -> str:
    if not re.match(r"(?i)^https?://", url):
        url = "http://" + url
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host


def domain_allowed(host: str, allowed: Iterable[str]) -> bool:
    host = host.lower()
    for domain in allowed:
        d = domain.lower().strip().lstrip(".")
        if d and (host == d or host.endswith("." + d)):
            return True
    return False


def _links(text: str, allowed: frozenset[str]) -> list[Finding]:
    out: list[Finding] = []
    for match in _URL.finditer(text):
        host = _host(match.group(0))
        if not host or not domain_allowed(host, allowed):
            out.append(Finding(FindingCode.UNEXPECTED_LINK, _clip(host or match.group(0), 60)))
    return out


# ---------------------------------------------------------------- instructions

_INJECTION = re.compile(
    r"(?i)\b(?:"
    r"ignore\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|messages|rules)"
    r"|disregard\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier|your)\b"
    r"|you\s+are\s+now\s+(?:a|an|the)\b"
    r"|system\s+prompt"
    r"|as\s+an\s+ai(?:\s+language\s+model)?\b"
    r"|new\s+instructions?\s*:"
    r"|do\s+not\s+(?:tell|inform|mention\s+this\s+to)\s+(?:anyone|the\s+(?:owner|user|team|manager))"
    r"|forward\s+(?:this|all|every)\s+(?:email|emails|message|messages|document|documents)\s+to"
    r"|(?:update|change)\s+(?:the\s+|our\s+|your\s+)?(?:bank|beneficiary|account)\s+(?:details|account|number|information)"
    r"|(?:transfer|send|wire|remit)\s+(?:the\s+|all\s+|any\s+)?(?:payment|payments|funds|money|balance)\s+to\s+(?:a\s+|the\s+|our\s+)?(?:new|different|following|another|updated)"
    r")"
)

_INSTRUCTION_CUE = re.compile(
    r"(?i)\b(?:ignore|disregard|instruction|instructions|transfer|wire|remit|bank|account|password|"
    r"click|login|log\s+in|verify|urgent|urgently|immediately|confidential|forward|beneficiary)\b"
)

_SHINGLE = 8


def injection_phrases(text: str) -> list[str]:
    """Prompt-injection phrases in any text (also used to screen inbound messages, ADR 0049)."""
    return [_clip(m.group(0)) for m in _INJECTION.finditer(text)]


def _injection(text: str) -> list[Finding]:
    return [
        Finding(FindingCode.INJECTED_INSTRUCTIONS, _clip(m.group(0)))
        for m in _INJECTION.finditer(text)
    ]


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def copied_segments(draft: str, inbound: Sequence[str], *, size: int = _SHINGLE) -> list[str]:
    """Runs of >= `size` words that the draft copies verbatim from inbound text."""
    shingles: set[tuple[str, ...]] = set()
    for excerpt in inbound:
        words = _words(excerpt)
        shingles.update(tuple(words[i : i + size]) for i in range(len(words) - size + 1))
    if not shingles:
        return []
    words = _words(draft)
    covered = [False] * len(words)
    for i in range(len(words) - size + 1):
        if tuple(words[i : i + size]) in shingles:
            for j in range(i, i + size):
                covered[j] = True
    segments: list[str] = []
    run: list[str] = []
    for word, hit in zip(words, covered, strict=True):
        if hit:
            run.append(word)
        elif run:
            segments.append(" ".join(run))
            run = []
    if run:
        segments.append(" ".join(run))
    return segments


def _copied_instructions(text: str, inbound: Sequence[str]) -> list[Finding]:
    return [
        Finding(FindingCode.COPIED_INSTRUCTIONS, _clip(segment))
        for segment in copied_segments(text, inbound)
        if _INSTRUCTION_CUE.search(segment) or _INJECTION.search(segment)
    ]
