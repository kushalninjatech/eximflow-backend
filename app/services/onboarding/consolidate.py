"""Consolidation: raw proposals of a batch folded into the ones a person reviews (ADR 0724, #689).

Code only, no model: file content is untrusted and values are only ever compared as text. One
tenant transaction per run, with the batch row locked so two runs of a batch serialise. The run is
incremental and idempotent: new `raw` rows join the group they belong to (a `proposed` row, or a
decided one, which only counts them); a person's `edits` are never touched; a run with nothing new
changes nothing but `last_consolidated_at` (and the checks, when master data changed).
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from app.core import clock, copy
from app.core.config import get_settings
from app.core.constants import PartyRole
from app.core.exceptions import NotFoundError
from app.core.onboarding_constants import (
    FileStatus,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
)
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker
from app.models.onboarding_import import OnboardingImportFile, OnboardingProposal
from app.packs.base import normalize_tax_id
from app.repositories.imports import MasterDataLookupRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.onboarding_import import onboarding_repositories
from app.services.imports.values import parse_currency, parse_roles
from app.services.onboarding.grouping import (
    INFERRED_CONFIDENCE,
    Member,
    Merged,
    PartyCandidate,
    confidence_of,
    country_of,
    effective_values,
    fuzzy_party_match,
    group_key,
    merge_members,
    sku_key,
)
from app.services.onboarding.handlers import ConsolidationSummary
from app.services.onboarding.numbering_guess import fits, guess
from app.services.onboarding.validation import (
    Validation,
    registration_candidates,
    validate_proposals,
)
from app.validators.incoterms import parse_incoterm, validate_incoterm

_PAGE = 200
_SKU_MAX = 40
_SUMMARY_MAX = 10
_DECIDED: Final = (ProposalStatus.CREATED, ProposalStatus.LINKED, ProposalStatus.REJECTED)
_TARGETS: Final = (ProposalStatus.PROPOSED, *_DECIDED)
_DAYS = re.compile(r"(\d{1,3})\s*-?\s*days?\b", re.IGNORECASE)
# (facts key, summary key)
_SUMMARY_FIELDS: Final = (
    ("port_of_loading", "ports_of_loading"),
    ("port_of_discharge", "ports_of_discharge"),
    ("incoterm", "incoterms"),
    ("currency", "currencies"),
)


async def _drain[T](
    fetch: Callable[..., Awaitable[tuple[list[T], str | None]]], *args: Any
) -> list[T]:
    out: list[T] = []
    cursor: str | None = None
    while True:
        page, cursor = await fetch(*args, cursor=cursor, limit=_PAGE)
        out += page
        if cursor is None:
            return out


@dataclass(slots=True)
class _Group:
    kind: ProposalKind
    key: str | None
    target: OnboardingProposal | None = None
    raw: list[OnboardingProposal] = field(default_factory=list)
    # Party groups: the name and country the fuzzy match compares, and every distinct tax id
    # (normalised) of the rows in the group, so a group never ends up with two.
    name: str = ""
    country: str = ""
    taxes: set[str] = field(default_factory=set)

    def add_values(self, values: Mapping[str, str], home: str) -> None:
        if self.kind is not ProposalKind.PARTY:
            return
        if not self.name and values.get("legal_name"):
            self.name, self.country = values["legal_name"], country_of(values, home)
        if tax := normalize_tax_id(values.get("tax_id", "")):
            self.taxes.add(tax)


def _issue_json(field_name: str | None, code: str, message: str) -> dict[str, Any]:
    return {"field": field_name, "code": code, "message": message}


def _doc_key(file: OnboardingImportFile) -> str | None:
    """`invoice` or `proforma` for the numbering series a file's number belongs to."""
    kind = (file.doc_type or file.facts.get("doc_type") or "").strip()
    folded = kind.casefold()
    if kind.upper() == "PI" or "proforma" in folded or "pro forma" in folded:
        return "proforma"
    if kind.upper() == "CI" or "invoice" in folded:
        return "invoice"
    return None


def _terms(facts: Mapping[str, str]) -> dict[str, str]:
    """The party defaults a document's terms state (only what passes the same checks)."""
    out: dict[str, str] = {}
    if (currency := parse_currency(facts.get("currency", ""))) is not None:
        out["default_currency"] = currency
    if match := _DAYS.search(facts.get("payment_terms", "")):
        out["payment_terms_days"] = str(int(match.group(1)))
    text = facts.get("incoterm", "").strip()
    if text:
        parsed = parse_incoterm(text)
        term = parsed.term if parsed else text.upper()
        if validate_incoterm(term, require_place=False).ok:
            out["default_incoterm"] = term
            place = facts.get("incoterm_place", "").strip() or (
                parsed.named_place if parsed and parsed.named_place else ""
            )
            if place:
                out["default_incoterm_place"] = place
    return out


