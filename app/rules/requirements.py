"""Required documents from rule packs (BUILD_PROMPT §4 principle 4; ADR 0003, ADR 0032).

`required_documents(facts, packs)` answers "which documents does this shipment need, who provides
each one, by which stage, and why". It is a pure function: the same facts and packs always give the
same list in the same order, and every document carries the rules that fired for it.

Pack applicability (ADR 0003: destination-side requirements come from the destination's pack):
- a `_global` pack applies to every shipment;
- a jurisdictional pack (`EU`, `GCC`, `KR`...) applies its `destination` rules when the destination
  is in the jurisdiction, its `origin` rules when the origin is, and `any` rules for either.
"""

from __future__ import annotations

import heapq
import re
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Annotated, Self

import structlog
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core import copy
from app.core.constants import ProductCategory, TradeDirection
from app.core.rules_constants import (
    GLOBAL_JURISDICTION,
    LC_PAYMENT_METHODS,
    STAGE_ORDER,
    DependencyKind,
    FactStatus,
    IncotermCode,
    PackingMaterial,
    PaymentMethod,
    ProductFlag,
    Provider,
    RequirementKind,
    RequirementLevel,
    RequirementStage,
    RuleProvider,
    RuleSide,
    TransportMode,
)
from app.rules.regions import REGIONS, in_jurisdiction, is_valid_jurisdiction

# --- #128: structlog directly (app.core.logging pulls in the web layer; ADR 0032 keeps it pure).
_log = structlog.get_logger("rules.requirements")

DocCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{1,31}$")]
RuleKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_][a-z0-9_.-]{1,99}$")]
Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
_HS_PREFIX = re.compile(r"^(\d{2,10})(?:-(\d{2,10}))?$")


def _upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


def _upper_list(value: object) -> object:
    if isinstance(value, list):
        return [_upper(v) for v in value]
    return value


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- facts


