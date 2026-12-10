"""Read-back from Tally (ticket #675, ADR 0733): what accountants change in Tally comes back.

A names export is compared with what EximFlow already links:

- a linked ledger or stock item whose GUID now carries another name was renamed: the link follows;
- a linked name that is gone (neither name nor GUID in a non-empty export) goes to a review list;
- a new name under the customer or supplier group (a stock item for products) that exactly one
  record matches (normalised name) is linked; several matches go to the review list, none do
  nothing.

Two halves: the pure helpers at the top (no database, deterministic, hermetic tests) and
`apply_masters` below, which reads and writes through the repositories and hands back the changes
it made, so the bridge service writes their audit rows and events.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.core import copy
from app.core.constants import AuditAction
from app.core.logging import get_logger
from app.core.tally_constants import (
    MasterKind,
    TallyMatchedBy,
    TallyReviewReason,
)
from app.models.tally import TallyPartyLedger, TallySettings
from app.repositories.tally import TallyRepositories
from app.schemas.tally import MastersExport

log = get_logger("tally.readback")

_NON_WORD = re.compile(r"[\W_]+")
DEFAULT_SUPPLIER_GROUP = "Sundry Creditors"
CUSTOMER = "customer"
SUPPLIER = "supplier"


# ================================================================ pure helpers


def normalise(value: str) -> str:
    """NFKC, case-folded, every run of non-word characters one space, stripped. Nothing else:
    legal suffixes ("Pvt Ltd") stay, so "Acme" and "Acme Pvt Ltd" are different names."""
    folded = unicodedata.normalize("NFKC", value).casefold()
    return _NON_WORD.sub(" ", folded).strip()


class _Named(Protocol):
    name: str
    parent: str | None
    guid: str | None


@dataclass(frozen=True)
class ExportedName:
    name: str
    parent: str | None
    guid: str | None


def clean_export(items: Iterable[_Named]) -> list[ExportedName]:
    """One row per name (the first wins), sorted by name. A GUID reported for two names is no
    GUID for either (Tally shouldn't do it; a wrong rename would be worse than none)."""
    by_name: dict[str, ExportedName] = {}
    for m in items:
        by_name.setdefault(m.name, ExportedName(m.name, m.parent or None, m.guid or None))
    seen: dict[str, int] = {}
    for row in by_name.values():
        if row.guid:
            seen[row.guid] = seen.get(row.guid, 0) + 1
    duplicated = {g for g, n in seen.items() if n > 1}
    if duplicated:
        log.warning("tally_export_duplicate_guid", guids=sorted(duplicated))
    return [
        ExportedName(r.name, r.parent, None if r.guid in duplicated else r.guid)
        for r in sorted(by_name.values(), key=lambda r: r.name)
    ]


@dataclass(frozen=True)
class LinkFacts:
    """A link as the planner sees it: the record's id, the Tally name and GUID it holds."""

    id: uuid.UUID
    name: str
    guid: str | None


@dataclass(frozen=True)
class Rename:
    id: uuid.UUID
    old: str
    new: str
    guid: str


@dataclass
class LinkPlan:
    learn: list[tuple[uuid.UUID, str]] = field(default_factory=list)  # (link id, guid)
    renames: list[Rename] = field(default_factory=list)
    missing: list[LinkFacts] = field(default_factory=list)


def plan_links(links: Sequence[LinkFacts], exported: Sequence[ExportedName]) -> LinkPlan:
    """What a non-empty export says about existing links. Never re-points by name alone: only a
    GUID moves a link to another name."""
    by_name = {e.name: e for e in exported}
    by_guid = {e.guid: e for e in exported if e.guid}
    plan = LinkPlan()
    for link in sorted(links, key=lambda x: (x.name, str(x.id))):
        renamed = by_guid.get(link.guid) if link.guid else None
        if renamed is not None:
            if renamed.name != link.name:
                plan.renames.append(Rename(link.id, link.name, renamed.name, renamed.guid or ""))
            continue
        present = by_name.get(link.name)
        if present is None:
            plan.missing.append(link)
        elif link.guid is None and present.guid:
            plan.learn.append((link.id, present.guid))
    return plan


@dataclass(frozen=True)
class Candidate:
    """A record a Tally name might belong to: its id, the label shown, the normalised names it
    answers to."""

    id: uuid.UUID
    label: str
    keys: frozenset[str]


@dataclass(frozen=True)
class PartyFacts:
    id: uuid.UUID
    legal_name: str
    display_name: str | None
    roles: frozenset[str]


@dataclass(frozen=True)
class ProductFacts:
    id: uuid.UUID
    name: str
    sku: str


def roles_for_group(parent: str | None, customer_group: str, supplier_group: str) -> frozenset[str]:
    """The party role a ledger under `parent` stands for (a debtor is a customer...)."""
    if not parent:
        return frozenset()
    key = normalise(parent)
    roles: set[str] = set()
    if key and key == normalise(customer_group):
        roles.add(CUSTOMER)
    if key and key == normalise(supplier_group):
        roles.add(SUPPLIER)
    return frozenset(roles)


def party_candidates(
    ledger: ExportedName,
    parties: Iterable[PartyFacts],
    *,
    customer_group: str,
    supplier_group: str,
) -> list[Candidate]:
    """Unlinked parties a new ledger could be: the role its group stands for and a legal or display
    name equal to the ledger's after normalising. Empty for a ledger outside the two groups."""
    roles = roles_for_group(ledger.parent, customer_group, supplier_group)
    key = normalise(ledger.name)
    if not roles or not key:
        return []
    found = [
        Candidate(
            p.id,
            p.legal_name,
            frozenset(k for k in (normalise(p.legal_name), normalise(p.display_name or "")) if k),
        )
        for p in parties
        if p.roles & roles
    ]
    return sorted((c for c in found if key in c.keys), key=lambda c: (c.label, str(c.id)))


def product_candidates(ledger: ExportedName, products: Iterable[ProductFacts]) -> list[Candidate]:
    """Unlinked products whose name or SKU equals the stock item's name after normalising."""
    key = normalise(ledger.name)
    if not key:
        return []
    found = [
        Candidate(p.id, p.name, frozenset(k for k in (normalise(p.name), normalise(p.sku)) if k))
        for p in products
    ]
    return sorted((c for c in found if key in c.keys), key=lambda c: (c.label, str(c.id)))


@dataclass(frozen=True)
class Match:
    """A new Tally name with the records it could belong to. `auto` is set only when exactly one
    record matches and no other new name claims it too."""

    name: ExportedName
    candidates: list[Candidate]
    auto: Candidate | None


def decide(found: Sequence[tuple[ExportedName, list[Candidate]]]) -> list[Match]:
    """Matches for the names that have any candidate, in name order. A record that is the only
    match of one name but also a candidate of another (two ledgers normalising to one party) is
    ambiguous for both: nothing is linked by the order the names came in."""
    claims: dict[uuid.UUID, int] = {}
    for _, candidates in found:
        for c in candidates:
            claims[c.id] = claims.get(c.id, 0) + 1
    matches: list[Match] = []
    for name, candidates in sorted(found, key=lambda f: f[0].name):
        if not candidates:
            continue
        single = candidates[0] if len(candidates) == 1 and claims[candidates[0].id] == 1 else None
        matches.append(Match(name, list(candidates), single))
    return matches


# ================================================================ database half


@dataclass(frozen=True)
class Change:
    """One thing read-back changed; the bridge service writes its audit row and event."""

    event: str
    subject_type: str
    subject_id: uuid.UUID
    summary: str
    changes: dict[str, object]
    payload: dict[str, object]
    audit_action: AuditAction = AuditAction.UPDATE


@dataclass
class ReadbackResult:
    changes: list[Change] = field(default_factory=list)


def _supplier_group(settings: TallySettings) -> str:
    # `supplier_group` arrives with #654; until then creditors are "Sundry Creditors".
    return str(getattr(settings, "supplier_group", None) or DEFAULT_SUPPLIER_GROUP)


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _candidates_json(candidates: Sequence[Candidate]) -> list[dict[str, str]]:
    return [{"id": str(c.id), "name": c.label} for c in candidates]


async def _open_review(
    repos: TallyRepositories,
    tenant_id: uuid.UUID,
    result: ReadbackResult,
    *,
    kind: MasterKind,
    reason: TallyReviewReason,
    name: ExportedName | None,
    fallback_name: str = "",
    candidates: Sequence[Candidate] = (),
    party_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    guid: str | None = None,
) -> None:
    tally_name = name.name if name else fallback_name
    review = await repos.reviews.open_review(
        tenant_id=tenant_id,
        kind=kind.value,
        reason=reason.value,
        tally_name=tally_name,
        tally_parent=name.parent if name else None,
        tally_guid=name.guid if name else guid,
        candidates=_candidates_json(candidates),
        party_id=party_id,
        product_id=product_id,
    )
    if review is None:
        return  # one row per name and reason: an open or closed one already says it
    result.changes.append(
        Change(
            event="tally.review_opened",
            subject_type="tally_master_review",
            subject_id=review.id,
            summary=copy.TALLY["review_opened"].format(name=tally_name),
            changes={"reason": {"to": reason.value}, "kind": {"to": kind.value}},
            payload={"review_id": str(review.id), "kind": kind.value, "reason": reason.value},
            audit_action=AuditAction.CREATE,
        )
    )


async def apply_masters(
    repos: TallyRepositories,
    tenant_id: uuid.UUID,
    masters: MastersExport,
    settings: TallySettings,
    now: datetime,
) -> ReadbackResult:
    """Compare the export with the links and update them. An empty list for a kind is "not
    exported", never "everything was deleted": that kind is skipped."""
    result = ReadbackResult()
    ledgers = clean_export(masters.ledger)
    if ledgers:
        await _ledgers(repos, tenant_id, ledgers, settings, result)
    stock = clean_export(masters.stock_item)
    if stock:
        await _stock_items(repos, tenant_id, stock, result)
    return result


async def _ledgers(
    repos: TallyRepositories,
    tenant_id: uuid.UUID,
    exported: list[ExportedName],
    settings: TallySettings,
    result: ReadbackResult,
) -> None:
    links = await repos.links.all()
    by_party = {link.party_id: link for link in links}
    plan = plan_links([LinkFacts(k.party_id, k.ledger_name, k.tally_guid) for k in links], exported)
    for party_id, guid in plan.learn:
        by_party[party_id].tally_guid = guid
    overrides = dict(settings.party_ledgers or {})
    overrides_changed = False
    for r in plan.renames:
        by_party[r.id].ledger_name = r.new
        if overrides.get(str(r.id)) == r.old:
            overrides[str(r.id)] = r.new
            overrides_changed = True
        result.changes.append(
            Change(
                event="tally.ledger_renamed",
                subject_type="party",
                subject_id=r.id,
                summary=copy.TALLY["ledger_renamed"].format(old=r.old, new=r.new),
                changes={"ledger_name": {"from": r.old, "to": r.new}},
                payload={"party_id": str(r.id), "from": r.old, "to": r.new},
            )
        )
    if overrides_changed:
        # The mapping changed under a person's feet: a new version, so a stale form is refused.
        settings.party_ledgers = overrides
        settings.version += 1
    for m in plan.missing:
        await _open_review(
            repos,
            tenant_id,
            result,
            kind=MasterKind.LEDGER,
            reason=TallyReviewReason.MISSING,
            name=None,
            fallback_name=m.name,
            party_id=m.id,
            guid=m.guid,
        )
    await _match_new_ledgers(repos, tenant_id, exported, settings, links, overrides, result)


async def _match_new_ledgers(
    repos: TallyRepositories,
    tenant_id: uuid.UUID,
    exported: list[ExportedName],
    settings: TallySettings,
    links: Sequence[TallyPartyLedger],
    overrides: dict[str, str],
    result: ReadbackResult,
) -> None:
    customer_group, supplier_group = settings.customer_group, _supplier_group(settings)
    used_names = {link.ledger_name for link in links} | set(overrides.values())
    used_guids = {link.tally_guid for link in links if link.tally_guid}
    new = [
        e
        for e in exported
        if e.name not in used_names
        and not (e.guid and e.guid in used_guids)
        and roles_for_group(e.parent, customer_group, supplier_group)
    ]
    if not new:
        return
    # A party with a person's override is linked too: never auto-link it.
    taken = {link.party_id for link in links} | {
        pid for pid in (_uuid(k) for k in overrides) if pid is not None
    }
    parties = [
        PartyFacts(i, legal, display, frozenset(roles))
        for i, legal, display, roles in await repos.readback.live_parties()
        if i not in taken
    ]
    found = [
        (
            e,
            party_candidates(
                e, parties, customer_group=customer_group, supplier_group=supplier_group
            ),
        )
        for e in new
    ]
    for match in decide(found):
        if match.auto is not None:
            linked = await repos.links.add_if_absent(
                tenant_id=tenant_id,
                party_id=match.auto.id,
                ledger_name=match.name.name,
                tally_guid=match.name.guid,
            )
            if linked:
                result.changes.append(
                    Change(
                        event="tally.ledger_matched",
                        subject_type="party",
                        subject_id=match.auto.id,
                        summary=copy.TALLY["ledger_matched"].format(name=match.name.name),
                        changes={"ledger_name": {"to": match.name.name}},
                        payload={"party_id": str(match.auto.id), "ledger_name": match.name.name},
                    )
                )
                continue
        await _open_review(
            repos,
            tenant_id,
            result,
            kind=MasterKind.LEDGER,
            reason=TallyReviewReason.AMBIGUOUS,
            name=match.name,
            candidates=match.candidates,
        )


async def _stock_items(
    repos: TallyRepositories,
    tenant_id: uuid.UUID,
    exported: list[ExportedName],
    result: ReadbackResult,
) -> None:
    links = await repos.stock_links.all()
    by_product = {link.product_id: link for link in links}
    plan = plan_links(
        [LinkFacts(k.product_id, k.stock_item_name, k.tally_guid) for k in links], exported
    )
    for product_id, guid in plan.learn:
        by_product[product_id].tally_guid = guid
    for r in plan.renames:
        by_product[r.id].stock_item_name = r.new
        result.changes.append(
            Change(
                event="tally.stock_item_renamed",
                subject_type="product",
                subject_id=r.id,
                summary=copy.TALLY["stock_item_renamed"].format(old=r.old, new=r.new),
                changes={"stock_item_name": {"from": r.old, "to": r.new}},
                payload={"product_id": str(r.id), "from": r.old, "to": r.new},
            )
        )
    for m in plan.missing:
        await _open_review(
            repos,
            tenant_id,
            result,
            kind=MasterKind.STOCK_ITEM,
            reason=TallyReviewReason.MISSING,
            name=None,
            fallback_name=m.name,
            product_id=m.id,
            guid=m.guid,
        )
    used_names = {link.stock_item_name for link in links}
    used_guids = {link.tally_guid for link in links if link.tally_guid}
    new = [
        e for e in exported if e.name not in used_names and not (e.guid and e.guid in used_guids)
    ]
    if not new:
        return
    products = [
        ProductFacts(i, name, sku)
        for i, name, sku in await repos.readback.live_products()
        if i not in by_product
    ]
    found = [(e, product_candidates(e, products)) for e in new]
    for match in decide(found):
        if match.auto is not None:
            linked = await repos.stock_links.add_if_absent(
                tenant_id=tenant_id,
                product_id=match.auto.id,
                stock_item_name=match.name.name,
                tally_guid=match.name.guid,
                matched_by=TallyMatchedBy.AUTO.value,
            )
            if linked:
                result.changes.append(
                    Change(
                        event="tally.stock_item_matched",
                        subject_type="product",
                        subject_id=match.auto.id,
                        summary=copy.TALLY["stock_item_matched"].format(name=match.name.name),
                        changes={"stock_item_name": {"to": match.name.name}},
                        payload={
                            "product_id": str(match.auto.id),
                            "stock_item_name": match.name.name,
                        },
                    )
                )
                continue
        await _open_review(
            repos,
            tenant_id,
            result,
            kind=MasterKind.STOCK_ITEM,
            reason=TallyReviewReason.AMBIGUOUS,
            name=match.name,
            candidates=match.candidates,
        )
