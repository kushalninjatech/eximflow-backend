"""SWIFT MT700 (issue of a documentary credit) -> typed LC terms (ADR 0034).

`parse_mt700(text)` reads the `:TAG:` fields of block 4 (with or without the `{1:..}{2:..}{4:`
envelope), types the ones checks need (dates, Decimal amounts, tolerances, shipment terms) and
splits 46A (documents required) and 47A (additional conditions) into one clause each, with
best-effort structure. Everything is kept verbatim as well, so nothing is lost when a clause
doesn't fit a pattern. `parse_mt707(text)` reads the amendable subset of an MT707.

Tag set: SWIFT Category 7 standards release 2018 onwards (MT700 sequence of fields).
TODO(verify): MT707 field list against the bank's current SWIFT standards release before relying on
amendments beyond expiry, amount, tolerance, shipment and presentation terms.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, ConfigDict, Field

from app.core.rules_constants import LCConditionKind, ShipmentTerm
from app.rules.lc.terms import UCP_DEFAULT_PRESENTATION_DAYS, LCTerms

_TAG_LINE = re.compile(r"^:(\d{2}[A-Z]?):(.*)$")
_BLOCK4 = re.compile(r"\{4:\s*(.*?)\s*-\}", re.DOTALL)
_DATE6 = re.compile(r"^(\d{2})(\d{2})(\d{2})")
_AMOUNT = re.compile(r"^([A-Z]{3})\s*(\d[\d,.]*)$")
_TOLERANCE = re.compile(r"^(\d{1,2})\s*/\s*(\d{1,2})$")
MAX_TEXT = 100_000


class MT700ParseError(ValueError):
    """The text isn't a readable MT700; the message is safe to show."""


class MT707ParseError(MT700ParseError):
    """An amendment field couldn't be read."""


class LCDocumentClause(BaseModel):
    model_config = ConfigDict(frozen=True)

    position: int
    document_type_code: str
    originals: int | None = None
    copies: int | None = None
    full_set: bool = False
    issuer: str | None = None
    required_fields: dict[str, str | bool | int] = Field(default_factory=dict)
    is_risky: bool = False
    raw_clause: str


class LCConditionClause(BaseModel):
    model_config = ConfigDict(frozen=True)

    position: int
    applies_to: list[str]
    kind: LCConditionKind
    params: dict[str, str | bool | int] = Field(default_factory=dict)
    is_risky: bool = False
    raw_clause: str


class ParsedLC(BaseModel):
    """An MT700 read into typed fields. Tag numbers in comments."""

    model_config = ConfigDict(frozen=True)

    lc_number: str  # 20
    sequence: str | None = None  # 27
    form: str | None = None  # 40A
    issue_date: date | None = None  # 31C
    applicable_rules: str | None = None  # 40E
    expiry_date: date  # 31D
    expiry_place: str | None = None  # 31D
    issuing_bank: str | None = None  # 51a
    applicant: str | None = None  # 50
    beneficiary: str | None = None  # 59
    currency: str  # 32B
    amount: Decimal  # 32B
    tolerance_plus_pct: Decimal = Decimal(0)  # 39A
    tolerance_minus_pct: Decimal = Decimal(0)  # 39A
    additional_amounts: str | None = None  # 39C
    available_with_by: str | None = None  # 41a
    draft_terms: str | None = None  # 42C
    drawee: str | None = None  # 42a
    mixed_payment: str | None = None  # 42M
    deferred_payment: str | None = None  # 42P
    partial_shipments: ShipmentTerm | None = None  # 43P
    partial_shipments_text: str | None = None
    transhipment: ShipmentTerm | None = None  # 43T
    transhipment_text: str | None = None
    place_of_receipt: str | None = None  # 44A
    port_of_loading: str | None = None  # 44E
    port_of_discharge: str | None = None  # 44F
    final_destination: str | None = None  # 44B
    latest_shipment_date: date | None = None  # 44C
    shipment_period: str | None = None  # 44D
    goods_description: str | None = None  # 45A
    documents_required_text: str | None = None  # 46A
    additional_conditions_text: str | None = None  # 47A
    charges: str | None = None  # 71D
    presentation_days: int = UCP_DEFAULT_PRESENTATION_DAYS  # 48
    presentation_text: str | None = None  # 48
    confirmation: str | None = None  # 49
    reimbursing_bank: str | None = None  # 53a
    advise_through: str | None = None  # 57a
    instructions: str | None = None  # 78
    sender_to_receiver: str | None = None  # 72Z
    tags: dict[str, str]  # every tag verbatim
    documents: list[LCDocumentClause] = Field(default_factory=list)
    conditions: list[LCConditionClause] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def terms(self) -> LCTerms:
        return LCTerms(
            lc_number=self.lc_number,
            currency=self.currency,
            amount=self.amount,
            tolerance_plus_pct=self.tolerance_plus_pct,
            tolerance_minus_pct=self.tolerance_minus_pct,
            issue_date=self.issue_date,
            expiry_date=self.expiry_date,
            latest_shipment_date=self.latest_shipment_date,
            port_of_loading=self.port_of_loading,
            port_of_discharge=self.port_of_discharge,
            partial_shipments=self.partial_shipments,
            transhipment=self.transhipment,
            goods_description=self.goods_description,
            presentation_days=self.presentation_days,
        )


