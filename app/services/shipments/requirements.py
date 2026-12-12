"""Required documents per shipment (ADR 0041): the rule-pack engine's answer, materialised.

`RequirementSync` is used only by `ShipmentCoordinator` (the table is part of the shipment
aggregate). It recomputes the rows deterministically from the shipment facts whenever they may
have changed, and derives each row's status from the shipment's current documents:

    no document / not started / requested / rejected  -> missing
    draft                                              -> received
    in review / discrepancy                            -> in_review
    approved / issued / submitted / accepted           -> approved
    waived by a person (with a reason)                 -> waived (whatever the documents say)

Statuses are always computed from the documents when read (no write on read paths); the stored
status is refreshed whenever the coordinator applies a proposal.

C2 (ADRs 0090, 0091, 0093): transport documents count as documents of their type (a BL draft is in
review, an issued BL approved); when VGM is declared per container the VGM requirement is the worst
of the live containers' VGM documents (one container without a VGM keeps it missing); the
customer's document rules are one more rule pack (`buyer`); rows a person added stay required.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol

from pydantic import ValidationError

from app.core import clock, copy
from app.core.constants import ProductCategory, TradeDirection, TradeFlow
from app.core.document_constants import DocumentStatus
from app.core.rules_constants import (
    GLOBAL_JURISDICTION,
    STAGE_ORDER,
    PackingMaterial,
    PaymentMethod,
    ProductFlag,
    Provider,
    RequirementKind,
    RequirementLevel,
    RequirementStage,
    RuleProvider,
    TransportMode,
)
from app.core.shipment_constants import REQUIREMENT_DONE, RequiredDocStatus
from app.core.tenancy import TenantContext
from app.models.party_document_requirement import PartyDocumentRequirement
from app.models.shipment import Shipment
from app.models.shipment_requirement import ShipmentDocRequirement
from app.packs.registry import get_pack
from app.repositories.shipment import ShipmentRepositories
from app.repositories.shipment_requirement import CargoFact, RequirementFact
from app.rules.requirements import (
    PackSnapshot,
    RequiredDocument,
    RuleConditions,
    RuleSpec,
    required_documents,
)
from app.rules.requirements import ShipmentFacts as RuleFacts
from app.services.quality.certificates import CertificateFact, coverage
from app.services.rule_pack_service import RulePackService
from app.services.trade_flow import without_home_declaration

# Facts the rules read; a change to any of these recomputes the requirements.
FACT_FIELDS = frozenset(
    {
        "trade_direction",
        "origin_country",
        "destination_country",
        "mode",
        "incoterm",
        "payment_method",
        "lc_id",
        "packing_material",
        "trade_flow",  # --- #38 trade flow: a flow may drop the home-country declaration
        "etd",  # --- #128: rules in force on the ETD (effective dates)
    }
)

# Documents that must be approved or waived before the customs declaration is filed (the
# regulatory track's `filed` guard, ADR 0071; before tracks: the docs -> customs guard).
DOCS_GUARD_STAGES = frozenset(
    {RequirementStage.PLANNING, RequirementStage.BOOKING, RequirementStage.DOCS}
)

_DOC_STATUS: dict[str, RequiredDocStatus] = {
    DocumentStatus.NOT_STARTED: RequiredDocStatus.MISSING,
    DocumentStatus.REQUESTED: RequiredDocStatus.MISSING,
    DocumentStatus.REJECTED: RequiredDocStatus.MISSING,
    DocumentStatus.DRAFT: RequiredDocStatus.RECEIVED,
    DocumentStatus.IN_REVIEW: RequiredDocStatus.IN_REVIEW,
    DocumentStatus.DISCREPANCY: RequiredDocStatus.IN_REVIEW,
    DocumentStatus.APPROVED: RequiredDocStatus.APPROVED,
    DocumentStatus.ISSUED: RequiredDocStatus.APPROVED,
    DocumentStatus.SUBMITTED: RequiredDocStatus.APPROVED,
    DocumentStatus.ACCEPTED: RequiredDocStatus.APPROVED,
}
_RANK = {
    RequiredDocStatus.MISSING: 0,
    RequiredDocStatus.RECEIVED: 1,
    RequiredDocStatus.IN_REVIEW: 2,
    RequiredDocStatus.APPROVED: 3,
}

# Shipment enums -> rule-engine enums (the engine has its own, ADR 0032).
_PAYMENT = {"cad": PaymentMethod.DP}
_PACKING = {"wood_ispm15": PackingMaterial.WOOD, "non_wood": PackingMaterial.NON_WOOD}
_PACKING_MIXED = {"mixed": PackingMaterial.MIXED}
UNKNOWN_COUNTRY = "ZZ"


class StatusFact(Protocol):
    """A document (or what counts as one) the requirement status reads."""

    @property
    def id(self) -> uuid.UUID | None: ...
    @property
    def document_type_code(self) -> str: ...
    @property
    def status(self) -> str: ...
    @property
    def created_at(self) -> datetime: ...


# The customer's document rules, as a rule pack of their own (ADR 0093).
BUYER_PACK = "buyer"
MANUAL_SOURCE = "manual"
VGM_CODE = "VGM"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def document_status(
    code: str, documents: Iterable[StatusFact]
) -> tuple[RequiredDocStatus, uuid.UUID | None]:
    """The best status among the current documents of this type (ties: the newest)."""
    best: tuple[int, datetime, StatusFact] | None = None
    for doc in documents:
        if doc.document_type_code != code:
            continue
        status = _DOC_STATUS.get(doc.status, RequiredDocStatus.MISSING)
        key = (_RANK[status], doc.created_at, doc)
        if best is None or key[:2] > best[:2]:
            best = key
    if best is None:
        return RequiredDocStatus.MISSING, None
    status = _DOC_STATUS.get(best[2].status, RequiredDocStatus.MISSING)
    return status, best[2].id


def with_vgm_coverage(
    documents: Sequence[StatusFact],
    coverage: Sequence[tuple[uuid.UUID | None, str | None]] | None,
) -> list[StatusFact]:
    """When VGM is declared per container (ADR 0091), the shipment's VGM is as far as its least
    advanced container: one fact standing for the worst container replaces the VGM documents."""
    if coverage is None:
        return list(documents)
    others = [d for d in documents if d.document_type_code != VGM_CODE]
    if not coverage:
        return others
    worst = min(
        coverage,
        key=lambda c: _RANK[_DOC_STATUS.get(c[1] or "", RequiredDocStatus.MISSING)],
    )
    status = worst[1] or DocumentStatus.NOT_STARTED.value
    return [*others, RequirementFact(worst[0], VGM_CODE, status, _EPOCH)]


def buyer_pack(rules: Sequence[PartyDocumentRequirement]) -> PackSnapshot | None:
    """The customer's live, active document rules as one global rule pack. They lead the merge
    (priority 0: their provider wins) and their instructions become the note. A rule whose stored
    conditions no longer validate is left out rather than failing the shipment."""
    specs: list[RuleSpec] = []
    for rule in rules:
        try:
            specs.append(
                RuleSpec(
                    rule_key=f"buyer.{rule.id.hex}",
                    name=copy.BUYER_RULES["rule_name"],
                    document_type_code=rule.document_type_code,
                    conditions=RuleConditions.model_validate(rule.conditions or {}),
                    provider=RuleProvider(rule.provider),
                    needed_by_stage=RequirementStage(rule.needed_by_stage),
                    level=RequirementLevel(rule.level),
                    lead_time_days=rule.lead_time_days,
                    priority=0,
                    note=buyer_note(rule),
                    source_citation=copy.BUYER_RULES["source"],
                )
            )
        except (ValidationError, ValueError):
            continue
    if not specs:
        return None
    return PackSnapshot(pack_code=BUYER_PACK, jurisdiction=GLOBAL_JURISDICTION, rules=specs)


def buyer_note(rule: PartyDocumentRequirement) -> str | None:
    """The buyer's instructions in one line for the checklist note."""
    t = copy.BUYER_RULES
    parts: list[str] = []
    if rule.originals is not None or rule.copies is not None:
        parts.append(t["sets"].format(originals=rule.originals or 0, copies=rule.copies or 0))
    if rule.legalisation and rule.legalisation != "none":
        parts.append(t["legalised"].format(how=copy.LEGALISATION_LABELS.get(rule.legalisation)))
    if rule.wording:
        parts.append(t["wording"].format(text=rule.wording))
    if rule.labelling:
        parts.append(t["labelling"].format(text=rule.labelling))
    if rule.notes:
        parts.append(rule.notes)
    return " · ".join(parts)[:2000] if parts else None