class ShipmentFacts(_Frozen):
    """What the rule engine needs to know about a shipment. Nothing else is consulted."""

    trade_direction: TradeDirection = TradeDirection.EXPORT
    origin_country: Country
    destination_country: Country
    transport_mode: TransportMode = TransportMode.SEA
    incoterm: IncotermCode | None = None
    payment_method: PaymentMethod | None = None
    # None: derived from the payment method (LC sight/usance means an LC is in place).
    lc_present: bool | None = None
    hs_codes: Annotated[list[str], Field(max_length=200)] = Field(default_factory=list)
    product_categories: list[ProductCategory] = Field(default_factory=list)
    product_flags: list[ProductFlag] = Field(default_factory=list)
    packing_materials: list[PackingMaterial] = Field(default_factory=list)
    # A trade-agreement (FTA) tariff preference is being claimed at destination.
    preference_claimed: bool = False
    # --- #128: the day rules must be in force on (the shipment's ETD, else today). None: every
    # rule regardless of its effective dates (a preview without a date).
    on_date: date | None = None

    @field_validator("origin_country", "destination_country", "incoterm", mode="before")
    @classmethod
    def _norm_codes(cls, v: object) -> object:
        return _upper(v)

    @field_validator("hs_codes")
    @classmethod
    def _digits(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for raw in v:
            digits = re.sub(r"[\s.\-]", "", raw)
            if not re.fullmatch(r"\d{4,12}", digits):
                raise ValueError(f"HS code {raw!r} must have 4 to 12 digits")
            out.append(digits)
        return out

    @property
    def has_lc(self) -> bool:
        if self.lc_present is not None:
            return self.lc_present
        return self.payment_method in LC_PAYMENT_METHODS


# ---------------------------------------------------------------- rules


class RuleConditions(_Frozen):
    """All non-empty conditions must hold; inside one list, any value matches."""

    trade_directions: list[TradeDirection] = Field(default_factory=list)
    origin_countries: list[Country] = Field(default_factory=list)
    origin_regions: list[str] = Field(default_factory=list)
    destination_countries: list[Country] = Field(default_factory=list)
    destination_regions: list[str] = Field(default_factory=list)
    # "52" (chapter), "5205" (heading), "0904-0910" (inclusive range of equal-length prefixes).
    hs_prefixes: list[str] = Field(default_factory=list)
    product_categories: list[ProductCategory] = Field(default_factory=list)
    product_flags_any: list[ProductFlag] = Field(default_factory=list)
    product_flags_none: list[ProductFlag] = Field(default_factory=list)
    packing_materials: list[PackingMaterial] = Field(default_factory=list)
    payment_methods: list[PaymentMethod] = Field(default_factory=list)
    incoterms: list[IncotermCode] = Field(default_factory=list)
    transport_modes: list[TransportMode] = Field(default_factory=list)
    lc_present: bool | None = None
    preference_claimed: bool | None = None

    @field_validator(
        "origin_countries",
        "destination_countries",
        "origin_regions",
        "destination_regions",
        "incoterms",
        mode="before",
    )
    @classmethod
    def _norm_codes(cls, v: object) -> object:
        return _upper_list(v)

    @field_validator("origin_regions", "destination_regions")
    @classmethod
    def _known_regions(cls, v: list[str]) -> list[str]:
        unknown = [r for r in v if r not in REGIONS]
        if unknown:
            raise ValueError(f"unknown region(s) {unknown}; known: {sorted(REGIONS)}")
        return v

    @field_validator("hs_prefixes")
    @classmethod
    def _hs_prefixes(cls, v: list[str]) -> list[str]:
        out = []
        for raw in v:
            p = raw.replace(".", "").replace(" ", "")
            m = _HS_PREFIX.fullmatch(p)
            if m is None:
                raise ValueError(f"HS prefix {raw!r} must look like '52', '5205' or '0904-0910'")
            lo, hi = m.group(1), m.group(2)
            if hi is not None and (len(lo) != len(hi) or lo > hi):
                raise ValueError(f"HS range {raw!r} needs equal-length bounds, low to high")
            out.append(p)
        return out


# --- #128 destination requirements (ADR 0285)
ReferenceLabel = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
RegistrationType = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9_.-]{0,31}$")]
StatementText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
# Each field belongs to one kind; the kinds that must fill some of theirs.
_KIND_FIELDS: dict[str, RequirementKind] = {
    "reference_label": RequirementKind.REFERENCE,
    "reference_pattern": RequirementKind.REFERENCE,
    "registration_type": RequirementKind.REGISTRATION,
    "statement_text": RequirementKind.STATEMENT,
    "statement_documents": RequirementKind.STATEMENT,
}
_REQUIRED_FIELDS: dict[RequirementKind, tuple[str, ...]] = {
    RequirementKind.REFERENCE: ("reference_label",),
    RequirementKind.REGISTRATION: ("registration_type",),
    RequirementKind.STATEMENT: ("statement_text", "statement_documents"),
}
CODE_LENGTH = 32
_NOT_CODE = re.compile(r"[^A-Z0-9]")
# A group that holds a quantifier and is itself repeated: `(a+)+`, `(\w*)*`, `(x{2,})+` ...
# (catastrophic backtracking on a long input).
_INNER = r"(?:[^()\\]|\\.)*"
_NESTED_QUANTIFIER = re.compile(
    rf"\({_INNER}(?:[+*]|\{{\d*,\d*\}}){_INNER}\)\s*(?:[+*]|\{{\d*,\d*\}})"
)


def derived_code(prefix: str, raw: str) -> str:
    """`REF_<LABEL>` etc.: upper case, every non-alphanumeric character `_`, 32 characters."""
    return _NOT_CODE.sub("_", f"{prefix}_{raw}".upper())[:CODE_LENGTH]


def check_reference_pattern(pattern: str) -> None:
    """Raise ValueError when the pattern doesn't compile or could backtrack for very long."""
    t = copy.DESTINATION_REQUIREMENTS
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(t["pattern_invalid"].format(error=exc)) from exc
    if _NESTED_QUANTIFIER.search(pattern):
        raise ValueError(t["pattern_unsafe"])


# --- end #128