# ---------------------------------------------------------------- tag splitting


def split_tags(text: str) -> tuple[dict[str, str], list[str]]:
    """`{tag: value}` for block 4 plus warnings (repeated tags keep the first value)."""
    if len(text) > MAX_TEXT:
        raise MT700ParseError("the message is too long")
    body = text.replace("\r\n", "\n").replace("\r", "\n")
    block = _BLOCK4.search(body)
    if block:
        body = block.group(1)
    tags: dict[str, str] = {}
    warnings: list[str] = []
    current: str | None = None
    lines: list[str] = []

    def flush() -> None:
        if current is None:
            return
        value = "\n".join(line.rstrip() for line in lines).strip()
        if current in tags:
            warnings.append(f"Tag {current} appears more than once; the first one was used.")
        else:
            tags[current] = value

    for line in body.split("\n"):
        m = _TAG_LINE.match(line.strip())
        if m:
            flush()
            current, lines = m.group(1), [m.group(2)]
        elif current is not None:
            if line.strip() == "-}" or line.strip() == "-":
                continue
            lines.append(line)
    flush()
    if not tags:
        raise MT700ParseError("no SWIFT tags (like :20:) were found")
    return tags, warnings


def _option(tags: dict[str, str], number: str) -> str | None:
    """The value of tag `number` in any letter option (41A / 41D -> '41')."""
    for key in sorted(tags):
        if key[:2] == number and (len(key) == 2 or key[2:].isalpha()):
            return tags[key]
    return None