def buyer_instructions(rule: PartyDocumentRequirement) -> dict[str, Any]:
    return {
        "rule_id": str(rule.id),
        "originals": rule.originals,
        "copies": rule.copies,
        "legalisation": rule.legalisation,
        "wording": rule.wording,
        "labelling": rule.labelling,
        "notes": rule.notes,
    }


# --- #325 legalisation (ADR 0361): `legalised` is set by the legalisation service while a done
# job covers the document; a recompute keeps it.
def keep_legalised(
    fresh: dict[str, Any] | None, previous: dict[str, Any] | None
) -> dict[str, Any] | None:
    if fresh is not None and previous is not None and previous.get("legalised"):
        return {**fresh, "legalised": True}
    return fresh


# --- end #325
def live_status(
    row: ShipmentDocRequirement, documents: Sequence[StatusFact]
) -> tuple[RequiredDocStatus, uuid.UUID | None]:
    # --- #128 (ADR 0285): a reference is received once recorded; a statement always is (it
    # prints); a registration comes from the registration facts `documents` carries.
    if row.requirement_kind == RequirementKind.REFERENCE:
        status = RequiredDocStatus.RECEIVED if row.reference_value else RequiredDocStatus.MISSING
        document_id = None
    elif row.requirement_kind == RequirementKind.STATEMENT:
        status, document_id = RequiredDocStatus.RECEIVED, None
    else:
        status, document_id = document_status(row.document_type_code, documents)
    if row.waived_reason is not None:
        return RequiredDocStatus.WAIVED, document_id
    return status, document_id