class RuleSpec(_Frozen):
    """One document requirement rule: conditions over shipment facts -> one document."""

    rule_key: RuleKey
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    # Only document rules name one (#128: the other kinds derive their row code, see `row_code`).
    document_type_code: DocCode | None = None
    side: RuleSide = RuleSide.ANY
    conditions: RuleConditions = Field(default_factory=RuleConditions)
    provider: RuleProvider
    needed_by_stage: RequirementStage
    level: RequirementLevel = RequirementLevel.MANDATORY
    lead_time_days: Annotated[int, Field(ge=0, le=365)] | None = None
    priority: Annotated[int, Field(ge=0, le=1000)] = 100
    note: Annotated[str, Field(max_length=2000)] | None = None
    source_citation: Annotated[str, Field(max_length=1000)] | None = None
    is_active: bool = True
    # --- #128 destination requirements (ADR 0285)
    requirement_kind: RequirementKind = RequirementKind.DOCUMENT
    reference_label: ReferenceLabel | None = None
    # A regular expression the recorded reference must match in full.
    reference_pattern: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    registration_type: RegistrationType | None = None
    statement_text: StatementText | None = None
    # The document types that print the statement (CI, PL ...).
    statement_documents: Annotated[list[DocCode], Field(max_length=20)] = Field(
        default_factory=list
    )
    # The checkpoint the shipment can't move past while this requirement is open.
    blocks_stage: RequirementStage | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    status: FactStatus = FactStatus.TO_VERIFY
    # What still has to be checked, and how, while `status` is `to_verify`.
    verify: Annotated[str, Field(max_length=2000)] | None = None

    @field_validator("document_type_code", "registration_type", mode="before")
    @classmethod
    def _code(cls, v: object) -> object:
        return _upper(v)

    @field_validator("statement_documents", mode="before")
    @classmethod
    def _codes(cls, v: object) -> object:
        return _upper_list(v)

    @field_validator("reference_pattern")
    @classmethod
    def _pattern(cls, v: str | None) -> str | None:
        if v is not None:
            check_reference_pattern(v)
        return v

    @model_validator(mode="after")
    def _kind_fields(self) -> Self:
        t = copy.DESTINATION_REQUIREMENTS
        kind = self.requirement_kind
        if kind is RequirementKind.DOCUMENT and self.document_type_code is None:
            raise ValueError(t["document_code_required"])
        if kind is not RequirementKind.DOCUMENT and self.document_type_code is not None:
            raise ValueError(t["document_code_not_allowed"].format(kind=kind.value))
        for field, owner in _KIND_FIELDS.items():
            value = getattr(self, field)
            if owner is not kind and value:
                raise ValueError(
                    t["field_not_allowed"].format(field=field, owner=owner.value, kind=kind.value)
                )
        for field in _REQUIRED_FIELDS.get(kind, ()):
            if not getattr(self, field):
                raise ValueError(t["field_required"].format(kind=kind.value, field=field))
        if self.status is FactStatus.VERIFIED and "https://" not in (self.source_citation or ""):
            raise ValueError(t["verified_needs_https"])
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_to < self.effective_from
        ):
            raise ValueError(t["effective_order"])
        return self

    @property
    def row_code(self) -> str:
        """The key of the shipment's requirement row: the document type for document rules,
        `REF_<LABEL>`, `REG_<REGISTRATION_TYPE>` or `STMT_<RULE_KEY>` for the others."""
        match self.requirement_kind:
            case RequirementKind.REFERENCE:
                return derived_code("REF", self.reference_label or "")
            case RequirementKind.REGISTRATION:
                return derived_code("REG", self.registration_type or "")
            case RequirementKind.STATEMENT:
                return derived_code("STMT", self.rule_key)
            case _:
                assert self.document_type_code is not None
                return self.document_type_code

    def in_force(self, on: date | None) -> bool:
        """The rule applies on `on` (None: always)."""
        if on is None:
            return True
        if self.effective_from is not None and on < self.effective_from:
            return False
        return self.effective_to is None or on <= self.effective_to


class DependencySpec(_Frozen):
    """Document A can't be done before document B (BL needs SI)."""

    document_type_code: DocCode
    depends_on_type_code: DocCode
    kind: DependencyKind = DependencyKind.NEEDS_DATA

    @model_validator(mode="after")
    def _not_self(self) -> Self:
        if self.document_type_code == self.depends_on_type_code:
            raise ValueError(
                copy.RULE_PACKS["self_dependency"].format(code=self.document_type_code)
            )
        return self


