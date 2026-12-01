"""Deterministic security screen for inbound messages (BUILD_PROMPT §8.1 step 2, §12).

Pure functions, no I/O. Four signals, each a `RiskHit` with the evidence that triggered it:

- **lookalike sender domain**: the sender's domain is not a known party domain but is confusingly
  close to one (hyphens or dots added or removed, TLD swapped, homoglyphs, IDN/punycode, one or two
  edits, a known name with a few extra characters);
- **bank-detail change** language, in English, Hinglish, Arabic (script and transliteration),
  Spanish, French, German, Portuguese, Turkish and Chinese;
- **urgency pressure** (deadlines, "immediately", secrecy) in the same languages;
- **risky attachments**: executables, scripts, macro-enabled Office files, double extensions,
  executable MIME types; archives are flagged but not held.

Policy (ADR 0036): a bank-detail change is ALWAYS held for a person (hard rule 2). Lookalike
domains and executable/macro attachments are held too. Urgency alone is flagged, not held: trade
mail is routinely urgent, but it raises the stakes when it comes with another signal.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field

from app.core.integration_constants import RiskFlag
from app.validators.banking import validate_iban

# ---------------------------------------------------------------- domains

FREE_MAIL_DOMAINS = frozenset(
    {
        "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com",
        "live.com", "msn.com", "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com",
        "gmx.de", "gmx.net", "web.de", "yandex.ru", "mail.ru", "qq.com", "163.com", "126.com",
        "rediffmail.com", "zoho.com", "naver.com",
    }
)  # fmt: skip

# Second-level labels used under country-code TLDs (example.co.uk, example.com.sa).
_SECOND_LEVEL = frozenset({"co", "com", "net", "org", "gov", "ac", "edu", "ltd", "plc", "or", "ne"})

# Characters that render like Latin letters (Unicode TR39 confusables, the ones seen in phishing).
_CONFUSABLES = str.maketrans(
    {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j",
        "ѕ": "s", "ԁ": "d", "ɡ": "g", "һ": "h", "ӏ": "l", "ո": "n", "ս": "u", "ν": "v", "ο": "o",
        "α": "a", "ε": "e", "ι": "i", "κ": "k", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
        "0": "o", "1": "l", "i": "l", "|": "l", "3": "e", "5": "s", "$": "s", "@": "a",
    }
)  # fmt: skip
_MULTI_CONFUSABLES = (("rn", "m"), ("vv", "w"), ("cl", "d"))


def _decode_idna(label: str) -> str:
    if label.startswith("xn--"):
        try:
            return label.encode("ascii").decode("idna")
        except UnicodeError:
            return label
    return label


def registrable(domain: str) -> tuple[str, str]:
    """('jeddahhomedecor', 'com') for 'mail.jeddahhomedecor.com'; ('acme', 'co.uk') likewise."""
    labels = [_decode_idna(part) for part in domain.strip().strip(".").lower().split(".") if part]
    if len(labels) < 2:
        return (labels[0] if labels else "", "")
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return labels[-3], f"{labels[-2]}.{labels[-1]}"
    return labels[-2], labels[-1]


def skeleton(name: str) -> str:
    """Collapse a domain name to how it looks: confusables mapped, separators removed."""
    text = unicodedata.normalize("NFKC", name).casefold().translate(_CONFUSABLES)
    text = re.sub(r"[-_.]", "", text)
    for many, one in _MULTI_CONFUSABLES:
        text = text.replace(many, one)
    return text


def edit_distance(a: str, b: str) -> int:
    """Damerau-Levenshtein (optimal string alignment): insert, delete, substitute, transpose."""
    if a == b:
        return 0
    rows = [list(range(len(b) + 1))]
    for i in range(1, len(a) + 1):
        row = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            row[j] = min(rows[i - 1][j] + 1, row[j - 1] + 1, rows[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                row[j] = min(row[j], rows[i - 2][j - 2] + 1)
        rows.append(row)
    return rows[-1][-1]


def domain_of(address: str | None) -> str | None:
    if not address or "@" not in address:
        return None
    domain = address.rsplit("@", 1)[1].strip().strip(">").lower()
    return domain or None


@dataclass(frozen=True, slots=True)
class LookalikeMatch:
    sender_domain: str
    known_domain: str
    reason: str


def find_lookalike(sender_domain: str, known_domains: Iterable[str]) -> LookalikeMatch | None:
    """The known domain `sender_domain` imitates, or None (also None when it IS a known one)."""
    known = {d.strip().lower() for d in known_domains if d and d.strip()}
    sender = sender_domain.strip().lower()
    s_name, s_suffix = registrable(sender)
    if not s_name:
        return None
    known_registrable = {registrable(d) for d in known}
    if (s_name, s_suffix) in known_registrable:
        return None  # the party's own domain or one of its subdomains
    if f"{s_name}.{s_suffix}" in FREE_MAIL_DOMAINS:
        return None
    s_skel = skeleton(s_name)
    for domain in sorted(known):
        k_name, k_suffix = registrable(domain)
        if f"{k_name}.{k_suffix}" in FREE_MAIL_DOMAINS or not k_name:
            continue
        k_skel = skeleton(k_name)
        if s_skel == k_skel:
            if s_name == k_name:
                reason = "same name, different ending"
            elif re.sub(r"[-_.]", "", s_name) == re.sub(r"[-_.]", "", k_name):
                reason = "hyphens or dots changed"
            else:
                reason = "look-alike characters"
            return LookalikeMatch(sender, domain, reason)
        limit = 1 if len(k_skel) <= 6 else 2
        # Very short names (msc, one) collide with unrelated companies; only exact skeletons count.
        if len(k_skel) >= 4 and 0 < edit_distance(s_skel, k_skel) <= limit:
            return LookalikeMatch(sender, domain, "one or two characters different")
        if len(k_skel) >= 5 and k_skel in s_skel and len(s_skel) - len(k_skel) <= 6:
            return LookalikeMatch(sender, domain, "known name with extra characters")
    return None


# ---------------------------------------------------------------- language signals

_F = re.IGNORECASE | re.UNICODE
# Words allowed between "new" and "account" ("new company bank account"); anything else ("new order
# for account of ...") is not a bank-detail change.
_BANK_FILLER = (
    r"(?:(?:our|the|company|corporate|business|current|savings|receiving|collection|bank|banking|"
    r"beneficiary|usd|eur|inr|aed|gbp|dollar|euro)\s+){0,3}"
)

BANK_CHANGE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, _F)
    for p in (
        # English
        r"\b(?:new|updated?|changed?|change\s+(?:of|in|to)|different|revised|alternate|alternative|another)"
        r"\s+" + _BANK_FILLER + r"(?:bank(?:ing)?|account|a/c|iban|beneficiary|remittance)\b",
        r"\b(?:bank(?:ing)?|account|a/c|iban|beneficiary)\s+(?:(?:details?|info(?:rmation)?|number|no\.?)\s+)?"
        r"(?:(?:with\s+\w+|for\s+\w+)\s+)?(?:has|have)\s+(?:been\s+)?(?:changed|updated|replaced)",
        r"\b(?:do\s+not|don'?t|stop)\s+(?:pay|remit|send|transfer)\w*\s+(?:\w+\s+){0,3}?(?:old|previous|existing|earlier)\s+(?:bank|account|a/c)",
        r"\b(?:pay|remit|transfer)\w*\s+(?:\w+\s+){0,3}?(?:to|into|in)\s+(?:our|the)\s+(?:new|updated|other)\s+(?:bank|account|a/c)",
        # Hinglish / Hindi
        r"\b(?:naya|naye|nayi)\s+(?:bank\s+)?(?:account|khata|khaata|a/c)",
        r"\b(?:account|khata|khaata|bank)\s+(?:number\s+|no\.?\s+|details?\s+)?(?:badal|change)\s*(?:gaya|gayi|gaye|diya|diye|hua|hai|ho\s+gaya|kar\s+diya)",
        r"\bpurane?\s+(?:bank\s+)?(?:account|khate?)\s+(?:me|mein|main)\s+(?:payment|paisa|paise)\s+(?:mat|na)",
        r"नया\s*(?:बैंक\s*)?खाता|खाता\s*(?:नंबर\s*)?बदल",
        # Arabic (script and transliteration)
        r"حساب\s*(?:بنكي|مصرفي)?\s*جديد|تغيير\s*(?:رقم\s*)?(?:الحساب|حساب)|(?:الحساب|البيانات)\s*(?:المصرفي|البنكية)\s*(?:الجديد|الجديدة)",
        r"\b(?:hesab|hisab|hasab|hesaab)\s+(?:bank[iy]?\s+)?(?:jadid|jadeed|gadid|jdid)\b",
        r"\b(?:taghyir|taghyeer)\s+(?:al[\s-]?)?(?:hesab|hisab|hasab|bank)",
        # Spanish / Portuguese
        r"\bnuev[ao]s?\s+(?:cuenta|datos\s+bancarios)|\bcambio\s+de\s+(?:cuenta|datos\s+bancarios|banco)",
        r"\bnov[ao]s?\s+(?:conta|dados\s+banc[aá]rios)|\baltera[cç][aã]o\s+(?:de|dos)\s+dados\s+banc[aá]rios",
        # French
        r"\bnouveaux?\s+(?:compte|coordonn[ée]es\s+bancaires|rib)\b|\bchangement\s+de\s+(?:compte|coordonn[ée]es\s+bancaires|rib|banque)",
        # German
        r"\bneue[sn]?\s+(?:bankverbindung|bankkonto|konto)|\b(?:änderung|aenderung)\s+(?:der|unserer)\s+bankverbindung|\bkontoänderung",
        # Turkish
        r"\byeni\s+(?:banka\s+)?hesab",
        # Chinese
        r"新的?(?:银行)?(?:账户|帐户|账号)|(?:更改|变更|更换)(?:了)?(?:银行)?(?:账户|帐户|账号)|(?:银行)?(?:账户|帐户|账号)(?:已)?(?:变更|更改)",
    )
)

URGENCY_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, _F)
    for p in (
        r"\burgent(?:ly)?\b|\bimmediately\b|\basap\b|\bas\s+soon\s+as\s+possible\b|\bright\s+away\b",
        r"\btoday\s+itself\b|\bby\s+(?:the\s+)?end\s+of\s+(?:the\s+)?day\b|\bwithin\s+(?:\d{1,2}|twenty[- ]four)\s+hours?\b",
        r"\bfinal\s+(?:notice|reminder|warning)\b|\blast\s+chance\b|\btime[- ]sensitive\b|\bwithout\s+(?:any\s+)?delay\b",
        r"\bkeep\s+(?:this\s+)?(?:strictly\s+)?confidential\b|\bdo\s+not\s+(?:call|discuss|share)\b",
        # Hinglish / Hindi
        r"\bjaldi\b|\bturant\b|\bfor[a]?an\b|\bfauran\b|\baaj\s+hi\b|\babhi\s+ke\s+abhi\b|\bjald\s+se\s+jald\b",
        r"तुरंत|जल्दी|आज\s*ही",
        # Arabic
        r"عاجل|فورا|فوراً|بأسرع\s*وقت|حالا",
        r"\b(?:3ajel|ajil|aajil|aajel|fawran|fawraan|bisur'?a)\b",
        # Spanish / Portuguese / French / German
        r"\burgente\b|\binmediatamente\b|\blo\s+antes\s+posible\b|\bimediatamente\b",
        r"\bimm[ée]diatement\b|\bd[èe]s\s+que\s+possible\b|\bsans\s+d[ée]lai\b",
        r"\bdringend\b|\bsofort\b|\bumgehend\b",
        # Chinese
        r"紧急|立即|马上|尽快",
    )
)

# ---------------------------------------------------------------- attachments

EXECUTABLE_EXTENSIONS = frozenset(
    {
        "exe", "scr", "com", "bat", "cmd", "pif", "msi", "msp", "cpl", "dll", "jar", "js", "jse",
        "vbs", "vbe", "wsf", "wsh", "ps1", "psm1", "hta", "lnk", "reg", "sh", "app", "apk", "dmg",
        "iso", "img", "vhd", "vhdx", "one", "chm", "url", "scf", "xll", "html", "htm", "svg",
    }
)  # fmt: skip
MACRO_EXTENSIONS = frozenset({"docm", "dotm", "xlsm", "xltm", "xlam", "xlsb", "pptm", "potm", "ppam", "ppsm", "sldm"})  # fmt: skip
ARCHIVE_EXTENSIONS = frozenset({"zip", "rar", "7z", "gz", "tgz", "tar", "ace", "cab", "arj", "lzh", "xz", "bz2"})  # fmt: skip
EXECUTABLE_MIME_TYPES = frozenset(
    {
        "application/x-msdownload", "application/x-dosexec", "application/x-executable",
        "application/x-msdos-program", "application/x-ms-installer", "application/x-sh",
        "application/javascript", "text/javascript", "application/hta", "application/x-bat",
        "application/vnd.ms-excel.sheet.macroenabled.12", "application/vnd.ms-word.document.macroenabled.12",
        "application/vnd.ms-powerpoint.presentation.macroenabled.12", "application/java-archive",
    }
)  # fmt: skip
_DOCUMENT_EXTENSIONS = frozenset({"pdf", "doc", "docx", "xls", "xlsx", "jpg", "jpeg", "png", "txt", "csv"})  # fmt: skip


@dataclass(frozen=True, slots=True)
class AttachmentInfo:
    filename: str
    mime_type: str | None = None


@dataclass(frozen=True, slots=True)
class AttachmentVerdict:
    filename: str
    reason: str
    hold: bool


def classify_attachment(att: AttachmentInfo) -> AttachmentVerdict | None:
    name = unicodedata.normalize("NFKC", att.filename).strip().lower().rstrip(". ")
    # Right-to-left override characters disguise "invoice‮fdp.exe" as "invoiceexe.pdf".
    if any(ch in name for ch in ("‮", "‭", "‏")):
        return AttachmentVerdict(att.filename, "file name hides its real type", True)
    parts = name.rsplit(".", 2)
    ext = parts[-1] if len(parts) > 1 else ""
    mime = (att.mime_type or "").lower()
    if ext in EXECUTABLE_EXTENSIONS:
        if len(parts) == 3 and parts[-2] in _DOCUMENT_EXTENSIONS:
            return AttachmentVerdict(att.filename, "document name hiding a program", True)
        return AttachmentVerdict(att.filename, "program or script", True)
    if ext in MACRO_EXTENSIONS:
        return AttachmentVerdict(att.filename, "Office file with macros", True)
    if mime in EXECUTABLE_MIME_TYPES:
        return AttachmentVerdict(att.filename, "program or script", True)
    if ext in ARCHIVE_EXTENSIONS:
        return AttachmentVerdict(att.filename, "compressed archive", False)
    return None


# ---------------------------------------------------------------- the screen


@dataclass(frozen=True, slots=True)
class RiskHit:
    flag: RiskFlag
    detail: str
    evidence: str | None
    hold: bool


@dataclass(frozen=True, slots=True)
class ScreenInput:
    sender_address: str | None
    subject: str | None
    text: str
    attachments: Sequence[AttachmentInfo] = ()
    known_domains: Collection[str] = ()
    # The tenant's own mailbox domains (a colleague's mail is not a lookalike of a party).
    own_domains: Collection[str] = ()
    # For forwarded mail: the original sender found in the forwarded block.
    original_sender_address: str | None = None


@dataclass(frozen=True, slots=True)
class ScreenResult:
    hits: tuple[RiskHit, ...] = field(default_factory=tuple)

    @property
    def flags(self) -> list[RiskFlag]:
        out: list[RiskFlag] = []
        for hit in self.hits:
            if hit.flag not in out:
                out.append(hit.flag)
        return out

    @property
    def hold(self) -> bool:
        return any(h.hold for h in self.hits)

    @property
    def hold_reason(self) -> RiskFlag | None:
        return next((h.flag for h in self.hits if h.hold), None)


def _first_match(patterns: Sequence[re.Pattern[str]], text: str) -> str | None:
    for pattern in patterns:
        m = pattern.search(text)
        if m:
            return " ".join(m.group(0).split())[:120]
    return None


def detect_bank_change(text: str) -> str | None:
    return _first_match(BANK_CHANGE_PATTERNS, text)


def detect_urgency(text: str) -> str | None:
    return _first_match(URGENCY_PATTERNS, text)


_IBAN_CANDIDATE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")


def find_iban(text: str) -> str | None:
    """A valid IBAN in the text, masked to its country and last four characters (bank details
    never go into risk evidence in full)."""
    for match in _IBAN_CANDIDATE.finditer(text.upper()):
        result = validate_iban(match.group(0))
        if result.ok and result.value is not None:
            return f"{result.value[:2]}…{result.value[-4:]}"
    return None


def screen(inp: ScreenInput) -> ScreenResult:
    hits: list[RiskHit] = []
    known = [*inp.known_domains, *inp.own_domains]
    for address in (inp.sender_address, inp.original_sender_address):
        domain = domain_of(address)
        if domain is None or domain in inp.own_domains:
            continue
        match = find_lookalike(domain, known)
        if match is not None:
            hits.append(
                RiskHit(
                    RiskFlag.LOOKALIKE_DOMAIN,
                    f"{match.sender_domain} looks like {match.known_domain} ({match.reason})",
                    match.sender_domain,
                    hold=True,
                )
            )
            break
    content = f"{inp.subject or ''}\n{inp.text}"
    bank = detect_bank_change(content)
    if bank is not None:
        iban = find_iban(content)
        detail = "asks to pay a new account" + (f" (IBAN {iban})" if iban else "")
        hits.append(RiskHit(RiskFlag.BANK_DETAIL_CHANGE, detail, bank, True))
    urgency = detect_urgency(content)
    if urgency is not None:
        hits.append(RiskHit(RiskFlag.URGENCY_PRESSURE, "pressure to act quickly", urgency, False))
    for att in inp.attachments:
        verdict = classify_attachment(att)
        if verdict is not None:
            hits.append(
                RiskHit(RiskFlag.RISKY_ATTACHMENT, verdict.reason, verdict.filename, verdict.hold)
            )
    return ScreenResult(tuple(hits))
