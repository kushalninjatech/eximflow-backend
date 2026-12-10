"""The company's own bank accounts from document text (ADR 0724 decision 5).

Rules only, never a model: bank values never go to one, and OCR text is never read for them (OCR
misreads digits). Only pages with a text layer are scanned for labelled values ("A/c No: …",
"IFSC: …"); the values found within 12 lines of a labelled account number or IBAN form one block,
and a block is proposed only when it is the company's own account (its holder line names the
company, or with no holder line the company issued the document). A person accepts each proposal
(#690); every value carries its source line as evidence. Pure: no I/O, no database, no logging.

The page text is untrusted: a planted "our new bank account is …" sentence is the classic fraud,
so text is never followed, only labelled values are read, and when in doubt less is proposed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.core.onboarding_constants import ProposalKind, ProposalSource
from app.services.imports.dedupe import NAME_THRESHOLD, name_similarity, normalize_name
from app.services.onboarding.handlers import EvidenceItem, PageText, RawProposal
from app.validators.banking import validate_bic, validate_iban
from app.validators.iso import currency as iso_currency

BLOCK_RADIUS: Final = 12  # lines around a labelled account number / IBAN line
ISSUER_LINES: Final = 8  # page 1 lines that name the issuer
FOUND: Final = 1.0
DERIVED: Final = 0.5

# Keys whose values are codes checked by shape: their label may stand without a separator
# ("IBAN DE89 …"). Text keys need a ':' or '-' after the label ("Bank: …").
_CODE_KEYS: Final = frozenset(
    {"account_number", "iban", "swift_bic", "ifsc", "sort", "aba", "ad_code", "currency"}
)
_ANCHOR_KEYS: Final = ("account_number", "iban")
_ROUTING: Final = {"ifsc": "IFSC", "sort": "SORT", "aba": "ABA"}

# (label pattern, key). Key None = a heading or a value that is not ours to read ("Bank details",
# "Beneficiary address"): it ends the previous value and yields nothing.
LABELS: Final[tuple[tuple[str, str | None], ...]] = (
    (r"bank(?:ing)?\s+details?", None),
    (r"bank\s+info(?:rmation)?", None),
    (r"account\s+details?", None),
    (r"a/c\s+details?", None),
    (r"beneficiary\s+(?:details?|address)", None),
    (r"beneficiary\s+bank", "bank_name"),
    (r"(?:our|exporter'?s?|seller'?s?)\s+bank", "bank_name"),
    (r"bank\s+name", "bank_name"),
    (r"name\s+of\s+(?:the\s+)?bank", "bank_name"),
    (r"banker", "bank_name"),
    (r"bank\s+address", "bank_address"),
    (r"branch", "bank_address"),
    (r"bank", "bank_name"),
    (r"beneficiary\s+name", "account_holder"),
    (r"beneficiary", "account_holder"),
    (r"account\s+name", "account_holder"),
    (r"account\s+holder", "account_holder"),
    (r"a/c\s+name", "account_holder"),
    (r"a/c\s+currency", "currency"),
    (r"account\s+currency", "currency"),
    (r"currency", "currency"),
    (r"a/c\s*no\.?", "account_number"),
    (r"account\s+no\.?", "account_number"),
    (r"account\s+number", "account_number"),
    (r"acct\.?\s*no\.?", "account_number"),
    (r"iban", "iban"),
    (r"swift\s*/\s*bic", "swift_bic"),
    (r"swift\s+code", "swift_bic"),
    (r"swift", "swift_bic"),
    (r"bic", "swift_bic"),
    (r"ifsc\s+code", "ifsc"),
    (r"ifsc", "ifsc"),
    (r"sort\s+code", "sort"),
    (r"routing\s+number", "aba"),
    (r"aba", "aba"),
    (r"fedwire", "aba"),
    (r"ad\s+code\s+no\.?", "ad_code"),
    (r"ad\s+code", "ad_code"),
)
_LABEL_RES: Final = tuple(
    (re.compile(rf"(?<![A-Za-z0-9/])(?:{pattern})(?![A-Za-z0-9])", re.IGNORECASE), key)
    for pattern, key in LABELS
)
_DASHES: Final = "-\u2013\u2014"  # hyphen, en dash, em dash
_DASH_CLASS: Final = re.escape(_DASHES)
_SEPARATOR = re.compile(rf"[ \t]*(?:[:{_DASH_CLASS}.][ \t]*)*")
# A label opens a value at the start of the line, after ',', ';', '|', ':' or '(' or after a gap
# of two or more spaces; anywhere else (mid-sentence) only when a ':' follows it.
_OPENER = re.compile(r"(?:^|[,;|:(]|[ \t]{2,}|\t)[ \t]*$")
# A value ends at the next label, a gap of two or more spaces, a tab, '|' or ';'.
_VALUE_END = re.compile(r"[ \t]{2,}|\t|\||;")
_TRAILING = " \t,.;:" + _DASHES
# A heading of another bank (an intermediary, or the buyer's bank on our own invoice): that line
# and every line after it are skipped until our own bank's heading or a holder line naming us.
_APOSTROPHE: Final = "'\u2019"
_OTHER_BANK = re.compile(
    rf"\b(?:intermediary|correspondent)\b|\b(?:beneficiary[{_APOSTROPHE}]s|"
    rf"(?:buyer|applicant|consignee|importer|remitter|customer)(?:[{_APOSTROPHE}]s?)?|"
    rf"notify(?:\s+party)?(?:[{_APOSTROPHE}]s)?|issuing|advising|negotiating|confirming|"
    rf"reimbursing|collecting|presenting)\s+bank",
    re.IGNORECASE,
)
_OWN_HEADING = re.compile(
    rf"^\s*(?:(?:our|company|exporter[{_APOSTROPHE}]?s?|seller[{_APOSTROPHE}]?s?)\s+bank|"
    r"(?:our\s+)?bank(?:ing)?\s+details?)\b",
    re.IGNORECASE,
)
# Lines that name the addressee, not the issuer ("Bill to: …").
_ADDRESSEE = re.compile(
    r"^\s*(?:bill(?:ed)?\s+to|ship(?:ped)?\s+to|sold\s+to|invoice\s+to|to|buyer|consignee|"
    r"customer|notify(?:\s+party)?|m/s)\b",
    re.IGNORECASE,
)
_IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
_ACCOUNT = re.compile(r"^(?=.*\d)[A-Z0-9]{6,34}$")
_SPACES_DASHES = re.compile(rf"[\s{_DASH_CLASS}]+")


@dataclass(frozen=True, slots=True)
class _Found:
    line: int  # 0-based index on the page
    key: str  # a value key, or "ifsc"/"sort"/"aba" for the routing code
    value: str  # normalised
    quote: str


@dataclass(slots=True)
class _Block:
    anchors: list[int] = field(default_factory=list)
    items: list[_Found] = field(default_factory=list)

    def keys(self) -> set[str]:
        return {i.key for i in self.items}


def _label_at(line: str) -> list[tuple[int, int, str | None]]:
    """(label start, value start, key) for every label on the line that opens a value."""
    candidates: dict[int, list[tuple[int, str | None]]] = {}
    for regex, key in _LABEL_RES:
        for m in regex.finditer(line):
            candidates.setdefault(m.start(), []).append((m.end(), key))
    out: list[tuple[int, int, str | None]] = []
    taken_to = 0
    for start in sorted(candidates):
        if start < taken_to:
            continue
        opener = _OPENER.search(line[:start]) is not None
        before = line[:start].rstrip()
        if before.endswith(":") and not (out and out[-1][1] >= len(before)):
            # After a label we don't read ("Note: IBAN …"): not a bank value.
            continue
        for end, key in sorted(candidates[start], key=lambda c: c[0], reverse=True):
            sep = _SEPARATOR.match(line, end)
            sep_text = sep.group(0) if sep else ""
            value_start = end + len(sep_text)
            has_colon = ":" in sep_text
            has_sep = has_colon or any(c in sep_text for c in _DASHES)
            if key is None or key in _CODE_KEYS:
                ok = opener or has_colon
            else:
                ok = (opener and has_sep) or has_colon
            if ok:
                out.append((start, value_start, key))
                taken_to = value_start
                break
    return out


def _raw_values(line: str) -> list[tuple[str, str]]:
    """(key, raw value) for each labelled value on the line, in order."""
    labels = _label_at(line)
    out: list[tuple[str, str]] = []
    for n, (_, value_start, key) in enumerate(labels):
        if key is None:
            continue
        stop = labels[n + 1][0] if n + 1 < len(labels) else len(line)
        segment = _VALUE_END.split(line[value_start:stop], maxsplit=1)[0]
        value = segment.strip(_TRAILING).strip()
        if value:
            out.append((key, value))
    return out


def _compact(value: str) -> str:
    return _SPACES_DASHES.sub("", value).upper()


def _text(min_len: int, max_len: int) -> Callable[[str], str | None]:
    def check(value: str) -> str | None:
        value = " ".join(value.split())
        return value if min_len <= len(value) <= max_len else None

    return check


def _account(value: str) -> str | None:
    v = _compact(value)
    return v if _ACCOUNT.match(v) else None


def _iban(value: str) -> str | None:
    result = validate_iban(value)
    return result.value if result.ok else None


def _bic(value: str) -> str | None:
    result = validate_bic(value)
    return result.value if result.ok else None


def _ifsc(value: str) -> str | None:
    v = _compact(value)
    return v if _IFSC.match(v) else None


def _digits(lo: int, hi: int) -> Callable[[str], str | None]:
    def check(value: str) -> str | None:
        v = _compact(value)
        return v if v.isdigit() and v.isascii() and lo <= len(v) <= hi else None

    return check


def _currency(value: str) -> str | None:
    v = value.strip().upper()
    return v if re.fullmatch(r"[A-Z]{3}", v) and iso_currency(v) is not None else None


_CHECKS: Final[dict[str, Callable[[str], str | None]]] = {
    "bank_name": _text(2, 200),
    "bank_address": _text(1, 500),
    "account_holder": _text(2, 200),
    "account_number": _account,
    "iban": _iban,
    "swift_bic": _bic,
    "ifsc": _ifsc,
    "sort": _digits(6, 6),
    "aba": _digits(9, 9),
    "ad_code": _digits(6, 20),
    "currency": _currency,
}


def _scan(page: PageText, company_names: Sequence[str]) -> list[_Found]:
    found: list[_Found] = []
    other_bank = False
    for n, line in enumerate(page.text.splitlines()):
        if _OTHER_BANK.search(line):
            other_bank = True
            continue
        line_found: list[_Found] = []
        for key, raw in _raw_values(line):
            value = _CHECKS[key](raw)
            if value is not None:
                line_found.append(_Found(line=n, key=key, value=value, quote=line.strip()))
        if other_bank:
            ours = any(
                f.key == "account_holder" and _holder_is_company(f.value, company_names)
                for f in line_found
            )
            if not (ours or _OWN_HEADING.match(line)):
                continue
            other_bank = False
        found.extend(line_found)
    return found


def _blocks(found: list[_Found]) -> list[_Block]:
    """One block per account: anchor lines (a valid account number or IBAN) close together join
    one block unless the block already has that key; every other value goes to the block with the
    nearest anchor within BLOCK_RADIUS lines (a tie between two blocks drops it)."""
    blocks: list[_Block] = []
    anchor_lines = sorted({f.line for f in found if f.key in _ANCHOR_KEYS})
    for line in anchor_lines:
        keys = {f.key for f in found if f.line == line and f.key in _ANCHOR_KEYS}
        current = blocks[-1] if blocks else None
        if (
            current is not None
            and line - current.anchors[-1] <= BLOCK_RADIUS
            and not keys & current.keys()
        ):
            current.anchors.append(line)
        else:
            current = _Block(anchors=[line])
            blocks.append(current)
        current.items.extend(f for f in found if f.line == line and f.key in _ANCHOR_KEYS)
    for f in found:
        if f.key in _ANCHOR_KEYS:
            continue
        distances = [min(abs(f.line - a) for a in b.anchors) for b in blocks]
        if not distances or min(distances) > BLOCK_RADIUS:
            continue
        nearest = [b for b, d in zip(blocks, distances, strict=True) if d == min(distances)]
        if len(nearest) == 1:
            nearest[0].items.append(f)
    for b in blocks:
        b.items.sort(key=lambda f: f.line)
    return blocks


def _holder_is_company(holder: str, company_names: Sequence[str]) -> bool:
    return any(name_similarity(holder, n) >= NAME_THRESHOLD for n in company_names)


def _names_company(text: str, company_names: Sequence[str]) -> bool:
    if any(name_similarity(text, name) >= NAME_THRESHOLD for name in company_names):
        return True
    line = f" {normalize_name(text)} "
    return any((norm := normalize_name(name)) and f" {norm} " in line for name in company_names)


def _issuer_line(pages: Sequence[PageText], company_names: Sequence[str]) -> tuple[str, int] | None:
    """(line, page number) of the line among page 1's first lines that names the company as
    issuer, if any. An addressee line ("Bill to: …") and the line after it never count."""
    for page in pages:
        if page.number != 1 or not page.has_text_layer:
            continue
        lines = [ln for ln in page.text.splitlines() if ln.strip()][:ISSUER_LINES]
        after_addressee = False
        for line in lines:
            if _ADDRESSEE.match(line):
                after_addressee = True
                continue
            if not after_addressee and _names_company(line, company_names):
                return line.strip(), page.number
            after_addressee = False
    return None


def _proposal(
    block: _Block, *, page: int, company_names: Sequence[str],
    issuer: tuple[str, int] | None,
) -> RawProposal | None:  # fmt: skip
    first: dict[str, _Found] = {}
    for item in block.items:
        if item.key in _ROUTING and any(k in first for k in _ROUTING):
            continue
        first.setdefault(item.key, item)
    holder = first.get("account_holder")
    if holder is not None:
        if not _holder_is_company(holder.value, company_names):
            return None
    elif issuer is None:
        return None

    values: dict[str, str] = {}
    confidence: dict[str, float] = {}
    evidence: list[EvidenceItem] = []

    def put(key: str, value: str, quote: str, conf: float, on_page: int = page) -> None:
        values[key] = value
        confidence[key] = conf
        evidence.append(EvidenceItem(field=key, quote=quote, page=on_page))

    for key, item in first.items():
        if key in _ROUTING:
            put("routing_code", item.value, item.quote, FOUND)
            put("routing_type", _ROUTING[key], item.quote, FOUND)
        else:
            put(key, item.value, item.quote, FOUND)

    iban = first.get("iban")
    bic = first.get("swift_bic")
    # A BIC from another country than the IBAN's is not this account's bank: leave it out.
    if (
        iban is not None
        and bic is not None
        and not validate_bic(bic.value, expected_country=iban.value[:2]).ok
    ):
        for store in (values, confidence):
            store.pop("swift_bic")
        evidence = [e for e in evidence if e.field != "swift_bic"]
        bic = None
    if iban is not None:
        put("country", iban.value[:2], iban.quote, DERIVED)
    elif bic is not None:
        put("country", bic.value[4:6], bic.quote, DERIVED)
    elif "ifsc" in first:
        put("country", "IN", first["ifsc"].quote, DERIVED)
    # Otherwise no country: every value needs its line, so the person picks it in review.

    if holder is None and issuer is not None:
        put("account_holder", company_names[0], issuer[0], DERIVED, issuer[1])
    account = first.get("account_number") or first.get("iban")
    if account is None:
        return None
    bank = first.get("bank_name")
    label = f"{bank.value if bank else 'Bank account'}"[:195] + f" {account.value[-4:]}"
    put("label", label, account.quote, DERIVED)
    return RawProposal(
        kind=ProposalKind.COMPANY_BANK_ACCOUNT,
        source=ProposalSource.RULES,
        values=values,
        evidence=tuple(evidence),
        field_confidence=confidence,
    )


def _dedupe_keys(proposal: RawProposal) -> set[str]:
    return {f"{k}:{proposal.values[k]}" for k in _ANCHOR_KEYS if k in proposal.values}


def propose_company_facts(
    pages: Sequence[PageText], *, home_country: str, company_names: Sequence[str]
) -> list[RawProposal]:
    """The company's own bank accounts printed on these pages (text layer only, rules only)."""
    names = [n for n in company_names if n.strip()]
    if not names:
        return []
    del home_country  # a country comes only from a printed line (IBAN, BIC, IFSC)
    issuer = _issuer_line(pages, names)
    out: list[RawProposal] = []
    seen: set[str] = set()
    for page in pages:
        if not page.has_text_layer:
            continue
        for block in _blocks(_scan(page, names)):
            proposal = _proposal(block, page=page.number, company_names=names, issuer=issuer)
            if proposal is None:
                continue
            keys = _dedupe_keys(proposal)
            if keys & seen:
                continue
            seen |= keys
            out.append(proposal)
    return out