def swift_date(raw: str) -> date | None:
    m = _DATE6.match(raw.strip())
    if m is None:
        return None
    try:
        return date(2000 + int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def swift_amount(raw: str) -> Decimal | None:
    """SWIFT amounts use a comma as the decimal mark: '125000,50' -> Decimal('125000.50')."""
    text = raw.strip()
    if text.count(",") > 1 or ("," in text and "." in text):
        return None
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() and value >= 0 else None


def shipment_term(raw: str | None) -> ShipmentTerm | None:
    if raw is None:
        return None
    text = raw.strip().upper()
    if text.startswith(("NOT ALLOWED", "PROHIBITED", "NOT PERMITTED")):
        return ShipmentTerm.NOT_ALLOWED
    if text.startswith(("ALLOWED", "PERMITTED")):
        return ShipmentTerm.ALLOWED
    if text.startswith("CONDITIONAL"):
        return ShipmentTerm.CONDITIONAL
    return None


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


# ---------------------------------------------------------------- 46A / 47A clauses

_ITEM_START = re.compile(r"^\s*(?:\+|\d{1,2}[.)]\s|\(\d{1,2}\)\s?|[-*]\s)")
_NUMBER_WORDS = {
    "ONE": 1,
    "TWO": 2,
    "THREE": 3,
    "FOUR": 4,
    "FIVE": 5,
    "SIX": 6,
    "SEVEN": 7,
    "EIGHT": 8,
    "NINE": 9,
    "TEN": 10,
    "ELEVEN": 11,
    "TWELVE": 12,
}
_PLICATE = {"DUPLICATE": 2, "TRIPLICATE": 3, "QUADRUPLICATE": 4, "QUINTUPLICATE": 5}
_COUNT = re.compile(
    r"(?<!/)\b(\d{1,2}|ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN|ELEVEN|TWELVE)"
    r"(?:\s*\(\s*\w+\s*\))?\s+(?:SIGNED\s+|FULL\s+)?(ORIGINALS?|COP(?:Y|IES))\b"
)
_DOC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("BC", re.compile(r"BENEFICIARY'?S?'? (?:SIGNED )?(?:CERTIFICATE|STATEMENT|DECLARATION)")),
    ("CI", re.compile(r"COMMERCIAL INVOICES?|\bINVOICES?\b")),
    ("PL", re.compile(r"PACKING LISTS?")),
    ("BL", re.compile(r"BILLS? OF LADING|\bB/L\b|\bBL\b")),
    ("AWB", re.compile(r"AIR ?WAYBILLS?|\bAWB\b")),
    ("COO", re.compile(r"CERTIFICATES? OF ORIGIN|ORIGIN CERTIFICATE|\bGSP FORM A\b")),
    ("INS", re.compile(r"INSURANCE (?:POLICY|POLICIES|CERTIFICATES?)")),
    ("PHYTO", re.compile(r"PHYTOSANITARY")),
    ("HEALTH", re.compile(r"HEALTH CERTIFICATE")),
    ("FUMIG", re.compile(r"FUMIGATION")),
    ("INSP", re.compile(r"INSPECTION CERTIFICATE")),
    ("COA", re.compile(r"CERTIFICATES? OF ANALYSIS|ANALYSIS CERTIFICATE")),
    ("DGD", re.compile(r"DANGEROUS GOODS (?:DECLARATION|NOTE)")),
    ("SDS", re.compile(r"(?:MATERIAL )?SAFETY DATA SHEETS?|\bM?SDS\b")),
    ("HALAL", re.compile(r"\bHALAL\b")),
    ("SHIPPING_ADVICE", re.compile(r"SHIP(?:MENT|PING) ADVICE")),
    ("DRAFT", re.compile(r"BILLS? OF EXCHANGE|\bDRAFTS?\b")),
)
_PREFERENTIAL = re.compile(r"\bGSP\b|FORM A\b|EUR\.? ?1|PREFERENTIAL|\bFTA\b|\bCEPA\b|\bAIFTA\b")
_SOFT_CLAUSE = re.compile(
    r"(?:ISSUED|SIGNED|COUNTERSIGNED|APPROVED|AUTHENTICATED|VERIFIED) BY (?:THE )?APPLICANT"
    r"|APPLICANT'?S? (?:APPROVAL|SIGNATURE|CONFIRMATION|CONSENT)"
)
_ISSUER = re.compile(
    r"\bISSUED BY ([A-Z0-9 &'./-]+?)(?=,|;|\.(?:\s|$)| CERTIFYING| STATING| SHOWING| INDICATING"
    r"| EVIDENCING| IN \d| IN [A-Z]+ (?:ORIGINAL|COP)|$)"
)
_TO_ORDER = re.compile(
    r"(?:MADE OUT|CONSIGNED|ISSUED) TO (?:THE )?ORDER(?: OF ([^,;]+?))?(?=,|;|\.(?:\s|$)| MARKED| NOTIFY| SHOWING| AND |$)"
)
_NOTIFY = re.compile(
    r"\bNOTIFY(?:ING)?(?: PARTY)?:? ([^,;]+?)(?=,|;|\.(?:\s|$)| MARKED| SHOWING|$)"
)
_FREIGHT = re.compile(r"FREIGHT (PREPAID|COLLECT|PAYABLE AT DESTINATION)")
_COVERAGE = re.compile(r"(\d{2,3})\s?(?:PCT|PERCENT|%)\s+OF\s+(?:THE\s+)?(CIF|CIP|INVOICE)")
_ICC = re.compile(r"INSTITUTE CARGO CLAUSES?\s*\(?([ABC])\)?")