def rule_facts(
    s: Shipment,
    cargo: Sequence[CargoFact],
    tenant_country: str | None,
    on: date | None = None,  # --- #128: the day the rules must be in force on
) -> RuleFacts:
    """What the rule engine sees of a shipment. Pure and deterministic."""
    direction = TradeDirection(s.trade_direction)
    origin = s.origin_country
    if origin is None:
        # Our own country is the origin of an export; an import's origin must be stated.
        origin = tenant_country if direction is TradeDirection.EXPORT else None
    payment = _PAYMENT.get(s.payment_method)
    if payment is None and s.payment_method in PaymentMethod.__members__.values():
        payment = PaymentMethod(s.payment_method)
    packing = _PACKING.get(s.packing_material or "") or _PACKING_MIXED.get(s.packing_material or "")
    hs_codes = sorted({re.sub(r"[\s.\-]", "", c.hs_code) for c in cargo if c.hs_code})
    categories = sorted(
        {
            ProductCategory(c.product_category)
            for c in cargo
            if c.product_category is not None
            and c.product_category in ProductCategory.__members__.values()
        }
    )
    flags: set[ProductFlag] = set()
    for c in cargo:
        if c.product_is_dg:
            flags.add(ProductFlag.DANGEROUS_GOODS)
        flags.update(
            ProductFlag(f) for f in c.product_flags if f in ProductFlag.__members__.values()
        )
    return RuleFacts(
        trade_direction=direction,
        origin_country=(origin or UNKNOWN_COUNTRY).upper(),
        destination_country=s.destination_country.upper(),
        transport_mode=TransportMode(s.mode),
        incoterm=s.incoterm,
        payment_method=payment,
        lc_present=True if s.lc_id is not None else None,
        hs_codes=hs_codes,
        product_categories=categories,
        product_flags=sorted(flags),
        packing_materials=[packing] if packing else [],
        on_date=on,
    )


@dataclass(frozen=True)
class DocumentFacts:
    """What the documents track and the regulatory guards read (ADR 0071)."""

    # Required documents, and those with a file on the shipment or a waiver.
    required: int = 0
    started: int = 0
    # Mandatory documents not approved or waived: all of them, and those due before customs.
    outstanding: tuple[str, ...] = ()
    pre_shipment: tuple[str, ...] = ()


@dataclass(frozen=True)
class SyncResult:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)

    def as_payload(self) -> dict[str, Any]:
        return {"added": list(self.added), "removed": list(self.removed)}