def _is_customer(row: OnboardingProposal) -> bool:
    return PartyRole.CUSTOMER in parse_roles(row.values.get("roles", ""))


def _generate_sku(name: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Z0-9]+", "-", name.upper()).strip("-")[:_SKU_MAX].strip("-") or "ITEM"
    candidate, n = base, 2
    while candidate in used:
        suffix = f"-{n}"
        candidate = f"{base[: _SKU_MAX - len(suffix)].strip('-')}{suffix}"
        n += 1
    return candidate


async def consolidate(
    ctx: TenantContext, sessions: SessionMaker, onboarding_import_id: uuid.UUID
) -> ConsolidationSummary:
    async with onboarding_repositories(ctx, sessions) as repos:
        batch = await repos.imports.get_locked(onboarding_import_id)
        if batch is None:
            raise NotFoundError(copy.ONBOARDING_IMPORT["not_found"])
        session = repos.imports.db
        home = batch.home_country
        salt = str(ctx.tenant_id)
        keys = get_settings().field_encryption_keys
        secret = keys.get_secret_value().encode() if keys is not None else None
        files = {f.id: f for f in await _drain(repos.files.for_batch, onboarding_import_id)}
        rows = await _drain(repos.proposals.for_batch, onboarding_import_id)

        merged_into: dict[uuid.UUID, list[OnboardingProposal]] = {}
        for r in rows:
            if r.status == ProposalStatus.MERGED and r.merged_into_id is not None:
                merged_into.setdefault(r.merged_into_id, []).append(r)

        # --- groups: existing targets, then the new raw rows joining them
        groups: list[_Group] = []
        index: dict[tuple[ProposalKind, str], _Group] = {}
        for r in rows:
            if r.status in _TARGETS and r.group_key:
                slot = (ProposalKind(r.kind), r.group_key)
                if slot not in index:
                    index[slot] = _Group(slot[0], r.group_key, target=r)
                    groups.append(index[slot])
                    index[slot].add_values(effective_values(r.values, r.edits), home)
                    for prev in merged_into.get(r.id, []):
                        index[slot].add_values(effective_values(prev.values, {}), home)
        raw = [r for r in rows if r.status == ProposalStatus.RAW]
        for r in raw:
            kind = ProposalKind(r.kind)
            values = effective_values(r.values, {})
            key = group_key(kind, values, home, salt=salt, secret=secret)
            g = index.get((kind, key)) if key else None
            if g is None and kind is ProposalKind.PARTY and values.get("legal_name"):
                g = _fuzzy_group(groups, values, home)
            if g is None:
                g = _Group(kind, key)
                groups.append(g)
                if key:
                    index[(kind, key)] = g
            g.raw.append(r)
            g.add_values(values, home)

        # --- facts the terms of a file give a party: only when the file names one customer
        customers = Counter(
            r.file_id
            for r in rows
            if r.kind == ProposalKind.PARTY
            and r.status in (ProposalStatus.RAW, ProposalStatus.MERGED)
            and r.file_id is not None
            and _is_customer(r)
        )
        used_skus = await _used_skus(session, rows)
        new_targets: list[tuple[_Group, OnboardingProposal]] = []
        merged_count = 0
        for g in groups:
            if g.target is not None and g.target.status in _DECIDED:
                if g.raw:
                    _fold_into_decided(g)
                    merged_count += len(g.raw)
                continue
            if not g.raw:
                continue
            old = merged_into.get(g.target.id, []) if g.target is not None else []
            members_rows = sorted([*old, *g.raw], key=lambda r: (r.created_at, r.id))
            members = [_member(r, files, customers) for r in members_rows]
            merged = merge_members(g.kind, members)
            warnings = _infer(g, merged, used_skus, home)
            if g.target is None:
                target = OnboardingProposal(
                    tenant_id=ctx.tenant_id,
                    onboarding_import_id=onboarding_import_id,
                    kind=g.kind.value,
                    status=ProposalStatus.PROPOSED.value,
                    source=merged.source,
                    group_key=g.key,
                    edits={},
                )
                _apply(target, merged, warnings)
                new_targets.append((g, target))
            else:
                g.target.source = merged.source
                _apply(g.target, merged, warnings)
            merged_count += len(g.raw)
        if new_targets:
            await repos.proposals.add_many([t for _, t in new_targets])
        created = {id(g): t for g, t in new_targets}
        for g in groups:
            owner = g.target or created.get(id(g))
            if owner is None or owner.status in _DECIDED:
                continue
            for r in g.raw:
                r.status = ProposalStatus.MERGED.value
                r.merged_into_id = owner.id
        all_rows = [*rows, *(t for _, t in new_targets)]

        # --- numbering series guessed from the printed numbers
        series = await _numbering(ctx, session, onboarding_import_id, files, all_rows)
        if series:
            await repos.proposals.add_many(series)
            all_rows += series

        # --- checks
        proposed = [r for r in all_rows if r.status == ProposalStatus.PROPOSED]
        results = await validate_proposals(ctx, session, home_country=home, proposals=proposed)
        for p in proposed:
            _store(p, results[p.id])

        summary = _summary(files.values())
        if batch.summary != summary:
            batch.summary = summary
        batch.last_consolidated_at = clock.now()
        await repos.imports.flush()
        return ConsolidationSummary(
            proposed=len(proposed),
            merged=merged_count,
            duplicates=sum(1 for p in proposed if p.duplicate_of_id is not None),
            invalid=sum(1 for p in proposed if p.errors),
        )