def split_clauses(text: str | None) -> list[str]:
    """One string per item: items start with '+', '1.', '1)', '(1)' or '-'."""
    if not text:
        return []
    items: list[list[str]] = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        if _ITEM_START.match(line) or not items:
            items.append([_ITEM_START.sub("", line, count=1).strip()])
        else:
            items[-1].append(line.strip())
    return [" ".join(parts).strip() for parts in items if " ".join(parts).strip()]


def document_type_of(clause: str) -> str:
    """The document a clause asks for: the earliest document name in it wins."""
    text = clause.upper()
    best: tuple[int, int, str] | None = None
    for code, pattern in _DOC_PATTERNS:
        m = pattern.search(text)
        if m and (best is None or (m.start(), -len(m.group(0))) < (best[0], best[1])):
            best = (m.start(), -len(m.group(0)), code)
    if best is None:
        return "OTHER"
    if best[2] == "COO" and _PREFERENTIAL.search(text):
        return "COO_PREF"
    return best[2]


def mentioned_types(clause: str) -> list[str]:
    text = clause.upper()
    return sorted({code for code, pattern in _DOC_PATTERNS if pattern.search(text)})


def _count(token: str) -> int:
    return int(token) if token.isdigit() else _NUMBER_WORDS[token]


def parse_document_clause(position: int, clause: str) -> LCDocumentClause:
    text = re.sub(r"\s+", " ", clause.upper())
    originals: int | None = None
    copies: int | None = None
    for hit in _COUNT.finditer(text):
        n = _count(hit.group(1))
        if hit.group(2).startswith("ORIGINAL"):
            originals = n if originals is None else originals
        else:
            copies = n if copies is None else copies
    plicate = re.search(r"\bIN (DUPLICATE|TRIPLICATE|QUADRUPLICATE|QUINTUPLICATE)\b", text)
    if plicate and originals is None and copies is None:
        # ISBP 821 A29: "in duplicate" etc. means at least one original, the rest copies.
        total = _PLICATE[plicate.group(1)]
        originals, copies = 1, total - 1
    full_set = "FULL SET" in text
    fraction = re.search(r"\b(\d)/(\d)\b", text)
    if fraction and int(fraction.group(1)) <= int(fraction.group(2)):
        # "2/3 original B/L": two of the three originals issued.
        full_set = full_set or fraction.group(1) == fraction.group(2)
        originals = originals or int(fraction.group(1))
    fields: dict[str, str | bool | int] = {}
    if m := _TO_ORDER.search(text):
        fields["consignee"] = f"TO ORDER OF {m.group(1).strip()}" if m.group(1) else "TO ORDER"
    if m := _NOTIFY.search(text):
        fields["notify"] = m.group(1).strip()
    if m := _FREIGHT.search(text):
        fields["freight"] = m.group(1)
    if "CLEAN ON BOARD" in text or "CLEAN SHIPPED ON BOARD" in text:
        fields["clean_on_board"] = True
    if "BLANK ENDORSED" in text or "ENDORSED IN BLANK" in text:
        fields["endorsement"] = "blank"
    if m := _COVERAGE.search(text):
        fields["coverage_pct"] = int(m.group(1))
        fields["coverage_basis"] = m.group(2)
    if m := _ICC.search(text):
        fields["cargo_clauses"] = m.group(1)
    issuer = _ISSUER.search(text)
    return LCDocumentClause(
        position=position,
        document_type_code=document_type_of(text),
        originals=originals,
        copies=copies,
        full_set=full_set,
        issuer=issuer.group(1).strip() if issuer else None,
        required_fields=fields,
        is_risky=bool(_SOFT_CLAUSE.search(text)),
        raw_clause=clause,
    )


type _ConditionReader = Callable[[re.Match[str]], dict[str, str | bool | int]]