def _reasons(doc: RequiredDocument) -> list[dict[str, Any]]:
    return [hit.model_dump(mode="json") for hit in doc.reasons]


class RequirementSync:
    def __init__(self, ctx: TenantContext, repos: ShipmentRepositories) -> None:
        self._ctx = ctx
        self._r = repos

    def _packs(self) -> RulePackService:
        r = self._r
        return RulePackService(
            self._ctx,
            r.rule_packs,
            r.rule_pack_versions,
            r.requirement_rules,
            r.document_dependencies,
            r.rule_suggestions,
            r.audit,
            r.events,
        )

    async def documents(self, shipment_id: uuid.UUID) -> list[StatusFact]:
        """The facts requirement statuses come from: current documents, transport documents,
        product certificates every product on the shipment holds (ADR 0134), and the
        per-container VGM coverage."""
        documents = await self._r.requirements.current_documents(shipment_id)
        transport = await self._r.requirements.transport_facts(shipment_id)
        certified = await self.certified(shipment_id)
        registered = await self.registered(shipment_id)  # --- #128
        origin = await origin_certified(self._r, shipment_id)  # --- #317
        return with_vgm_coverage(
            [*documents, *transport, *certified, *registered, *origin],
            await self._r.vgm.coverage(shipment_id),
        )

    async def certified(self, shipment_id: uuid.UUID) -> list[RequirementFact]:
        """Certificate documents (Halal, GMP, REACH, SDS...) the shipment's products hold, valid
        today and accepted at the destination: they count as approved documents of their type."""
        destination, lines, rows = await self._r.requirements.certificate_inputs(shipment_id)
        facts = [
            CertificateFact(
                id=c.id,
                product_id=c.product_id,
                certificate_type=c.certificate_type,
                valid_from=c.valid_from,
                valid_to=c.valid_to,
                markets=tuple(c.markets),
                document_id=c.document_id,
                created_at=c.created_at,
            )
            for c in rows
        ]
        return [
            RequirementFact(
                c.document_id, c.document_type_code, DocumentStatus.APPROVED.value, c.created_at
            )
            for c in coverage(lines, facts, on=clock.now().date(), destination=destination)
        ]

    async def recompute(self, s: Shipment, *, now: datetime) -> SyncResult:
        """Materialise what the rules require now; keep rows that dropped out (not required) and
        rows a person added (still required)."""
        tenant = await self._r.tenants.get(self._ctx.tenant_id)
        facts = rule_facts(
            s,
            await self._r.requirements.cargo(s.id),
            tenant.country if tenant else None,
            on=(s.etd or now).date(),  # --- #128: in force on the ETD, else today
        )
        source, snapshots = await self._packs().snapshots()
        rules = await self._r.buyer_rules.live_for_party(s.customer_id)
        buyer = buyer_pack(rules)
        packs = [*snapshots, buyer] if buyer is not None else list(snapshots)
        by_rule = {f"buyer.{r.id.hex}": r for r in rules}
        wanted = {d.document_type_code: d for d in required_documents(facts, packs)}
        # --- #38 trade flow (ADR 0301): the home pack says whether the flow needs a home-country
        # declaration (merchant trade and transshipment don't, by default).
        wanted = without_home_declaration(
            wanted,
            get_pack(tenant.country if tenant else None),
            TradeDirection(s.trade_direction),
            TradeFlow(s.trade_flow or TradeFlow.DIRECT),
        )
        documents = await self.documents(s.id)
        existing = {r.document_type_code: r for r in await self._r.requirements.for_shipment(s.id)}
        added: list[str] = []
        removed: list[str] = []
        for code, doc in wanted.items():
            row = existing.get(code)
            values: dict[str, Any] = {
                "name": doc.name,
                "provider": doc.provider.value,
                "needed_by_stage": doc.needed_by_stage.value,
                "level": doc.level.value,
                "lead_time_days": doc.lead_time_days,
                "reasons": _reasons(doc),
                "notes": list(doc.notes),
                "sources": list(doc.sources),
                "depends_on": [d.model_dump(mode="json") for d in doc.depends_on],
                "rules_source": source,
                "computed_at": now,
                "buyer_instructions": keep_legalised(  # --- #325
                    next(
                        (
                            buyer_instructions(by_rule[hit.rule_key])
                            for hit in doc.reasons
                            if hit.pack_code == BUYER_PACK and hit.rule_key in by_rule
                        ),
                        None,
                    ),
                    row.buyer_instructions if row is not None else None,
                ),
                **kind_values(doc),  # --- #128
            }
            if row is None:
                row = await self._r.requirements.add(
                    ShipmentDocRequirement(
                        tenant_id=self._ctx.tenant_id,
                        shipment_id=s.id,
                        document_type_code=code,
                        is_required=True,
                        **values,
                    )
                )
                added.append(code)
            else:
                for key, value in values.items():
                    setattr(row, key, value)
                if not row.is_required:
                    row.is_required = True
                    added.append(code)
            self._apply_status(row, documents)
        for code, row in existing.items():
            if code in wanted:
                continue
            row.buyer_instructions = None
            if row.is_required and not row.added_manually:
                row.is_required = False
                row.computed_at = now
                removed.append(code)
        await self._r.requirements.flush()
        return SyncResult(tuple(sorted(added)), tuple(sorted(removed)))

    async def ensure(self, s: Shipment, *, now: datetime) -> None:
        """Compute once for shipments created before requirements were materialised."""
        if await self._r.requirements.count_for_shipment(s.id) == 0:
            await self.recompute(s, now=now)

    async def refresh_statuses(self, s: Shipment) -> bool:
        """Store the live statuses; True when any changed."""
        documents = await self.documents(s.id)
        changed = False
        for row in await self._r.requirements.for_shipment(s.id):
            changed |= self._apply_status(row, documents)
        await self._r.requirements.flush()
        return changed

    @staticmethod
    def _apply_status(row: ShipmentDocRequirement, documents: Sequence[StatusFact]) -> bool:
        status, document_id = live_status(row, documents)
        changed = False
        if row.status != status.value:
            row.status = status.value
            changed = True
        if row.current_document_id != document_id:
            row.current_document_id = document_id
            changed = True
        return changed

    async def outstanding(self, shipment_id: uuid.UUID) -> tuple[str, ...]:
        """Mandatory documents due before customs that aren't approved or waived (live,
        read-only): what blocks filing the declaration."""
        return (await self.document_facts(shipment_id)).pre_shipment

    async def document_facts(self, shipment_id: uuid.UUID) -> DocumentFacts:
        """Live (read-only) document facts for the status tracks."""
        documents = await self.documents(shipment_id)
        rows = await self._r.requirements.for_shipment(shipment_id, only_required=True)
        started = 0
        outstanding: list[tuple[int, str]] = []
        # --- #128: references, registrations and statements aren't documents; they hold the
        # shipment back through `blocks_stage` instead (ADR 0285).
        rows = [r for r in rows if r.requirement_kind == RequirementKind.DOCUMENT]
        for row in rows:
            status, _ = live_status(row, documents)
            if status is not RequiredDocStatus.MISSING:
                started += 1
            if row.level == RequirementLevel.MANDATORY.value and status not in REQUIREMENT_DONE:
                stage = RequirementStage(row.needed_by_stage)
                outstanding.append((STAGE_ORDER.index(stage), row.document_type_code))
        ordered = sorted(outstanding)
        return DocumentFacts(
            required=len(rows),
            started=started,
            outstanding=tuple(code for _, code in ordered),
            pre_shipment=tuple(code for i, code in ordered if STAGE_ORDER[i] in DOCS_GUARD_STAGES),
        )

    # --- #128 destination requirements (ADR 0285)
    async def registered(self, shipment_id: uuid.UUID) -> list[RequirementFact]:
        """One fact (a received document of the row's code) per registration requirement whose
        provider holds a live registration of its type today."""
        rows = [
            r
            for r in await self._r.requirements.for_shipment(shipment_id, only_required=True)
            if r.requirement_kind == RequirementKind.REGISTRATION and r.registration_type
        ]
        if not rows:
            return []
        s = await self._r.shipments.get(shipment_id)
        if s is None:
            return []
        holders = {r.id: provider_party(s, Provider(r.provider)) for r in rows}
        parties = sorted({p for p in holders.values() if isinstance(p, uuid.UUID)})
        held = await self._r.requirements.live_registrations(
            entity_id=s.entity_id, party_ids=parties, on=clock.now().date()
        )
        facts: list[RequirementFact] = []
        for row in rows:
            holder = holders[row.id]
            if holder is None:
                continue
            party = None if holder == US else holder
            wanted = registration_key(row.registration_type or "")
            match = next(
                (
                    h
                    for h in held
                    if h.party_id == party and wanted in {registration_key(n) for n in h.names}
                ),
                None,
            )
            if match is not None:
                facts.append(
                    RequirementFact(
                        match.document_id,
                        row.document_type_code,
                        DocumentStatus.DRAFT.value,
                        match.created_at,
                    )
                )
        return facts

    async def blocking(self, shipment_id: uuid.UUID) -> tuple[Blocker, ...]:
        """Open requirements that hold the shipment at a checkpoint (live, read-only), the
        earliest checkpoint first."""
        rows = [
            r
            for r in await self._r.requirements.for_shipment(shipment_id, only_required=True)
            if r.blocks_stage is not None
        ]
        if not rows:
            return ()
        documents = await self.documents(shipment_id)
        out = [
            Blocker(row.document_type_code, row.name, RequirementStage(row.blocks_stage))
            for row in rows
            if row.blocks_stage is not None and is_open(row, live_status(row, documents)[0])
        ]
        return tuple(sorted(out, key=lambda b: (STAGE_ORDER.index(b.stage), b.code)))


