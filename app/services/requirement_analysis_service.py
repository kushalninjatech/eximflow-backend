"""Orders "AI analysis" of a requirement (RFQ) — the RequirementGraph of BUILD_PROMPT §8.3 as plain
code (ADR 0051):

1. A reader extracts the requirement field by field (stated / inferred / not stated, confidence,
   verbatim evidence). Validators then normalise each value (units, Incoterms, countries,
   currencies); evidence is checked against the text deterministically.
2. Products are matched to the catalogue: exact SKU/name first, then embeddings (`products`
   collection through `VectorRepository`).
3. Required documents and compliance come from the rule-pack engine, never from a model.
4. Credit exposure and term deviations ("60 days vs usual 45") come from orders and master data.
5. Gaps become a clarifying question, drafted from a template; a quotation is drafted through the
   Orders service and, when every line is priced, proposed. Both go through `ApprovalService`.

Blank requirement fields are filled from the extraction; values a person entered are never
overwritten. No model call runs inside a transaction.
"""

from __future__ import annotations

import contextlib
import hashlib
import re
import statistics
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from app.ai.readers.base import ReaderInput, UntrustedText
from app.ai.readers.intake import RequirementExtractReader, quote_found
from app.ai.schemas.intake import RequirementExtraction
from app.clients.embeddings.base import EmbeddingError
from app.clients.storage.base import ObjectStorage
from app.core import clock, copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import AIRunStatus, Channel, ProductCategory
from app.core.exceptions import AppError, NotFoundError
from app.core.intake_constants import (
    REQUIREMENT_WORKFLOW,
    MatchMethod,
    RequirementAnalysisStatus,
    TermDeviationKind,
)
from app.core.integration_constants import ThreadChannel
from app.core.logging import get_logger
from app.core.order_constants import (
    EvidenceSource,
    FieldStatus,
    IncotermCode,
    PaymentMethod,
    RequirementField,
)
from app.core.provenance import ContentProvenance, Provenance
from app.core.rules_constants import ProductFlag
from app.core.tenancy import TenantContext
from app.db.session import DbSession, SessionMaker, tenant_session
from app.models.intake import RequirementAnalysis
from app.models.orders import Requirement, RequirementLine
from app.models.party import Contact, Party
from app.models.tenant import Tenant
from app.repositories.identity import TenantRepository
from app.repositories.intake import CatalogueItem, IntakeRepositories
from app.repositories.message import MessageThreadRepository
from app.repositories.unit_of_work import UnitOfWork
from app.rules.requirements import ShipmentFacts
from app.schemas.approval import ProposalCreate, Reasoning
from app.schemas.intake import (
    CreditRead,
    EvidenceQuote,
    FieldResult,
    ProductMatchRead,
    RequiredDocumentRead,
    RequirementAnalysisRead,
    TermDeviationRead,
)
from app.schemas.orders import (
    Evidence,
    FieldAnalysis,
    QuotationDraftRequest,
    RequirementLineIn,
    RequirementUpdate,
)
from app.services.approval_service import ApprovalSettings
from app.services.intake.drafts import QuoteLine, clarify_body, quotation_body
from app.services.intake.wiring import (
    approval_service,
    order_repositories,
    requirement_service,
    rule_pack_service,
)
from app.services.product_index_service import ProductIndexService
from app.services.requirement_service import RequirementService
from app.validators.iso import validate_country, validate_currency
from app.validators.units import normalize_unit

log = get_logger("requirement.analysis")

SUBJECT = "requirement"
# Fields a quotation can't be priced without; "not stated" here is a gap to ask about.
QUOTE_FIELDS: tuple[str, ...] = (
    "product",
    "quantity",
    "packing",
    "incoterm",
    "delivery_window",
    "payment_terms",
    "destination",
)
FIELD_KEYS: tuple[str, ...] = (
    "product",
    "grade",
    "quantity",
    "packing",
    "incoterm",
    "delivery_window",
    "payment_terms",
    "documents_requested",
    "destination",
    "currency",
)
MIN_FIELD_CONFIDENCE = 0.5
SEMANTIC_MIN_SCORE = 0.70  # cosine; to be calibrated on the RFQ golden set (ADR 0051)
UNVERIFIED_EVIDENCE_FACTOR = 0.5
_LOCODE = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}$")