# (kind, pattern, params from the match, risky). The first pattern that matches wins.
_CONDITIONS: tuple[tuple[LCConditionKind, re.Pattern[str], _ConditionReader, bool], ...] = (
    (LCConditionKind.APPLICANT_CONTROLLED, _SOFT_CLAUSE, lambda m: {}, True),
    (
        LCConditionKind.DISCREPANCY_FEE,
        re.compile(r"DISCREPAN\w*[^.]*?\b([A-Z]{3})\s?(\d[\d,]*(?:\.\d+)?)"),
        lambda m: {"currency": m.group(1), "amount": m.group(2).replace(",", "")},
        False,
    ),
    (
        LCConditionKind.DISCREPANCY_FEE,
        re.compile(r"\b([A-Z]{3})\s?(\d[\d,]*(?:\.\d+)?)[^.]*?DISCREPAN"),
        lambda m: {"currency": m.group(1), "amount": m.group(2).replace(",", "")},
        False,
    ),
    (
        LCConditionKind.MUST_SHOW_FIELD,
        re.compile(
            r"(?:BEAR|SHOW|INDICATE|MENTION|QUOTE)\w*\b[^.]*?\b(?:L/C|LC|CREDIT)\s*(?:NO\b|NUMBER)"
        ),
        lambda m: {"field": "lc.number"},
        False,
    ),
    (
        LCConditionKind.DOCS_BEFORE_ISSUE_DATE,
        re.compile(
            r"DOCUMENTS? (?:DATED|ISSUED) (?:PRIOR TO|BEFORE|EARLIER THAN)[^.]*?(NOT )?ACCEPTABLE"
        ),
        lambda m: {"acceptable": m.group(1) is None},
        False,
    ),
    (
        LCConditionKind.THIRD_PARTY_DOCUMENTS,
        re.compile(r"THIRD PARTY DOCUMENTS? (?:ARE |IS )?(NOT )?ACCEPTABLE"),
        lambda m: {"acceptable": m.group(1) is None},
        False,
    ),
    (
        LCConditionKind.VESSEL_AGE,
        re.compile(r"VESSEL[^.]*?(?:NOT (?:MORE|OLDER) THAN|LESS THAN|MAXIMUM) (\d{1,2}) YEARS"),
        lambda m: {"max_years": int(m.group(1))},
        True,
    ),
    (
        LCConditionKind.QUANTITY_TOLERANCE,
        re.compile(r"(?:\+/-|PLUS/MINUS|MORE OR LESS)\s?(\d{1,2})\s?(?:PCT|PERCENT|%)[^.]*QUANTIT"),
        lambda m: {"pct": int(m.group(1))},
        False,
    ),
    (
        LCConditionKind.LANGUAGE,
        re.compile(r"\bIN (?:THE )?([A-Z]+) LANGUAGE\b|MUST BE (?:ISSUED )?IN ([A-Z]+)\b"),
        lambda m: {"language": m.group(1) or m.group(2)},
        False,
    ),
    (
        LCConditionKind.NOT_ACCEPTABLE,
        re.compile(
            r"(SHORT FORM|BLANK BACK|CHARTER PARTY|HOUSE|FORWARDER'?S?)[^.]*?NOT ACCEPTABLE"
        ),
        lambda m: {"what": m.group(1)},
        False,
    ),
)


def parse_condition_clause(position: int, clause: str) -> LCConditionClause:
    text = re.sub(r"\s+", " ", clause.upper())
    all_docs = bool(re.search(r"\bALL DOCUMENTS?\b|\bEACH DOCUMENT\b", text))
    applies_to = ["ALL"] if all_docs else (mentioned_types(text) or ["ALL"])
    kind, params, risky = LCConditionKind.OTHER, {}, False
    for candidate, pattern, read, is_risky in _CONDITIONS:
        m = pattern.search(text)
        if m is not None:
            kind, params, risky = candidate, read(m), is_risky
            break
    return LCConditionClause(
        position=position,
        applies_to=applies_to,
        kind=kind,
        params=params,
        is_risky=risky,
        raw_clause=clause,
    )


# ---------------------------------------------------------------- MT700


def _presentation_days(raw: str | None) -> int:
    if not raw:
        return UCP_DEFAULT_PRESENTATION_DAYS
    m = re.search(r"\d{1,3}", raw)
    return int(m.group(0)) if m else UCP_DEFAULT_PRESENTATION_DAYS