# The tenant itself as a requirement's provider (its own company registrations).
US = "us"
_NOT_KEY = re.compile(r"[^A-Z0-9]")


@dataclass(frozen=True)
class Blocker:
    """An open requirement and the checkpoint the shipment can't pass while it is open."""

    code: str
    name: str
    stage: RequirementStage


def kind_values(doc: RequiredDocument) -> dict[str, Any]:
    """The kind fields a requirement row copies from the engine's answer."""
    return {
        "requirement_kind": doc.requirement_kind.value,
        "reference_label": doc.reference_label,
        "reference_pattern": doc.reference_pattern,
        "registration_type": doc.registration_type,
        "statement_text": doc.statement_text,
        "statement_documents": list(doc.statement_documents),
        "blocks_stage": doc.blocks_stage.value if doc.blocks_stage else None,
        "fact_status": doc.fact_status.value if doc.fact_status else None,
        "fact_verify": doc.fact_verify,
    }


def is_open(row: ShipmentDocRequirement, status: RequiredDocStatus) -> bool:
    """Still open: a document not approved or waived; another kind not received or waived."""
    if row.requirement_kind == RequirementKind.DOCUMENT:
        return status not in REQUIREMENT_DONE
    return status is RequiredDocStatus.MISSING


def registration_key(name: str) -> str:
    """How registration types compare: upper case, non-alphanumerics as `_`."""
    return _NOT_KEY.sub("_", name.strip().upper())