@dataclass
class Normalised:
    """The extraction after validators: typed values plus the per-field result for the panel."""

    results: dict[str, FieldResult] = field(default_factory=dict)
    product: str | None = None
    grade: str | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    packing: str | None = None
    incoterm: IncotermCode | None = None
    incoterm_place: str | None = None
    earliest: date | None = None
    latest: date | None = None
    payment_text: str | None = None
    payment_days: int | None = None
    payment_method: PaymentMethod | None = None
    documents: list[str] = field(default_factory=list)
    country: str | None = None
    place: str | None = None
    currency: str | None = None

    @property
    def gaps(self) -> list[str]:
        out: list[str] = []
        for key in QUOTE_FIELDS:
            r = self.results.get(key)
            if (
                r is None
                or r.status == "not_stated"
                or r.value is None
                or (r.confidence is not None and r.confidence < Decimal(str(MIN_FIELD_CONFIDENCE)))
            ):
                out.append(key)
        return out


def _conf(value: float, found: bool, stated: bool) -> Decimal:
    if stated and not found:
        value *= UNVERIFIED_EVIDENCE_FACTOR
    return Decimal(str(round(value, 4)))


def normalise(out: RequirementExtraction, sources: Sequence[UntrustedText]) -> Normalised:
    """Validators over the reader's output (hard rule 6). A value a validator rejects is kept
    as text with an issue and does not fill a typed column."""
    n = Normalised()

    def put(key: str, status: str, value: str | None, conf: float, quote: str | None) -> None:
        stated = status != "not_stated"
        found = quote_found(quote, sources)
        n.results[key] = FieldResult(
            status=status,
            value=value if stated else None,
            confidence=_conf(conf, found, stated),
            evidence=[EvidenceQuote(quote=quote, found=found)] if quote and stated else [],
            issues=[] if (found or not stated) else ["evidence_not_found"],
        )

    f = out.product
    put("product", f.status, f.value, f.confidence, f.evidence)
    n.product = f.value if f.status != "not_stated" else None
    f = out.grade
    put("grade", f.status, f.value, f.confidence, f.evidence)
    n.grade = f.value if f.status != "not_stated" else None
    f = out.packing
    put("packing", f.status, f.value, f.confidence, f.evidence)
    n.packing = f.value if f.status != "not_stated" else None

    q = out.quantity
    q_text = f"{q.amount} {q.unit}".strip() if q.amount else None
    put("quantity", q.status, q_text, q.confidence, q.evidence)
    if q.status != "not_stated" and q.amount and q.unit:
        unit = normalize_unit(q.unit)
        try:
            amount = Decimal(q.amount)
        except InvalidOperation:  # pragma: no cover - the schema pattern rules it out
            amount = Decimal(0)
        if unit.ok and unit.value is not None and amount > 0:
            n.quantity, n.unit = amount, unit.value
        else:
            n.results["quantity"].issues.append("unit_unclear" if not unit.ok else "quantity")
            n.results["quantity"].value = None

    inc = out.incoterm
    inc_text = " ".join(x for x in (inc.code.value if inc.code else None, inc.place) if x) or None
    put("incoterm", inc.status, inc_text, inc.confidence, inc.evidence)
    if inc.status != "not_stated" and inc.code is not None:
        n.incoterm, n.incoterm_place = inc.code, inc.place

    w = out.delivery_window
    w_text = " to ".join(d.isoformat() for d in (w.earliest, w.latest) if d) or None
    put("delivery_window", w.status, w_text, w.confidence, w.evidence)
    if w.status != "not_stated":
        if w.earliest and w.latest and w.earliest > w.latest:
            n.results["delivery_window"].issues.append("window_order")
            n.results["delivery_window"].value = None
        else:
            n.earliest, n.latest = w.earliest, w.latest

    p = out.payment_terms
    put("payment_terms", p.status, p.text, p.confidence, p.evidence)
    if p.status != "not_stated":
        n.payment_text, n.payment_days, n.payment_method = p.text, p.days, p.method

    d = out.documents_requested
    put("documents_requested", d.status, ", ".join(d.items) or None, d.confidence, d.evidence)
    if d.status != "not_stated":
        n.documents = [i.strip()[:200] for i in d.items if i.strip()][:30]

    dest = out.destination
    dest_text = ", ".join(x for x in (dest.place, dest.country) if x) or None
    put("destination", dest.status, dest_text, dest.confidence, dest.evidence)
    if dest.status != "not_stated":
        if dest.country:
            country = validate_country(dest.country)
            if country.ok:
                n.country = country.value
            else:
                n.results["destination"].issues.append("country_unknown")
        n.place = dest.place

    c = out.currency
    put("currency", c.status, c.code, c.confidence, c.evidence)
    if c.status != "not_stated" and c.code:
        currency = validate_currency(c.code, tradable=True)
        if currency.ok:
            n.currency = currency.value
        else:
            n.results["currency"].issues.append("currency_unknown")
            n.results["currency"].value = None
    return n