class PackSnapshot(_Frozen):
    """One published (or starter) rule-pack version, as the engine sees it."""

    pack_code: str
    jurisdiction: str
    version_no: int = 1
    rules: list[RuleSpec] = Field(default_factory=list)
    dependencies: list[DependencySpec] = Field(default_factory=list)

    @field_validator("jurisdiction")
    @classmethod
    def _jurisdiction(cls, v: str) -> str:
        if not is_valid_jurisdiction(v):
            raise ValueError(f"unknown jurisdiction {v!r}")
        return v


# ---------------------------------------------------------------- output


class RuleHit(_Frozen):
    pack_code: str
    pack_version: int
    rule_key: str
    rule_name: str
    side: RuleSide
    level: RequirementLevel
    matched: list[str]


class DependencyRef(_Frozen):
    document_type_code: str
    kind: DependencyKind
    # False when the prerequisite isn't itself required by any rule: a gap in the packs.
    required: bool


class RequiredDocument(_Frozen):
    document_type_code: str
    name: str
    provider: Provider
    needed_by_stage: RequirementStage
    level: RequirementLevel
    lead_time_days: int | None
    notes: list[str]
    sources: list[str]
    reasons: list[RuleHit]
    depends_on: list[DependencyRef]
    # --- #128 destination requirements (ADR 0285): from the rule that leads.
    requirement_kind: RequirementKind = RequirementKind.DOCUMENT
    reference_label: str | None = None
    reference_pattern: str | None = None
    registration_type: str | None = None
    statement_text: str | None = None
    statement_documents: list[str] = Field(default_factory=list)
    # The earliest checkpoint any of its rules blocks.
    blocks_stage: RequirementStage | None = None
    # `to_verify` when any of its rules is; what to verify, from each.
    fact_status: FactStatus | None = None
    fact_verify: str | None = None


# ---------------------------------------------------------------- engine


def _hs_matches(code: str, prefix: str) -> bool:
    lo, _, hi = prefix.partition("-")
    head = code[: len(lo)]
    if len(head) < len(lo):
        return False
    if not hi:
        return head == lo
    return lo <= head <= hi


def match_conditions(c: RuleConditions, f: ShipmentFacts) -> list[str] | None:
    """Human-readable reasons when every condition holds, otherwise None."""
    t = copy.RULES
    why: list[str] = []
    if c.trade_directions:
        if f.trade_direction not in c.trade_directions:
            return None
        why.append(t["trade_direction"].format(value=f.trade_direction.value))
    if c.origin_countries:
        if f.origin_country not in c.origin_countries:
            return None
        why.append(t["origin_country"].format(value=f.origin_country))
    if c.origin_regions:
        hit = [r for r in c.origin_regions if f.origin_country in REGIONS[r]]
        if not hit:
            return None
        why.append(t["origin_region"].format(country=f.origin_country, value=hit[0]))
    if c.destination_countries:
        if f.destination_country not in c.destination_countries:
            return None
        why.append(t["destination_country"].format(value=f.destination_country))
    if c.destination_regions:
        hit = [r for r in c.destination_regions if f.destination_country in REGIONS[r]]
        if not hit:
            return None
        why.append(t["destination_region"].format(country=f.destination_country, value=hit[0]))
    if c.hs_prefixes:
        pair = next(
            ((code, p) for code in f.hs_codes for p in c.hs_prefixes if _hs_matches(code, p)),
            None,
        )
        if pair is None:
            return None
        why.append(t["hs_prefix"].format(code=pair[0], value=pair[1]))
    if c.product_categories:
        cats = [x for x in c.product_categories if x in f.product_categories]
        if not cats:
            return None
        why.append(t["product_category"].format(value=cats[0].value))
    if c.product_flags_any:
        flags = [x for x in c.product_flags_any if x in f.product_flags]
        if not flags:
            return None
        why.append(t["product_flag"].format(value=flags[0].value))
    if c.product_flags_none:
        if any(x in f.product_flags for x in c.product_flags_none):
            return None
        why.append(
            t["product_flag_none"].format(value=", ".join(x.value for x in c.product_flags_none))
        )
    if c.packing_materials:
        mats = [x for x in c.packing_materials if x in f.packing_materials]
        if not mats:
            return None
        why.append(t["packing_material"].format(value=mats[0].value))
    if c.payment_methods:
        if f.payment_method not in c.payment_methods:
            return None
        assert f.payment_method is not None
        why.append(t["payment_method"].format(value=f.payment_method.value))
    if c.incoterms:
        if f.incoterm not in c.incoterms:
            return None
        assert f.incoterm is not None
        why.append(t["incoterm"].format(value=f.incoterm.value))
    if c.transport_modes:
        if f.transport_mode not in c.transport_modes:
            return None
        why.append(t["transport_mode"].format(value=f.transport_mode.value))
    if c.lc_present is not None:
        if f.has_lc != c.lc_present:
            return None
        why.append(t["lc_present"] if c.lc_present else t["lc_absent"])
    if c.preference_claimed is not None:
        if f.preference_claimed != c.preference_claimed:
            return None
        why.append(t["preference_claimed"] if c.preference_claimed else t["preference_not_claimed"])
    return why or [t["always"]]