def provider_party(s: Shipment, provider: Provider) -> uuid.UUID | str | None:
    """Who must hold a registration: `US` (our company registrations), a party of the shipment,
    or None when the shipment names no such party (the requirement stays open)."""
    match provider:
        case Provider.US:
            return US
        case Provider.BUYER:
            return s.customer_id
        case Provider.SUPPLIER:
            if s.shipper_id is not None:
                return s.shipper_id
            return s.customer_id if s.trade_direction == TradeDirection.IMPORT else None
        case Provider.FORWARDER:
            return s.forwarder_id
        case Provider.BROKER:
            return s.cha_id
        case _:
            return None


# --- end #128


# --- #317 origin certificates (ADR 0359)
async def origin_certified(
    repos: ShipmentRepositories, shipment_id: uuid.UUID
) -> list[RequirementFact]:
    """Issued certificates of origin on the shipment count as approved certificate-of-origin
    documents (`COO`; a preferential one also `COO_PREF`), with the uploaded certificate as the
    current document when one is linked."""
    from app.repositories.origin_certificate import OriginCertificateRepository
    from app.services.origin_certificate_service import satisfied_codes

    issued = await OriginCertificateRepository(repos.requirements.db).issued_for_shipment(
        shipment_id
    )
    return [
        RequirementFact(c.issued_document_id, code, DocumentStatus.APPROVED.value, c.updated_at)
        for c in issued
        for code in satisfied_codes(c.kind)
    ]


# --- end #317