def parse_mt700(text: str) -> ParsedLC:
    tags, warnings = split_tags(text)
    lc_number = _clean(tags.get("20"))
    if not lc_number:
        raise MT700ParseError("tag :20: (documentary credit number) is missing")
    raw_31d = tags.get("31D")
    expiry = swift_date(raw_31d) if raw_31d else None
    if raw_31d is None or expiry is None:
        raise MT700ParseError("tag :31D: (date and place of expiry) is missing or not YYMMDD")
    raw_32b = re.sub(r"\s+", "", tags.get("32B", ""))
    m = _AMOUNT.match(raw_32b)
    amount = swift_amount(m.group(2)) if m else None
    if m is None or amount is None:
        raise MT700ParseError("tag :32B: (currency and amount) is missing or malformed")
    plus = minus = Decimal(0)
    if "39A" in tags:
        tol = _TOLERANCE.match(tags["39A"].strip())
        if tol:
            plus, minus = Decimal(tol.group(1)), Decimal(tol.group(2))
        else:
            warnings.append("Tag 39A isn't in the nn/nn form; no tolerance was applied.")
    issue = swift_date(tags["31C"]) if "31C" in tags else None
    if "31C" in tags and issue is None:
        warnings.append("Tag 31C isn't a YYMMDD date.")
    latest = swift_date(tags["44C"]) if "44C" in tags else None
    if "44C" in tags and latest is None:
        warnings.append("Tag 44C isn't a YYMMDD date.")
    if "44C" in tags and "44D" in tags:
        warnings.append("Both 44C and 44D are present; SWIFT allows only one.")
    partial, tranship = shipment_term(tags.get("43P")), shipment_term(tags.get("43T"))
    for tag, value in (("43P", partial), ("43T", tranship)):
        if tag in tags and value is None:
            warnings.append(f"Tag {tag} isn't ALLOWED, NOT ALLOWED or CONDITIONAL.")
    docs_text, cond_text = _clean(tags.get("46A")), _clean(tags.get("47A"))
    return ParsedLC(
        lc_number=lc_number,
        sequence=_clean(tags.get("27")),
        form=_clean(tags.get("40A")),
        issue_date=issue,
        applicable_rules=_clean(tags.get("40E")),
        expiry_date=expiry,
        expiry_place=_clean(raw_31d[6:]),
        issuing_bank=_clean(_option(tags, "51") or _option(tags, "52")),
        applicant=_clean(tags.get("50")),
        beneficiary=_clean(tags.get("59")),
        currency=m.group(1),
        amount=amount,
        tolerance_plus_pct=plus,
        tolerance_minus_pct=minus,
        additional_amounts=_clean(tags.get("39C")),
        available_with_by=_clean(_option(tags, "41")),
        draft_terms=_clean(tags.get("42C")),
        drawee=_clean(tags.get("42A") or tags.get("42D")),
        mixed_payment=_clean(tags.get("42M")),
        deferred_payment=_clean(tags.get("42P")),
        partial_shipments=partial,
        partial_shipments_text=_clean(tags.get("43P")),
        transhipment=tranship,
        transhipment_text=_clean(tags.get("43T")),
        place_of_receipt=_clean(tags.get("44A")),
        port_of_loading=_clean(tags.get("44E")),
        port_of_discharge=_clean(tags.get("44F")),
        final_destination=_clean(tags.get("44B")),
        latest_shipment_date=latest,
        shipment_period=_clean(tags.get("44D")),
        goods_description=_clean(tags.get("45A")),
        documents_required_text=docs_text,
        additional_conditions_text=cond_text,
        charges=_clean(tags.get("71D")),
        presentation_days=_presentation_days(tags.get("48")),
        presentation_text=_clean(tags.get("48")),
        confirmation=_clean(tags.get("49")),
        reimbursing_bank=_clean(_option(tags, "53")),
        advise_through=_clean(_option(tags, "57")),
        instructions=_clean(tags.get("78")),
        sender_to_receiver=_clean(tags.get("72Z")),
        tags=tags,
        documents=[
            parse_document_clause(i, c) for i, c in enumerate(split_clauses(docs_text), start=1)
        ],
        conditions=[
            parse_condition_clause(i, c) for i, c in enumerate(split_clauses(cond_text), start=1)
        ],
        warnings=warnings,
    )