def rule_applies_to_lane(pack: PackSnapshot, rule: RuleSpec, f: ShipmentFacts) -> bool:
    if pack.jurisdiction == GLOBAL_JURISDICTION:
        return True
    at_origin = in_jurisdiction(f.origin_country, pack.jurisdiction)
    at_destination = in_jurisdiction(f.destination_country, pack.jurisdiction)
    if rule.side is RuleSide.ORIGIN:
        return at_origin
    if rule.side is RuleSide.DESTINATION:
        return at_destination
    return at_origin or at_destination


def _lane_reasons(pack: PackSnapshot, rule: RuleSpec, f: ShipmentFacts) -> list[str]:
    """Why a jurisdictional pack's rule is in play for this lane ("destination NL is in EU")."""
    if pack.jurisdiction == GLOBAL_JURISDICTION:
        return []
    t = copy.RULES
    out = []
    ends = (("origin", f.origin_country), ("destination", f.destination_country))
    for end, country in ends:
        wanted = {RuleSide.ORIGIN: "origin", RuleSide.DESTINATION: "destination"}.get(rule.side)
        if wanted not in (None, end) or not in_jurisdiction(country, pack.jurisdiction):
            continue
        if pack.jurisdiction in REGIONS:
            out.append(t[f"{end}_region"].format(country=country, value=pack.jurisdiction))
        else:
            out.append(t[f"{end}_country"].format(value=country))
    return out


def resolve_provider(provider: RuleProvider, direction: TradeDirection) -> Provider:
    """`seller` is us on an export and the supplier on an import; `buyer` the reverse."""
    if provider is RuleProvider.SELLER:
        return Provider.US if direction is TradeDirection.EXPORT else Provider.SUPPLIER
    if provider is RuleProvider.BUYER:
        return Provider.BUYER if direction is TradeDirection.EXPORT else Provider.US
    return Provider(provider.value)


def _specificity(pack: PackSnapshot, rule: RuleSpec) -> int:
    """Lower wins when rules disagree on provider: destination pack, origin pack, then global."""
    if pack.jurisdiction == GLOBAL_JURISDICTION:
        return 2
    return 1 if rule.side is RuleSide.ORIGIN else 0


def _stage_index(stage: RequirementStage) -> int:
    return STAGE_ORDER.index(stage)


def _unique(values: Iterable[str]) -> list[str]:
    seen: dict[str, None] = {}
    for v in values:
        seen.setdefault(v, None)
    return list(seen)