FIELD_MAP: dict[str, RequirementField] = {
    "product": RequirementField.PRODUCT,
    "grade": RequirementField.GRADE,
    "quantity": RequirementField.QUANTITY,
    "packing": RequirementField.PACKING,
    "incoterm": RequirementField.INCOTERM,
    "delivery_window": RequirementField.DELIVERY_WINDOW,
    "payment_terms": RequirementField.PAYMENT_TERMS,
    "documents_requested": RequirementField.DOCUMENTS_REQUESTED,
    "destination": RequirementField.DESTINATION,
    "currency": RequirementField.CURRENCY,
}


def field_analysis(
    n: Normalised, message_id: uuid.UUID | None
) -> dict[RequirementField, FieldAnalysis]:
    source = EvidenceSource.MESSAGE if message_id else EvidenceSource.MANUAL
    out: dict[RequirementField, FieldAnalysis] = {}
    for key, r in n.results.items():
        out[FIELD_MAP[key]] = FieldAnalysis(
            status=FieldStatus(r.status),
            confidence=r.confidence,
            evidence=[
                Evidence(source=source, ref_id=message_id, quote=e.quote[:1000]) for e in r.evidence
            ],
        )
    return out


def _fold(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def exact_match(requested: str, catalogue: Sequence[CatalogueItem]) -> CatalogueItem | None:
    """SKU anywhere in the request, or the catalogue name equal to / contained in it."""
    folded = _fold(requested)
    if not folded:
        return None
    padded = f" {folded} "
    for p in catalogue:
        if f" {_fold(p.sku)} " in padded:
            return p
    best: CatalogueItem | None = None
    for p in catalogue:
        name = _fold(p.name)
        matches = bool(name) and (name == folded or f" {name} " in padded)
        if matches and (best is None or len(name) > len(_fold(best.name))):
            best = p
    return best


def usual_days(party: Party | None, history: Sequence[int]) -> int | None:
    if party is not None and party.payment_terms_days is not None:
        return party.payment_terms_days
    if not history:
        return None
    return int(statistics.median(history))


def _most_common(values: Sequence[str | None]) -> str | None:
    counts = Counter(v for v in values if v)
    return counts.most_common(1)[0][0] if counts else None


class RequirementAnalysisService:
    def __init__(
        self,
        sessions: SessionMaker,
        *,
        storage: ObjectStorage,
        reader: RequirementExtractReader,
        products: ProductIndexService | None = None,
        approvals: ApprovalSettings | None = None,
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._reader = reader
        self._products = products
        self._approvals = approvals or ApprovalSettings()

    # ------------------------------------------------------------------ read

    async def get(self, ctx: TenantContext, requirement_id: uuid.UUID) -> RequirementAnalysisRead:
        async with tenant_session(ctx, self._sessions) as s:
            repos = IntakeRepositories(s)
            if await order_repositories(s).requirements.get_one(requirement_id) is None:
                raise NotFoundError(copy.ORDERS["requirement_not_found"])
            row = await repos.requirement_analyses.for_requirement(requirement_id)
            if row is None:
                raise NotFoundError(copy.INTAKE["requirement_not_analysed"])
            return to_read(row)

    # ------------------------------------------------------------------ analyse

    async def analyse(
        self, ctx: TenantContext, requirement_id: uuid.UUID
    ) -> RequirementAnalysisRead:
        loaded = await self._load(ctx, requirement_id)
        sources = await self._texts(ctx, loaded)
        result = await self._reader.read(
            ctx, ReaderInput(items=sources), workflow=REQUIREMENT_WORKFLOW, node="extract"
        )
        if result.status is AIRunStatus.DEFERRED or not result.ok or result.output is None:
            status = (
                RequirementAnalysisStatus.DEFERRED
                if result.status is AIRunStatus.DEFERRED
                else RequirementAnalysisStatus.NEEDS_REVIEW
            )
            return await self._save_failure(
                ctx, requirement_id, status, result.reason or status.value, result.run.id
            )
        n = normalise(result.output, sources)
        matches = await self._match(ctx, n, loaded.catalogue)
        return await self._persist(
            ctx,
            loaded,
            n,
            matches,
            run_id=result.run.id,
            model=result.model,
            prompt_version=result.prompt_version,
        )

    # ------------------------------------------------------------------ steps

    async def _load(self, ctx: TenantContext, requirement_id: uuid.UUID) -> _Loaded:
        async with tenant_session(ctx, self._sessions) as s:
            repos = IntakeRepositories(s)
            req = await order_repositories(s).requirements.get_one(requirement_id)
            if req is None:
                raise NotFoundError(
                    copy.ORDERS["requirement_not_found"],
                    context={"requirement_id": str(requirement_id)},
                )
            lines = await repos.lookup.requirement_lines(req.id)
            loaded = _Loaded(
                requirement_id=req.id,
                ref=req.ref,
                message_id=req.source_message_id,
                manual_text=_manual_text(req, lines),
                catalogue=await repos.lookup.catalogue(),
            )
            if req.source_message_id is not None:
                message = await repos.lookup.message(req.source_message_id)
                if message is not None:
                    loaded.body_key = message.body_text_key
                    loaded.subject = message.subject
                    loaded.preview = message.preview
                    analysis = await repos.analyses.by_message(message.id)
                    loaded.translation_key = analysis.translation_key if analysis else None
            return loaded

    async def _texts(self, ctx: TenantContext, loaded: _Loaded) -> list[UntrustedText]:
        if loaded.message_id is None:
            return [UntrustedText(loaded.manual_text or "(empty)", source="manual")]
        body = loaded.preview or ""
        if loaded.body_key:
            with contextlib.suppress(NotFoundError):
                body = (await self._storage.get(ctx, loaded.body_key)).decode("utf-8", "replace")
        subject = f"Subject: {loaded.subject}\n\n" if loaded.subject else ""
        items = [UntrustedText(subject + body, source="email", ref=str(loaded.message_id))]
        if loaded.translation_key:
            try:
                english = await self._storage.get(ctx, loaded.translation_key)
                items.append(UntrustedText(english.decode("utf-8", "replace"), "translation"))
            except NotFoundError:
                pass
        if loaded.manual_text:
            items.append(UntrustedText(loaded.manual_text, source="manual"))
        return items

    async def _match(
        self, ctx: TenantContext, n: Normalised, catalogue: Sequence[CatalogueItem]
    ) -> list[ProductMatchRead]:
        requested = " ".join(x for x in (n.product, n.grade) if x)
        if not requested:
            return []
        exact = exact_match(requested, catalogue)
        if exact is not None:
            return [
                ProductMatchRead(
                    line_no=1,
                    requested=requested[:300],
                    product_id=exact.id,
                    sku=exact.sku,
                    name=exact.name,
                    method=MatchMethod.EXACT,
                    score=1.0,
                )
            ]
        hits = []
        if self._products is not None:
            try:
                hits = await self._products.search(ctx, requested)
            except EmbeddingError:
                log.warning("product_search_unavailable")
        by_id = {p.id: p for p in catalogue}
        live = [h for h in hits if h.product_id in by_id]
        top = live[0] if live and live[0].score >= SEMANTIC_MIN_SCORE else None
        chosen = by_id[top.product_id] if top else None
        return [
            ProductMatchRead(
                line_no=1,
                requested=requested[:300],
                product_id=chosen.id if chosen else None,
                sku=chosen.sku if chosen else None,
                name=chosen.name if chosen else None,
                method=MatchMethod.SEMANTIC if chosen else MatchMethod.NONE,
                score=round(top.score, 4) if top else (round(live[0].score, 4) if live else 0.0),
                alternatives=[
                    h.product_id for h in live if not chosen or h.product_id != chosen.id
                ][:3],
            )
        ]

    async def _save_failure(
        self,
        ctx: TenantContext,
        requirement_id: uuid.UUID,
        status: RequirementAnalysisStatus,
        reason: str,
        run_id: uuid.UUID,
    ) -> RequirementAnalysisRead:
        async with tenant_session(ctx, self._sessions) as s:
            repos = IntakeRepositories(s)
            row = await repos.requirement_analyses.for_requirement(requirement_id, lock=True)
            if row is None:
                row = await repos.requirement_analyses.add(
                    RequirementAnalysis(
                        tenant_id=ctx.tenant_id,
                        requirement_id=requirement_id,
                        status=status.value,
                        reason=reason[:64],
                        analysed_at=clock.now(),
                        ai_run_id=run_id,
                    )
                )
            else:
                row.status, row.reason, row.ai_run_id = status.value, reason[:64], run_id
                row.runs += 1
                row.analysed_at = clock.now()
                await repos.requirement_analyses.flush()
            return to_read(row)

    async def _persist(
        self,
        ctx: TenantContext,
        loaded: _Loaded,
        n: Normalised,
        matches: list[ProductMatchRead],
        *,
        run_id: uuid.UUID,
        model: str | None,
        prompt_version: str | None,
    ) -> RequirementAnalysisRead:
        async with tenant_session(ctx, self._sessions) as s:
            repos = IntakeRepositories(s)
            service = await requirement_service(ctx, s)
            orders = order_repositories(s)
            req = await orders.requirements.get_one(loaded.requirement_id, lock=True)
            if req is None:  # pragma: no cover - deleted between the read and the write
                raise NotFoundError(copy.ORDERS["requirement_not_found"])
            lines = await repos.lookup.requirement_lines(req.id)
            notes: list[str] = []
            product_id = matches[0].product_id if matches else None
            update = _fill_blanks(req, lines, n, product_id, loaded.message_id)
            try:
                async with UnitOfWork(s).savepoint():
                    await service.update(req.id, update, expected_version=req.version)
            except (AppError, ValidationError) as exc:
                notes.append(f"Requirement not updated: {type(exc).__name__}")
                log.warning("requirement_fill_failed", error=type(exc).__name__)
            await orders.requirements.refresh(req)
            party = await repos.lookup.party(req.customer_id) if req.customer_id else None
            tenant = await TenantRepository(s).get(ctx.tenant_id)

            products = await repos.lookup.products([m.product_id for m in matches if m.product_id])
            documents, compliance = await self._documents(ctx, s, req, n, products, tenant)
            credit, deviations = await self._credit_and_terms(repos, party, n)
            held, contact = await self._recipient(repos, s, req, party)

            gaps = n.gaps
            question = (
                clarify_body(contact.name if contact else None, gaps, req.ref) if gaps else None
            )
            row = await repos.requirement_analyses.for_requirement(req.id, lock=True)
            clarifying_id = await self._propose_clarify(
                ctx, s, req, party, contact, held, gaps, question, run_id
            )
            quotation_id, quotation_approval = await self._quotation(
                ctx, s, service, req, party, contact, held, gaps, row, run_id, notes
            )
            if party is None:
                notes.append("No customer on this requirement: link one to draft replies.")
            elif contact is None:
                notes.append(copy.INTAKE["no_recipient"])
            if held:
                notes.append(copy.RISK["held"])

            values: dict[str, Any] = {
                "status": RequirementAnalysisStatus.COMPLETED.value,
                "reason": None,
                "analysed_at": clock.now(),
                "fields": {k: v.model_dump(mode="json") for k, v in n.results.items()},
                "gaps": gaps,
                "product_matches": [m.model_dump(mode="json") for m in matches],
                "required_documents": [d.model_dump(mode="json") for d in documents],
                "compliance_notes": [c[:300] for c in compliance][:30],
                "credit": credit.model_dump(mode="json") if credit else None,
                "term_deviations": [d.model_dump(mode="json") for d in deviations],
                "clarifying_question": question[:2000] if question else None,
                "clarifying_approval_id": clarifying_id,
                "quotation_id": quotation_id,
                "quotation_approval_id": quotation_approval,
                "notes": [x[:300] for x in notes][:20],
                "ai_run_id": run_id,
                "model": model,
                "prompt_version": prompt_version,
            }
            if row is None:
                row = await repos.requirement_analyses.add(
                    RequirementAnalysis(tenant_id=ctx.tenant_id, requirement_id=req.id, **values)
                )
            else:
                for key, value in values.items():
                    setattr(row, key, value)
                row.runs += 1
                await repos.requirement_analyses.flush()
            await orders.events.append(
                ctx,
                type="requirement.analysed",
                subject_type=SUBJECT,
                subject_id=req.id,
                payload={
                    "gaps": gaps,
                    "quotation_id": str(quotation_id) if quotation_id else None,
                    "documents": len(documents),
                },
            )
            return to_read(row)

    async def _documents(
        self,
        ctx: TenantContext,
        s: DbSession,
        req: Requirement,
        n: Normalised,
        products: Sequence[CatalogueItem],
        tenant: Tenant | None,
    ) -> tuple[list[RequiredDocumentRead], list[str]]:
        destination = req.destination_country or n.country
        if destination is None or tenant is None:
            return [], ["Required documents need the destination country."]
        origin = next((p.origin_country for p in products if p.origin_country), None)
        categories = [
            ProductCategory(p.category)
            for p in products
            if p.category in ProductCategory._value2member_map_
        ]
        flags: set[ProductFlag] = set()
        for p in products:
            raw = p.attributes.get("flags") if isinstance(p.attributes, dict) else None
            if isinstance(raw, list):
                flags.update(
                    ProductFlag(f)
                    for f in raw
                    if isinstance(f, str) and f in ProductFlag._value2member_map_
                )
        try:
            facts = ShipmentFacts(
                trade_direction=req.trade_direction,
                origin_country=origin or tenant.country,
                destination_country=destination,
                incoterm=req.incoterm or (n.incoterm.value if n.incoterm else None),
                payment_method=n.payment_method,
                hs_codes=[p.hs_code for p in products if p.hs_code],
                product_categories=categories,
                product_flags=sorted(flags),
                on_date=req.delivery_from or n.earliest,
            )
        except ValidationError:
            return [], ["Required documents could not be worked out from these facts."]
        preview = await rule_pack_service(ctx, s).preview(facts)
        docs = [
            RequiredDocumentRead(
                code=d.document_type_code,
                name=d.name,
                level=d.level.value,
                provider=d.provider.value,
                reasons=[r.rule_name for r in d.reasons][:5],
            )
            for d in preview.documents
        ]
        compliance = [f"{d.name}: {note}" for d in preview.documents for note in d.notes]
        known = {_fold(d.name) for d in docs} | {_fold(d.code) for d in docs}
        for asked in n.documents:
            if _fold(asked) not in known:
                compliance.append(f"Buyer also asks for: {asked}")
        return docs, compliance

    async def _credit_and_terms(
        self, repos: IntakeRepositories, party: Party | None, n: Normalised
    ) -> tuple[CreditRead | None, list[TermDeviationRead]]:
        deviations: list[TermDeviationRead] = []
        if party is None:
            return None, deviations
        exposure = await repos.lookup.exposure(party.id)
        currency = party.credit_limit_currency or (exposure[0].currency if exposure else None)
        open_row = next((e for e in exposure if e.currency == currency), None)
        open_amount = open_row.amount if open_row else Decimal(0)
        limit = party.credit_limit_amount
        over = limit is not None and open_amount >= limit
        credit = CreditRead(
            currency=currency,
            open_amount=open_amount,
            open_orders=open_row.orders if open_row else 0,
            limit=limit,
            available=(limit - open_amount) if limit is not None else None,
            over_limit=over,
        )
        if over and limit is not None and currency:
            deviations.append(
                TermDeviationRead(
                    kind=TermDeviationKind.CREDIT_LIMIT,
                    requested=str(open_amount),
                    usual=str(limit),
                    message=copy.TERM_DEVIATIONS["credit_limit"].format(
                        exposure=f"{open_amount:.2f}", limit=f"{limit:.2f}", currency=currency
                    ),
                )
            )
        usual = usual_days(party, await repos.lookup.shipment_payment_days(party.id))
        if n.payment_days is not None and usual is not None and n.payment_days != usual:
            deviations.append(_deviation(TermDeviationKind.PAYMENT_DAYS, n.payment_days, usual))
        habits = await repos.lookup.order_habits(party.id)
        usual_method = _most_common([h.payment_method for h in habits])
        if n.payment_method is not None and usual_method and n.payment_method.value != usual_method:
            deviations.append(
                _deviation(TermDeviationKind.PAYMENT_METHOD, n.payment_method.value, usual_method)
            )
        usual_incoterm = _most_common([h.incoterm for h in habits])
        if n.incoterm is not None and usual_incoterm and n.incoterm.value != usual_incoterm:
            deviations.append(
                _deviation(TermDeviationKind.INCOTERM, n.incoterm.value, usual_incoterm)
            )
        usual_currency = party.default_currency or _most_common([h.currency for h in habits])
        if n.currency and usual_currency and n.currency != usual_currency:
            deviations.append(_deviation(TermDeviationKind.CURRENCY, n.currency, usual_currency))
        return credit, deviations

    async def _recipient(
        self, repos: IntakeRepositories, s: DbSession, req: Requirement, party: Party | None
    ) -> tuple[bool, Contact | None]:
        """(is the source conversation held, the contact to write to). From master data only."""
        held = False
        channel = Channel.EMAIL
        sender: str | None = None
        if req.source_message_id is not None:
            message = await repos.lookup.message(req.source_message_id)
            if message is not None:
                thread = await MessageThreadRepository(s).get(message.thread_id)
                held = bool(thread and thread.held)
                channel = (
                    Channel.WHATSAPP
                    if message.channel == ThreadChannel.WHATSAPP.value
                    else Channel.EMAIL
                )
                sender = message.from_address
        if party is None:
            return held, None
        return held, await repos.lookup.reply_contact(party.id, sender, channel.value)

    async def _propose_clarify(
        self,
        ctx: TenantContext,
        s: DbSession,
        req: Requirement,
        party: Party | None,
        contact: Contact | None,
        held: bool,
        gaps: list[str],
        question: str | None,
        run_id: uuid.UUID,
    ) -> uuid.UUID | None:
        if not gaps or question is None or party is None or contact is None or held:
            return None
        labels = ", ".join(copy.REQUIREMENT_FIELD_QUESTIONS[g] for g in gaps)
        digest = hashlib.sha256(",".join(gaps).encode()).hexdigest()[:12]
        name = party.display_name or party.legal_name
        proposal = ProposalCreate(
            automation=AutomationKey.SMART_INBOX,
            action_type=ActionType.SEND_MESSAGE,
            summary=copy.INTAKE["clarify_summary"].format(party=name, fields=labels)[:300],
            subject_type=SUBJECT,
            subject_id=req.id,
            channel=_channel(contact),
            recipient_party_id=party.id,
            recipient_contact_ids=[contact.id],
            payload={"subject": f"Your enquiry {req.ref}", "body": question},
            reasoning=Reasoning(
                trigger=copy.INTAKE["clarify_trigger"].format(ref=req.ref, fields=labels)[:2000],
                reasoning=copy.INTAKE["clarify_reasoning"],
                if_approved=copy.INTAKE["reply_if_approved"].format(contact=contact.name),
            ),
            ai_run_id=run_id,
            dedupe_key=f"requirement:{req.id}:clarify:{digest}",
            # Gaps a reader found in an outside enquiry; the question is our template.
            trigger_provenance=Provenance.AI_UNTRUSTED_INPUT,
            content_provenance=ContentProvenance.TEMPLATE,
        )
        return await self._propose(ctx, s, proposal)

    async def _quotation(
        self,
        ctx: TenantContext,
        s: DbSession,
        service: RequirementService,
        req: Requirement,
        party: Party | None,
        contact: Contact | None,
        held: bool,
        gaps: list[str],
        row: RequirementAnalysis | None,
        run_id: uuid.UUID,
        notes: list[str],
    ) -> tuple[uuid.UUID | None, uuid.UUID | None]:
        if req.customer_id is None or "quantity" in gaps or "product" in gaps:
            return (row.quotation_id if row else None), (row.quotation_approval_id if row else None)
        if row is not None and row.quotation_id is not None:
            return row.quotation_id, row.quotation_approval_id
        try:
            async with UnitOfWork(s).savepoint():
                quotation = await service.draft_quotation(req.id, QuotationDraftRequest())
        except AppError as exc:
            notes.append(f"Quotation not drafted: {exc.message}"[:300])
            return None, None
        priced = all(ln.unit_price is not None for ln in quotation.lines)
        if not priced:
            notes.append(f"Quotation {quotation.ref} is drafted; add prices before sending it.")
        if not priced or party is None or contact is None or held:
            return quotation.id, None
        body = quotation_body(
            contact.name,
            ref=quotation.ref,
            currency=quotation.currency,
            lines=[
                QuoteLine(ln.description, ln.quantity, ln.unit, ln.unit_price)
                for ln in quotation.lines
            ],
            incoterm=" ".join(x for x in (quotation.incoterm, quotation.incoterm_place) if x),
            payment_terms=quotation.payment_terms,
            valid_until=quotation.valid_until,
        )
        name = party.display_name or party.legal_name
        proposal = ProposalCreate(
            automation=AutomationKey.SMART_INBOX,
            action_type=ActionType.SEND_MESSAGE,
            summary=copy.INTAKE["quotation_summary"].format(ref=quotation.ref, party=name)[:300],
            subject_type="quotation",
            subject_id=quotation.id,
            channel=_channel(contact),
            recipient_party_id=party.id,
            recipient_contact_ids=[contact.id],
            payload={"subject": f"Quotation {quotation.ref}", "body": body},
            reasoning=Reasoning(
                trigger=copy.INTAKE["quotation_trigger"].format(ref=req.ref, party=name)[:2000],
                reasoning=copy.INTAKE["quotation_reasoning"],
                if_approved=copy.INTAKE["quotation_if_approved"].format(contact=contact.name),
            ),
            ai_run_id=run_id,
            dedupe_key=f"requirement:{req.id}:quotation:{quotation.id}",
            trigger_provenance=Provenance.AI_UNTRUSTED_INPUT,
            content_provenance=ContentProvenance.TEMPLATE,
        )
        return quotation.id, await self._propose(ctx, s, proposal)

    async def _propose(
        self, ctx: TenantContext, s: DbSession, proposal: ProposalCreate
    ) -> uuid.UUID | None:
        try:
            async with UnitOfWork(s).savepoint():
                outcome = await approval_service(ctx, s, self._approvals).propose(proposal)
        except AppError as exc:
            log.warning("requirement_proposal_refused", error=type(exc).__name__)
            return None
        return outcome.approval.id


@dataclass
class _Loaded:
    requirement_id: uuid.UUID
    ref: str
    message_id: uuid.UUID | None
    manual_text: str
    catalogue: list[CatalogueItem]
    body_key: str | None = None
    subject: str | None = None
    preview: str | None = None
    translation_key: str | None = None


def _manual_text(req: Requirement, lines: Sequence[RequirementLine]) -> str:
    parts = [req.notes or ""]
    for ln in lines:
        bits = [ln.description, ln.grade or "", ln.specs or "", ln.packing or ""]
        if ln.quantity is not None and ln.unit:
            bits.append(f"{ln.quantity} {ln.unit}")
        parts.append(" ".join(b for b in bits if b))
    return "\n".join(p for p in parts if p).strip()


def _channel(contact: Contact) -> Channel:
    return Channel.EMAIL if contact.email else Channel.WHATSAPP


def _deviation(kind: TermDeviationKind, requested: object, usual: object) -> TermDeviationRead:
    return TermDeviationRead(
        kind=kind,
        requested=str(requested),
        usual=str(usual),
        message=copy.TERM_DEVIATIONS[kind.value].format(requested=requested, usual=usual),
    )


def _fill_blanks(
    req: Requirement,
    lines: Sequence[RequirementLine],
    n: Normalised,
    product_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
) -> RequirementUpdate:
    """Only empty columns are filled; a person's values always win (ADR 0051)."""
    values: dict[str, Any] = {"analysis": field_analysis(n, message_id)}
    if req.incoterm is None and n.incoterm is not None:
        values["incoterm"] = n.incoterm
    if req.incoterm_place is None and n.incoterm_place:
        values["incoterm_place"] = n.incoterm_place[:200]
    if req.payment_terms is None and n.payment_text:
        values["payment_terms"] = n.payment_text[:500]
    if req.delivery_from is None and req.delivery_to is None:
        if n.earliest:
            values["delivery_from"] = n.earliest
        if n.latest:
            values["delivery_to"] = n.latest
    if not req.documents_requested and n.documents:
        values["documents_requested"] = [d[:200] for d in n.documents]
    if req.destination_country is None and n.country:
        values["destination_country"] = n.country
    if req.destination_port is None and n.place and _LOCODE.match(n.place.upper()):
        values["destination_port"] = n.place.upper()
    if req.currency is None and n.currency:
        values["currency"] = n.currency
    line_analysis = {
        k: v
        for k, v in values["analysis"].items()
        if k
        in (
            RequirementField.PRODUCT,
            RequirementField.GRADE,
            RequirementField.QUANTITY,
            RequirementField.PACKING,
        )
    }
    if not lines and n.product:
        values["lines"] = [
            RequirementLineIn(
                description=n.product[:1000],
                product_id=product_id,
                grade=n.grade[:200] if n.grade else None,
                quantity=n.quantity,
                unit=n.unit if n.quantity is not None else None,
                packing=n.packing[:200] if n.packing else None,
                analysis=line_analysis,
            )
        ]
    elif len(lines) == 1 and lines[0].product_id is None and product_id is not None:
        ln = lines[0]
        values["lines"] = [
            RequirementLineIn(
                description=ln.description,
                product_id=product_id,
                grade=ln.grade,
                specs=ln.specs,
                quantity=ln.quantity,
                unit=ln.unit,
                packing=ln.packing,
                target_price=ln.target_price,
                analysis=line_analysis,
            )
        ]
    return RequirementUpdate.model_validate(values)


def to_read(row: RequirementAnalysis) -> RequirementAnalysisRead:
    return RequirementAnalysisRead(
        requirement_id=row.requirement_id,
        status=RequirementAnalysisStatus(row.status),
        reason=row.reason,
        runs=row.runs,
        analysed_at=row.analysed_at,
        fields={k: FieldResult.model_validate(v) for k, v in (row.fields or {}).items()},
        gaps=list(row.gaps or []),
        gap_labels=[copy.REQUIREMENT_FIELD_QUESTIONS.get(g, g) for g in row.gaps or []],
        product_matches=[ProductMatchRead.model_validate(m) for m in row.product_matches or []],
        required_documents=[
            RequiredDocumentRead.model_validate(d) for d in row.required_documents or []
        ],
        compliance_notes=list(row.compliance_notes or []),
        credit=CreditRead.model_validate(row.credit) if row.credit else None,
        term_deviations=[TermDeviationRead.model_validate(d) for d in row.term_deviations or []],
        clarifying_question=row.clarifying_question,
        clarifying_approval_id=row.clarifying_approval_id,
        quotation_id=row.quotation_id,
        quotation_approval_id=row.quotation_approval_id,
        notes=list(row.notes or []),
        model=row.model,
        prompt_version=row.prompt_version,
    )