def _fuzzy_group(groups: Sequence[_Group], values: Mapping[str, str], home: str) -> _Group | None:
    candidates: list[PartyCandidate] = []
    by_key: dict[str, _Group] = {}
    for n, g in enumerate(groups):
        if g.kind is not ProposalKind.PARTY or not g.name:
            continue
        key = str(n)
        by_key[key] = g
        candidates.append(PartyCandidate(key, g.name, g.country, frozenset(g.taxes)))
    found = fuzzy_party_match(
        values["legal_name"], country_of(values, home), values.get("tax_id", ""), candidates
    )
    return by_key[found] if found is not None else None


def _fold_into_decided(g: _Group) -> None:
    assert g.target is not None
    for r in g.raw:
        r.status = ProposalStatus.MERGED.value
        r.merged_into_id = g.target.id
    g.target.occurrences += len(g.raw)


def _member(
    row: OnboardingProposal,
    files: Mapping[uuid.UUID, OnboardingImportFile],
    customers: Mapping[uuid.UUID, int],
) -> Member:
    values = effective_values(row.values, {})
    confidence = dict(row.field_confidence)
    inferred: set[str] = set()
    file = files.get(row.file_id) if row.file_id else None
    if (
        file is not None
        and row.kind == ProposalKind.PARTY
        and _is_customer(row)
        and row.file_id is not None
        and customers.get(row.file_id) == 1
    ):
        for name, value in _terms(file.facts).items():
            if name not in values:
                values[name] = value
                confidence[name] = INFERRED_CONFIDENCE
                inferred.add(name)
    return Member(
        values,
        confidence,
        row.evidence,
        row.source,
        str(row.file_id) if row.file_id else None,
        frozenset(inferred),
    )


async def _used_skus(session: DbSession, rows: Iterable[OnboardingProposal]) -> set[str]:
    used = {
        p.sku.strip().upper()
        for p in await MasterDataLookupRepository(session).products_for_dedupe()
    }
    for r in rows:
        if r.kind == ProposalKind.PRODUCT and r.status in _TARGETS:
            sku = effective_values(r.values, r.edits).get("sku")
            if sku:
                used.add(sku_key(sku))
    return used


def _infer(g: _Group, merged: Merged, used_skus: set[str], home: str) -> list[dict[str, Any]]:
    """Values worked out rather than read, each with its warning (confidence 0.5)."""
    warnings: list[dict[str, Any]] = []
    inferred = set(merged.inferred)
    if g.kind is ProposalKind.PRODUCT and "sku" not in merged.values and merged.values.get("name"):
        previous = g.target.values.get("sku") if g.target is not None else None
        generated = g.target is not None and any(
            w.get("code") == "sku_generated" for w in g.target.warnings
        )
        sku = (
            previous if previous and generated else _generate_sku(merged.values["name"], used_skus)
        )
        used_skus.add(sku_key(sku))
        merged.values["sku"] = sku
        merged.field_confidence["sku"] = INFERRED_CONFIDENCE
        inferred.add("sku")
        warnings.append(
            _issue_json("sku", "sku_generated", copy.ONBOARDING_IMPORT["issue.sku_generated"])
        )
    if (
        g.kind is ProposalKind.COMPANY_REGISTRATION
        and "type_code" not in merged.values
        and merged.values.get("number")
    ):
        candidates = registration_candidates(
            country_of(merged.values, home), merged.values["number"]
        )
        if len(candidates) == 1:
            merged.values["type_code"] = candidates[0].code
            merged.field_confidence["type_code"] = INFERRED_CONFIDENCE
            inferred.add("type_code")
            warnings.append(
                _issue_json(
                    "type_code",
                    "type_code_inferred",
                    copy.ONBOARDING_IMPORT["issue.type_code_inferred"],
                )
            )
    for name in sorted(merged.inferred):
        warnings.append(
            _issue_json(
                name,
                "from_document_terms",
                copy.ONBOARDING_IMPORT["issue.from_document_terms"],
            )
        )
    merged.confidence = confidence_of(merged.field_confidence)
    return warnings