def required_documents(
    facts: ShipmentFacts, packs: Sequence[PackSnapshot]
) -> list[RequiredDocument]:
    """The documents this shipment needs, each with the rules that fired and its prerequisites.

    Ordered by the stage each is needed by, prerequisites before the documents that need them,
    then by document code.
    """
    hits: dict[str, list[tuple[tuple[int, int, str, str], PackSnapshot, RuleSpec, list[str]]]] = {}
    for pack in sorted(packs, key=lambda p: (p.pack_code, p.version_no)):
        for rule in pack.rules:
            if not rule.is_active or not rule_applies_to_lane(pack, rule, facts):
                continue
            if not rule.in_force(facts.on_date):  # --- #128 effective dates
                continue
            matched = match_conditions(rule.conditions, facts)
            if matched is None:
                continue
            matched = [*_lane_reasons(pack, rule, facts), *matched]
            key = (rule.priority, _specificity(pack, rule), pack.pack_code, rule.rule_key)
            hits.setdefault(rule.row_code, []).append((key, pack, rule, matched))

    deps: dict[str, dict[str, DependencyKind]] = {}
    for pack in sorted(packs, key=lambda p: (p.pack_code, p.version_no)):
        for d in pack.dependencies:
            deps.setdefault(d.document_type_code, {}).setdefault(d.depends_on_type_code, d.kind)

    docs: dict[str, RequiredDocument] = {}
    for code, found in hits.items():
        found.sort(key=lambda h: h[0])
        found = _one_kind(code, found)  # --- #128: rules of several packs meeting on one code
        lead = found[0][2]
        level = (
            RequirementLevel.MANDATORY
            if any(r.level is RequirementLevel.MANDATORY for _, _, r, _ in found)
            else RequirementLevel.CONDITIONAL
        )
        stage = min((r.needed_by_stage for _, _, r, _ in found), key=_stage_index)
        leads = [r.lead_time_days for _, _, r, _ in found if r.lead_time_days is not None]
        is_document = lead.requirement_kind is RequirementKind.DOCUMENT
        docs[code] = RequiredDocument(
            document_type_code=code,
            name=copy.DOCUMENT_TYPES.get(code, code) if is_document else lead.name,
            provider=resolve_provider(lead.provider, facts.trade_direction),
            needed_by_stage=stage,
            level=level,
            lead_time_days=max(leads) if leads else None,
            notes=_unique(r.note for _, _, r, _ in found if r.note),
            sources=_unique(r.source_citation for _, _, r, _ in found if r.source_citation),
            reasons=[
                RuleHit(
                    pack_code=p.pack_code,
                    pack_version=p.version_no,
                    rule_key=r.rule_key,
                    rule_name=r.name,
                    side=r.side,
                    level=r.level,
                    matched=m,
                )
                for _, p, r, m in found
            ],
            depends_on=[
                DependencyRef(document_type_code=pre, kind=kind, required=pre in hits)
                for pre, kind in sorted(deps.get(code, {}).items())
            ],
            **_kind_values([r for _, _, r, _ in found]),
        )
    return _ordered(docs)


# --- #128 destination requirements (ADR 0285)
def _kind_values(rules: Sequence[RuleSpec]) -> dict[str, object]:
    """The kind fields of a requirement: from the leading rule (first), the blocking checkpoint
    the earliest any rule names, `to_verify` while any rule is."""
    lead = rules[0]
    blocking = [r.blocks_stage for r in rules if r.blocks_stage is not None]
    verify = _unique(r.verify for r in rules if r.verify)
    return {
        "requirement_kind": lead.requirement_kind,
        "reference_label": lead.reference_label,
        "reference_pattern": lead.reference_pattern,
        "registration_type": lead.registration_type,
        "statement_text": lead.statement_text,
        "statement_documents": list(lead.statement_documents),
        "blocks_stage": min(blocking, key=_stage_index) if blocking else None,
        "fact_status": (
            FactStatus.TO_VERIFY
            if any(r.status is FactStatus.TO_VERIFY for r in rules)
            else FactStatus.VERIFIED
        ),
        "fact_verify": " · ".join(verify)[:2000] if verify else None,
    }


def rule_identity(r: RuleSpec) -> tuple[str, str]:
    """What a rule asks for: its kind and the value its row code comes from (case aside)."""
    kind = r.requirement_kind
    source = {
        RequirementKind.REFERENCE: r.reference_label or "",
        RequirementKind.REGISTRATION: r.registration_type or "",
        RequirementKind.STATEMENT: r.rule_key,
    }.get(kind, r.document_type_code or "")
    return kind.value, source.casefold()


# A rule that fired: (sort key, its pack, the rule, the conditions it matched).
_Hit = tuple[tuple[int, int, str, str], PackSnapshot, RuleSpec, list[str]]