# ---------------------------------------------------------------- MT707 (amendments)


AmendmentValue = date | Decimal | int | str


class ParsedAmendment(BaseModel):
    """What an amendment sets. `updates` uses ParsedLC field names with new values."""

    model_config = ConfigDict(frozen=True)

    number: int | None = None  # 26E
    date_of_amendment: date | None = None  # 30
    updates: dict[str, AmendmentValue] = Field(default_factory=dict)
    amount_increase: Decimal | None = None  # 32B
    amount_decrease: Decimal | None = None  # 33B
    unsupported: list[str] = Field(default_factory=list)
    tags: dict[str, str]


_REPALL = re.compile(r"^/REPALL/\s*", re.IGNORECASE)
_TEXT_UPDATES = {
    "44A": "place_of_receipt",
    "44E": "port_of_loading",
    "44F": "port_of_discharge",
    "44B": "final_destination",
    "44D": "shipment_period",
    "49": "confirmation",
    "71D": "charges",
}
_REPLACE_ALL = {
    "45B": "goods_description",
    "46B": "documents_required_text",
    "47B": "additional_conditions_text",
}
_IGNORED = {"20", "21", "23", "26E", "27", "30", "31C", "52A", "52D", "50B", "22A", "72Z", "59"}


def parse_mt707(text: str) -> ParsedAmendment:
    tags, _ = split_tags(text)
    updates: dict[str, AmendmentValue] = {}
    unsupported: list[str] = []
    increase = decrease = None
    for tag, raw in sorted(tags.items()):
        value = raw.strip()
        if tag in ("31E", "31D"):
            expiry = swift_date(value)
            if expiry is None:
                raise MT707ParseError(f"tag :{tag}: isn't a YYMMDD date")
            updates["expiry_date"] = expiry
            if tag == "31D" and value[6:].strip():
                updates["expiry_place"] = value[6:].strip()
        elif tag in ("32B", "33B"):
            m = _AMOUNT.match(re.sub(r"\s+", "", value))
            amount = swift_amount(m.group(2)) if m else None
            if m is None or amount is None:
                raise MT707ParseError(f"tag :{tag}: isn't a currency and amount")
            if tag == "32B":
                increase = amount
            else:
                decrease = amount
            updates["currency"] = m.group(1)
        elif tag == "39A":
            tol = _TOLERANCE.match(value)
            if tol is None:
                raise MT707ParseError("tag :39A: isn't in the nn/nn form")
            updates["tolerance_plus_pct"] = Decimal(tol.group(1))
            updates["tolerance_minus_pct"] = Decimal(tol.group(2))
        elif tag == "44C":
            latest = swift_date(value)
            if latest is None:
                raise MT707ParseError("tag :44C: isn't a YYMMDD date")
            updates["latest_shipment_date"] = latest
        elif tag in ("43P", "43T"):
            term = shipment_term(value)
            if term is None:
                raise MT707ParseError(f"tag :{tag}: isn't ALLOWED, NOT ALLOWED or CONDITIONAL")
            name = "partial_shipments" if tag == "43P" else "transhipment"
            updates[name] = term
            updates[f"{name}_text"] = value
        elif tag == "48":
            updates["presentation_days"] = _presentation_days(value)
            updates["presentation_text"] = value
        elif tag in _TEXT_UPDATES:
            updates[_TEXT_UPDATES[tag]] = value
        elif tag in _REPLACE_ALL:
            if _REPALL.match(value):
                updates[_REPLACE_ALL[tag]] = _REPALL.sub("", value).strip()
            else:
                unsupported.append(tag)  # /ADD/ and /DELETE/ need a person to apply
        elif tag not in _IGNORED:
            unsupported.append(tag)
    number = int(tags["26E"]) if tags.get("26E", "").strip().isdigit() else None
    return ParsedAmendment(
        number=number,
        date_of_amendment=swift_date(tags["30"]) if "30" in tags else None,
        updates=updates,
        amount_increase=increase,
        amount_decrease=decrease,
        unsupported=unsupported,
        tags=tags,
    )