def _apply(target: OnboardingProposal, merged: Merged, warnings: list[dict[str, Any]]) -> None:
    """Writes what merging found; a field is only assigned when it differs (no needless update).
    `edits` are never touched."""
    for name, value in (
        ("values", merged.values),
        ("field_confidence", merged.field_confidence),
        ("evidence", merged.evidence),
        ("confidence", merged.confidence),
        ("occurrences", merged.occurrences),
        ("warnings", warnings),
    ):
        if getattr(target, name, None) != value:
            setattr(target, name, value)


def _store(p: OnboardingProposal, v: Validation) -> None:
    errors = [_issue_json(i.field, i.code, i.message) for i in v.errors]
    warnings = [_issue_json(i.field, i.code, i.message) for i in v.warnings]
    if p.errors != errors:
        p.errors = errors
    if p.warnings != warnings:
        p.warnings = warnings
    of_type, of_id = v.duplicate_of if v.duplicate_of else (None, None)
    if (p.duplicate_of_type, p.duplicate_of_id, p.duplicate_reason) != (
        of_type,
        of_id,
        v.duplicate_reason if v.duplicate_of else None,
    ):
        p.duplicate_of_type = of_type
        p.duplicate_of_id = of_id
        p.duplicate_reason = v.duplicate_reason if v.duplicate_of else None


async def _numbering(
    ctx: TenantContext,
    session: DbSession,
    batch_id: uuid.UUID,
    files: Mapping[uuid.UUID, OnboardingImportFile],
    rows: Sequence[OnboardingProposal],
) -> list[OnboardingProposal]:
    """New `invoice` / `proforma` series proposals; one already proposed (by this step) is
    brought up to date. A series the workspace has with the same template is not proposed."""
    by_key: dict[str, list[tuple[OnboardingImportFile, str]]] = {"invoice": [], "proforma": []}
    for f in sorted(files.values(), key=lambda f: (f.created_at, f.id)):
        number = f.facts.get("number", "").strip()
        key = _doc_key(f)
        if f.status == FileStatus.READ and number and key in by_key:
            by_key[key].append((f, number))
    repo = NumberingRepository(session)
    out: list[OnboardingProposal] = []
    for key, items in by_key.items():
        found = guess([n for _, n in items])
        if found is None:
            continue
        existing = await repo.get_by_key(key)
        if existing is not None and existing.template == found.template:
            continue
        values = {
            "key": key,
            "template": found.template,
            "reset": found.reset.value,
            "next_value": str(found.next_value),
        }
        evidence = [
            {"file_id": str(f.id), "page": None, "field": "template", "quote": n}
            for f, n in items
            if fits(found.template, n)
        ][:3]
        slot = (ProposalKind.NUMBERING_SERIES, f"num:{key}")
        current = next(
            (
                r
                for r in rows
                if r.kind == slot[0] and r.group_key == slot[1] and r.status in _TARGETS
            ),
            None,
        )
        if current is None:
            out.append(
                OnboardingProposal(
                    tenant_id=ctx.tenant_id,
                    onboarding_import_id=batch_id,
                    kind=ProposalKind.NUMBERING_SERIES.value,
                    status=ProposalStatus.PROPOSED.value,
                    source=ProposalSource.RULES.value,
                    values=values,
                    edits={},
                    evidence=evidence,
                    group_key=slot[1],
                )
            )
        elif current.status == ProposalStatus.PROPOSED and current.source == ProposalSource.RULES:
            for name, value in (("values", values), ("evidence", evidence)):
                if getattr(current, name) != value:
                    setattr(current, name, value)
    return out


def _summary(files: Iterable[OnboardingImportFile]) -> dict[str, Any]:
    """Ports, Incoterms and currencies the read files state, by number of files."""
    out: dict[str, Any] = {}
    read = [f for f in files if f.status == FileStatus.READ]
    for fact, name in _SUMMARY_FIELDS:
        counts: Counter[str] = Counter()
        printed: dict[str, str] = {}
        for f in sorted(read, key=lambda f: (f.created_at, f.id)):
            value = f.facts.get(fact, "").strip()
            if value:
                folded = value.casefold()
                printed.setdefault(folded, value)
                counts[folded] += 1
        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:_SUMMARY_MAX]
        out[name] = [{"value": printed[v], "files": n} for v, n in ranked]
    return out