def _one_kind(code: str, found: list[_Hit]) -> list[_Hit]:
    """Rules of different packs (validated one pack at a time) can still meet on one code
    without asking for the same thing. One row has one kind: a document rule's (a real document
    type is never turned into another kind), else the leading rule's; rules of another kind are
    left out of the row. The same kind spelled differently (`A-CID`, `A CID`) still merges, the
    leading rule's label and pattern kept. Both are logged."""
    identities = {rule_identity(h[2]) for h in found}
    if len(identities) == 1:
        return found
    kinds = {h[2].requirement_kind for h in found}
    keep = (
        RequirementKind.DOCUMENT
        if RequirementKind.DOCUMENT in kinds
        else found[0][2].requirement_kind
    )
    kept = [h for h in found if h[2].requirement_kind is keep]
    _log.warning(
        "requirement_code_collision",
        code=code,
        kind=keep.value,
        rules=[h[2].rule_key for h in found],
        dropped=[h[2].rule_key for h in found if h[2].requirement_kind is not keep],
    )
    return kept


def code_collisions(rules: Sequence[RuleSpec]) -> list[str]:
    """Rules that become the same requirement row without asking for the same thing: two
    spellings of a label or registration type, two rule keys of statements, or a document code
    another kind derives."""
    problems: list[str] = []
    seen: dict[str, tuple[str, tuple[str, str]]] = {}
    for r in rules:
        identity = rule_identity(r)
        code = r.row_code
        first = seen.setdefault(code, (r.rule_key, identity))
        if first[1] != identity:
            problems.append(
                copy.DESTINATION_REQUIREMENTS["code_collision"].format(
                    first=first[0], second=r.rule_key, code=code
                )
            )
    return problems


# --- end #128


def _ordered(docs: dict[str, RequiredDocument]) -> list[RequiredDocument]:
    """Topological order (prerequisites first) with (stage, code) as the deterministic tiebreak."""

    def rank(code: str) -> tuple[int, str]:
        return (_stage_index(docs[code].needed_by_stage), code)

    blockers = {
        code: {d.document_type_code for d in doc.depends_on if d.document_type_code in docs}
        for code, doc in docs.items()
    }
    dependents: dict[str, set[str]] = {code: set() for code in docs}
    for code, pre in blockers.items():
        for p in pre:
            dependents[p].add(code)
    ready = [rank(c) for c, pre in blockers.items() if not pre]
    heapq.heapify(ready)
    out: list[RequiredDocument] = []
    done: set[str] = set()
    while ready:
        _, code = heapq.heappop(ready)
        out.append(docs[code])
        done.add(code)
        for nxt in sorted(dependents[code]):
            blockers[nxt].discard(code)
            if not blockers[nxt] and nxt not in done:
                heapq.heappush(ready, rank(nxt))
    # A dependency loop across packs: keep the rest in plain (stage, code) order.
    out.extend(docs[c] for c in sorted((c for c in docs if c not in done), key=rank))
    return out


# ---------------------------------------------------------------- pack validation


def pack_problems(rules: Sequence[RuleSpec], dependencies: Sequence[DependencySpec]) -> list[str]:
    """What stops a pack version from being published. Empty means publishable."""
    problems: list[str] = []
    seen: set[str] = set()
    for r in rules:
        if r.rule_key in seen:
            problems.append(copy.RULE_PACKS["duplicate_rule_key"].format(key=r.rule_key))
        seen.add(r.rule_key)
    cycle = find_dependency_cycle(dependencies)
    if cycle:
        problems.append(copy.RULE_PACKS["dependency_cycle"].format(cycle=" -> ".join(cycle)))
    problems.extend(code_collisions(rules))  # --- #128
    return problems


def find_dependency_cycle(dependencies: Sequence[DependencySpec]) -> list[str] | None:
    graph: dict[str, list[str]] = {}
    for d in dependencies:
        graph.setdefault(d.document_type_code, []).append(d.depends_on_type_code)
    for edges in graph.values():
        edges.sort()
    white, grey, black = 0, 1, 2
    color: dict[str, int] = {}
    path: list[str] = []

    def visit(node: str) -> list[str] | None:
        color[node] = grey
        path.append(node)
        for nxt in graph.get(node, []):
            state = color.get(nxt, white)
            if state == grey:
                return [*path[path.index(nxt) :], nxt]
            if state == white:
                found = visit(nxt)
                if found:
                    return found
        path.pop()
        color[node] = black
        return None

    for node in sorted(graph):
        if color.get(node, white) == white:
            found = visit(node)
            if found:
                return found
    return None
