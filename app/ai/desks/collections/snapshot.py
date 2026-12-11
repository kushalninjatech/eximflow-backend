"""The collections desk's snapshot: one read per source, every fact typed with provenance
(ADR 0210 §4.2 step 1, ADR 0456 "Collections desk (#82)").

Sources, each through its repository on the turn's (or the Next steps request's) transaction:
the invoice; the workspace (its time zone and its country pack); the invoice's live payment
allocations; the payment settings (the bank-charges band); payments from the buyer not yet
matched; advances from the buyer not yet applied; the invoice's realisation records; blocked
incentive claims on its shipment; the accepted bill under the shipment's LC; open buyer claims and
complaint cases on the invoice or its shipment; the master-data contacts of the buyer and the bank.

Facts are flat keys (`advice.<n>.amount` ...). Money is `Decimal` in the record's currency, never a
float. Per-record lists are capped here, oldest first, so the plan stays inside the selector's
limits (`MAX_ITEMS`, `MAX_CANDIDATES`). Only the invoice's version is listed: `tasks.add` is the
only command and it writes only the invoice.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from app.ai.desks.base import CaseRef, DeskScope
from app.ai.desks.snapshot import CODE, Fact, RecordVersion, Snapshot, fact
from app.core.bank_constants import BankSubmissionStatus
from app.core.claim_constants import ClaimDirection
from app.core.constants import CASE_ACTIVE_STATUSES, TradeDirection
from app.core.desk_constants import DeskKey, Provenance
from app.core.money_constants import AdvanceStatus
from app.core.payment_constants import (
    InvoiceStatus,
    PaymentStatus,
    RealisationStatus,
)
from app.core.subjects import SubjectType
from app.models.claim import Claim
from app.models.money import OrderAdvance
from app.models.payments import IncentiveClaim, Invoice, PaymentReceived
from app.packs.registry import get_pack
from app.repositories.bank_submission import BankSubmissionRepository, SubmissionFilters
from app.repositories.case import CaseRepository
from app.repositories.claim import ClaimRepository
from app.repositories.identity import TenantRepository
from app.repositories.money import AdvanceRepository
from app.repositories.party import ContactRepository
from app.repositories.payments import (
    AllocationRepository,
    IncentiveRepository,
    InvoiceFilters,
    InvoiceRepository,
    PaymentRepository,
    PaymentSettingsRepository,
    RealisationRepository,
)
from app.repositories.shipment import ShipmentRepository
from app.schemas.claim import ClaimFilter
from app.services.payments.matching import DEFAULT_CHARGES_CAPS, MatchSettings, charges_band
from app.services.payments_support import message_contact

# Caps per record list (oldest first): 5 unmatched payments, 5 advances, 5 blocked incentive
# claims, 3 complaints, 3 converted receipts. With the invoice's own items a turn has at most
# 23 items and 23 candidates (ADR 0456 "Collections desk (#82)").
MAX_ADVICES = 5
MAX_ADVANCES = 5
MAX_INCENTIVES = 5
MAX_COMPLAINTS = 3
MAX_FX_RECEIPTS = 3
# Rows read per source before capping (the newest page; older rows are older than the cap).
PAGE = 100
OPEN_PAYMENTS = (PaymentStatus.UNALLOCATED.value, PaymentStatus.PARTIALLY_ALLOCATED.value)
OPEN_STATUSES = (InvoiceStatus.OPEN.value, InvoiceStatus.PARTIALLY_PAID.value)
HELD_ADVANCES = (AdvanceStatus.HELD.value, AdvanceStatus.PARTIALLY_APPLIED.value)

P = Provenance


def coded(value: object) -> str | None:
    """A reference kept only when it is a short code (no prose)."""
    if value is None:
        return None
    text = str(value).strip()
    return text if CODE.fullmatch(text) else None


async def _party(
    scope: DeskScope, facts: dict[str, Fact], role: str, party_id: uuid.UUID | None, name: str
) -> None:
    """`party.<role>.id/name/contact/channel`: the party and the contact a message goes to
    (`payments_support.message_contact`, as the collection reminders pick it), from master
    data."""
    if party_id is None:
        return
    source = f"party:{party_id}"
    target = message_contact(await scope.repo(ContactRepository).for_party(party_id))
    contact = str(target[0].id) if target else None
    channel = target[1].value if target else None
    facts[f"party.{role}.id"] = fact(str(party_id), P.MASTER_DATA, source)
    facts[f"party.{role}.name"] = fact(name[:300] or None, P.MASTER_DATA, source)
    facts[f"party.{role}.contact"] = fact(contact, P.MASTER_DATA, source)
    facts[f"party.{role}.channel"] = fact(channel, P.MASTER_DATA, source)


def empty(case: CaseRef, now: datetime) -> Snapshot:
    return Snapshot(
        desk=DeskKey.COLLECTIONS,
        subject_type=SubjectType.INVOICE.value,
        subject_id=case.subject_id,
        taken_at=now,
    )


async def read_snapshot(scope: DeskScope, case: CaseRef, *, now: datetime) -> Snapshot:
    invoice = await scope.repo(InvoiceRepository).get(case.subject_id)
    if invoice is None:
        return empty(case, now)
    facts: dict[str, Fact] = {}
    src = f"invoice:{invoice.id}"
    versions = [
        RecordVersion(subject_type="invoice", subject_id=invoice.id, version=invoice.version)
    ]
    facts["invoice.id"] = fact(str(invoice.id), P.PERSON, src)
    facts["invoice.ref"] = fact(invoice.ref, P.PERSON, src)
    facts["invoice.status"] = fact(invoice.status, P.DETERMINISTIC, src)
    facts["invoice.kind"] = fact(invoice.kind, P.PERSON, src)
    facts["invoice.direction"] = fact(invoice.trade_direction, P.PERSON, src)
    facts["invoice.currency"] = fact(invoice.currency, P.PERSON, src)
    facts["invoice.total"] = fact(invoice.total_amount, P.PERSON, src)
    facts["invoice.outstanding"] = fact(invoice.outstanding_amount, P.DETERMINISTIC, src)
    facts["invoice.issue_date"] = fact(invoice.issue_date, P.PERSON, src)
    facts["invoice.due_date"] = fact(invoice.due_date, P.PERSON, src)
    facts["invoice.shipment"] = fact(
        str(invoice.shipment_id) if invoice.shipment_id else None, P.PERSON, src
    )

    tenant = await scope.repo(TenantRepository).get(scope.ctx.tenant_id)
    tsrc = f"tenant:{scope.ctx.tenant_id}"
    facts["tenant.timezone"] = fact(tenant.timezone if tenant else "UTC", P.PERSON, tsrc)

    await _receipts(scope, invoice, facts)
    first = await _oldest_open(scope, invoice)
    facts["buyer.oldest_open"] = fact(first, P.DETERMINISTIC, src)
    await _advices(scope, invoice, facts, read=first)
    await _advances(scope, invoice, facts, read=first)
    await _realisation(scope, invoice, tenant.country if tenant else None, facts)
    shipment = (
        await scope.repo(ShipmentRepository).get(invoice.shipment_id)
        if invoice.shipment_id
        else None
    )
    await _incentives(scope, invoice, facts)
    bank = await _lc_maturity(scope, invoice, shipment.lc_id if shipment else None, facts)
    await _complaints(scope, invoice, now, facts)
    # --- #883 bank advice chase
    await _bank_advice(scope, invoice, tenant.country if tenant else None, facts)
    # --- end #883

    wanted = [p for p in (invoice.customer_id, bank) if p is not None]
    names = await scope.repo(InvoiceRepository).party_names(wanted)
    await _party(scope, facts, "buyer", invoice.customer_id, names.get(invoice.customer_id, ""))
    if bank is not None:
        await _party(scope, facts, "bank", bank, names.get(bank, ""))
    return Snapshot(
        desk=DeskKey.COLLECTIONS,
        subject_type=SubjectType.INVOICE.value,
        subject_id=invoice.id,
        taken_at=now,
        facts=facts,
        versions=tuple(versions),
    )


async def _receipts(scope: DeskScope, invoice: Invoice, facts: dict[str, Fact]) -> None:
    """What live allocations settled of the invoice, and the bank-charges band of the
    workspace's payment settings (`matching.charges_band`, the same band matching uses)."""
    src = f"invoice:{invoice.id}"
    rows = await scope.repo(AllocationRepository).for_invoice(invoice.id)
    received = sum((a.invoice_amount for a in rows), Decimal(0))
    charges = sum((a.bank_charges for a in rows), Decimal(0))
    facts["receipt.count"] = fact(len(rows), P.DETERMINISTIC, src)
    facts["receipt.received"] = fact(received, P.DETERMINISTIC, src)
    facts["receipt.charges"] = fact(charges, P.DETERMINISTIC, src)
    # A receipt in another currency was converted: no short-payment guess across currencies.
    converted = [a for a in rows if a.fx_rate is not None]
    facts["receipt.cross_currency"] = fact(bool(converted), P.DETERMINISTIC, src)
    # The converted receipts themselves (a person checks such a match; oldest first).
    payments = [
        p
        for p in [await scope.repo(PaymentRepository).get_one(a.payment_id) for a in converted]
        if p is not None
    ]
    unique = list({p.id: p for p in payments}.values())[:MAX_FX_RECEIPTS]
    facts["receipt.fx.count"] = fact(len(unique), P.DETERMINISTIC, src)
    for n, p in enumerate(unique):
        psrc = f"payment:{p.id}"
        facts[f"receipt.fx.{n}.id"] = fact(str(p.id), P.PERSON, psrc)
        facts[f"receipt.fx.{n}.amount"] = fact(p.amount, P.PERSON, psrc)
        facts[f"receipt.fx.{n}.currency"] = fact(p.currency, P.PERSON, psrc)
        facts[f"receipt.fx.{n}.value_date"] = fact(p.value_date, P.PERSON, psrc)
    row = await scope.repo(PaymentSettingsRepository).current()
    settings = (
        MatchSettings(
            charges_tolerance_pct=row.charges_tolerance_pct,
            charges_tolerance_abs=(
                {k: Decimal(v) for k, v in row.charges_caps.items()}
                if row.charges_caps is not None
                else dict(DEFAULT_CHARGES_CAPS)
            ),
        )
        if row is not None
        else MatchSettings()
    )
    band = charges_band(invoice.total_amount, invoice.currency, settings)
    facts["charges.band"] = fact(band, P.DETERMINISTIC, src)


async def _oldest_open(scope: DeskScope, invoice: Invoice) -> bool:
    """Is this the buyer's oldest open invoice (issue date, then creation)? Payments and
    advances from the buyer belong to no invoice yet, so they show on that one only: one task per
    payment, not one per open invoice."""
    if invoice.status not in OPEN_STATUSES:
        return False
    repo = scope.repo(InvoiceRepository)
    rows: list[Invoice] = []
    cursor: str | None = None
    while True:
        page, cursor = await repo.search(
            InvoiceFilters(customer_id=invoice.customer_id, statuses=OPEN_STATUSES),
            cursor=cursor,
            limit=PAGE,
        )
        rows += page
        if cursor is None or not page:
            break
    oldest = min(rows, key=lambda i: (i.issue_date, i.created_at, i.id), default=None)
    return oldest is None or oldest.id == invoice.id


async def _advices(
    scope: DeskScope, invoice: Invoice, facts: dict[str, Fact], *, read: bool
) -> None:
    """Payments from the buyer not (fully) matched to invoices yet, oldest first (on the buyer's
    oldest open invoice only)."""
    rows: list[PaymentReceived] = []
    if read:
        rows, _ = await scope.repo(PaymentRepository).search(
            statuses=OPEN_PAYMENTS, payer_party_id=invoice.customer_id, cursor=None, limit=PAGE
        )
    rows = sorted(rows, key=lambda p: (p.created_at, p.id))[:MAX_ADVICES]
    facts["advice.count"] = fact(len(rows), P.DETERMINISTIC, f"invoice:{invoice.id}")
    for n, p in enumerate(rows):
        src = f"payment:{p.id}"
        facts[f"advice.{n}.id"] = fact(str(p.id), P.PERSON, src)
        facts[f"advice.{n}.amount"] = fact(p.amount - p.allocated_amount, P.DETERMINISTIC, src)
        facts[f"advice.{n}.currency"] = fact(p.currency, P.PERSON, src)
        facts[f"advice.{n}.value_date"] = fact(p.value_date, P.PERSON, src)


async def _advances(
    scope: DeskScope, invoice: Invoice, facts: dict[str, Fact], *, read: bool
) -> None:
    """Advances from the buyer held and not (fully) applied, oldest first (on the buyer's oldest
    open invoice only). Only a commercial invoice takes an advance (a proforma is what an advance
    answers)."""
    rows: list[OrderAdvance] = []
    if read and invoice.kind == "commercial":
        rows, _ = await scope.repo(AdvanceRepository).search(
            sales_order_id=None,
            customer_id=invoice.customer_id,
            statuses=HELD_ADVANCES,
            currency=None,
            cursor=None,
            limit=PAGE,
        )
    rows = sorted(rows, key=lambda a: (a.created_at, a.id))[:MAX_ADVANCES]
    facts["advance.count"] = fact(len(rows), P.DETERMINISTIC, f"invoice:{invoice.id}")
    for n, a in enumerate(rows):
        src = f"advance:{a.id}"
        facts[f"advance.{n}.id"] = fact(str(a.id), P.PERSON, src)
        facts[f"advance.{n}.amount"] = fact(a.amount - a.applied_amount, P.DETERMINISTIC, src)
        facts[f"advance.{n}.currency"] = fact(a.currency, P.PERSON, src)


def pack_realisation(
    country: str | None, direction: str, issued: date, currency: str
) -> dict[str, Fact]:
    """`realisation.rule/pack/months`: whether the workspace's pack has a realisation rule for
    the trade direction, and its period in months for an invoice of this date and currency."""
    pack = get_pack(country)
    src = f"pack:{pack.code}"
    scheme = pack.realisation_for(TradeDirection(direction))
    out = {"realisation.rule": fact(scheme is not None, P.DETERMINISTIC, src)}
    if scheme is not None:
        out["realisation.pack"] = fact(pack.code, P.DETERMINISTIC, src)
        out["realisation.months"] = fact(
            scheme.deadline_months_for(issued, currency), P.DETERMINISTIC, src
        )
    return out


async def _realisation(
    scope: DeskScope, invoice: Invoice, country: str | None, facts: dict[str, Fact]
) -> None:
    """The workspace's pack decides whether proceeds must be realised (ADR 0045, 0105): the
    period in months for the invoice's date and currency, and whether the invoice's realisation
    records are all complete. A record's deadline (extended by the bank) wins over the pack's."""
    src = f"invoice:{invoice.id}"
    pack_facts = pack_realisation(
        country, invoice.trade_direction, invoice.issue_date, invoice.currency
    )
    facts.update(pack_facts)
    if pack_facts["realisation.rule"].value is not True:
        return
    rows, _ = await scope.repo(RealisationRepository).search(
        statuses=None, stage=None, invoice_id=invoice.id, shipment_id=None, cursor=None, limit=PAGE
    )
    live = [r for r in rows if r.status != RealisationStatus.CANCELLED.value]
    open_ = [r for r in live if r.status == RealisationStatus.OPEN.value]
    deadlines = [r.deadline for r in open_ if r.deadline is not None]
    facts["realisation.deadline"] = fact(min(deadlines) if deadlines else None, P.PERSON, src)
    facts["realisation.realised"] = fact(
        invoice.status == InvoiceStatus.PAID.value and bool(live) and not open_,
        P.DETERMINISTIC,
        src,
    )


async def _incentives(scope: DeskScope, invoice: Invoice, facts: dict[str, Fact]) -> None:
    """Blocked incentive claims on the invoice's shipment (this invoice's or the shipment's),
    oldest first; the blockers as codes and the claim's deadline."""
    rows: list[IncentiveClaim] = []
    if invoice.shipment_id is not None:
        rows = [
            c
            for c in await scope.repo(IncentiveRepository).for_shipment(invoice.shipment_id)
            if c.status == "blocked" and c.invoice_id in (None, invoice.id)
        ]
    rows = sorted(rows, key=lambda c: (c.created_at, c.id))[:MAX_INCENTIVES]
    facts["incentive.count"] = fact(len(rows), P.DETERMINISTIC, f"invoice:{invoice.id}")
    for n, c in enumerate(rows):
        src = f"incentive_claim:{c.id}"
        codes = [b for b in (coded(x.get("code")) for x in c.blockers or []) if b]
        facts[f"incentive.{n}.id"] = fact(str(c.id), P.DETERMINISTIC, src)
        facts[f"incentive.{n}.programme"] = fact(coded(c.programme_code), P.DETERMINISTIC, src)
        facts[f"incentive.{n}.blockers"] = fact(codes, P.DETERMINISTIC, src)
        facts[f"incentive.{n}.deadline"] = fact(c.claim_deadline, P.DETERMINISTIC, src)


async def _lc_maturity(
    scope: DeskScope, invoice: Invoice, lc_id: uuid.UUID | None, facts: dict[str, Fact]
) -> uuid.UUID | None:
    """The accepted bill under an LC for the invoice's shipment with the earliest maturity
    date; returns its bank (whose contact a message goes to)."""
    src = f"invoice:{invoice.id}"
    found = None
    if invoice.shipment_id is not None:
        rows, _ = await scope.repo(BankSubmissionRepository).search(
            SubmissionFilters(
                shipment_id=invoice.shipment_id, status=BankSubmissionStatus.ACCEPTED.value
            ),
            cursor=None,
            limit=PAGE,
        )
        under_lc = [
            s
            for s in rows
            if s.maturity_date is not None and (s.lc_id is not None or lc_id is not None)
        ]
        found = min(under_lc, key=lambda s: (s.maturity_date or date.max, s.id), default=None)
    facts["lc.present"] = fact(found is not None, P.PERSON, src)
    if found is None:
        return None
    bsrc = f"bank_submission:{found.id}"
    facts["lc.submission"] = fact(str(found.id), P.PERSON, bsrc)
    facts["lc.ref"] = fact(coded(found.ref), P.PERSON, bsrc)
    facts["lc.maturity"] = fact(found.maturity_date, P.PERSON, bsrc)
    facts["lc.amount"] = fact(found.amount, P.PERSON, bsrc)
    facts["lc.currency"] = fact(found.currency, P.PERSON, bsrc)
    return found.bank_id


async def _claims(scope: DeskScope, invoice: Invoice) -> list[Claim]:
    """Open claims the buyer raised on the invoice or on its shipment."""
    repo = scope.repo(ClaimRepository)
    base = ClaimFilter(direction=ClaimDirection.RECEIVED, open=True)
    found: dict[uuid.UUID, Claim] = {}
    on_invoice = ClaimRepository._filtered(base).where(Claim.invoice_id == invoice.id)
    rows, _ = await repo.page(
        on_invoice, sort=[Claim.created_at, Claim.id], cursor=None, limit=PAGE, descending=True
    )
    found.update((c.id, c) for c in rows)
    if invoice.shipment_id is not None:
        rows, _ = await repo.search(
            base.model_copy(update={"shipment_id": invoice.shipment_id}), cursor=None, limit=PAGE
        )
        found.update((c.id, c) for c in rows)
    return sorted(found.values(), key=lambda c: (c.created_at, c.id))


async def _cases(
    scope: DeskScope, invoice: Invoice, now: datetime
) -> list[tuple[uuid.UUID, str, datetime]]:
    """Open complaint cases from the buyer linked to the invoice or to its shipment."""
    repo = scope.repo(CaseRepository)
    stmt = CaseRepository.filtered(
        statuses=sorted(CASE_ACTIVE_STATUSES),
        party_id=invoice.customer_id,
        owner_id=None,
        priority=None,
        category=None,
        overdue=None,
        q=None,
        now=now,
        include_archived=False,
    )
    rows, _ = await repo.search(stmt, cursor=None, limit=PAGE)
    if not rows:
        return []
    wanted = {("invoice", invoice.id)}
    if invoice.shipment_id is not None:
        wanted.add(("shipment", invoice.shipment_id))
    linked = {
        link.case_id
        for link in await repo.links([c.id for c in rows])
        if (link.subject_type, link.subject_id) in wanted
    }
    return [(c.id, c.ref, c.created_at) for c in rows if c.id in linked]


async def _complaints(
    scope: DeskScope, invoice: Invoice, now: datetime, facts: dict[str, Fact]
) -> None:
    """Open buyer claims and complaint cases on the invoice or its shipment (they pause the
    reminder ladder), oldest first."""
    found: list[tuple[datetime, uuid.UUID, str, str]] = [
        (c.created_at, c.id, "claim", c.ref) for c in await _claims(scope, invoice)
    ]
    found += [(at, cid, "case", ref) for cid, ref, at in await _cases(scope, invoice, now)]
    found = sorted(found)[:MAX_COMPLAINTS]
    facts["complaint.count"] = fact(len(found), P.DETERMINISTIC, f"invoice:{invoice.id}")
    for n, (_, cid, kind, ref) in enumerate(found):
        src = f"{kind}:{cid}"
        facts[f"complaint.{n}.id"] = fact(str(cid), P.PERSON, src)
        facts[f"complaint.{n}.kind"] = fact(kind, P.DETERMINISTIC, src)
        facts[f"complaint.{n}.ref"] = fact(coded(ref), P.PERSON, src)


async def linked_records(
    scope: DeskScope, case: CaseRef, now: datetime
) -> list[tuple[str, uuid.UUID]]:
    """Records whose changes wake the case: the payments allocated to the invoice and the
    buyer's unmatched ones (and those holding its advances), the realisation records, the
    blocked incentive claims, the bill under the LC and the open complaints."""
    snapshot = await read_snapshot(scope, case, now=now)
    out: list[tuple[str, uuid.UUID]] = []

    def add(kind: str, value: object) -> None:
        if isinstance(value, str):
            try:
                out.append((kind, uuid.UUID(value)))
            except ValueError:
                return

    if not snapshot.facts:
        return out
    for a in await scope.repo(AllocationRepository).for_invoice(case.subject_id):
        out.append(("payment", a.payment_id))
    for n in range(_count(snapshot.value("advice.count"))):
        add("payment", snapshot.value(f"advice.{n}.id"))
    advances = [
        a
        for a in [
            await scope.repo(AdvanceRepository).get_one(uuid.UUID(str(i)))
            for i in _ids(snapshot, "advance")
        ]
        if a is not None
    ]
    out += [("payment", a.payment_id) for a in advances]
    rows, _ = await scope.repo(RealisationRepository).search(
        statuses=None,
        stage=None,
        invoice_id=case.subject_id,
        shipment_id=None,
        cursor=None,
        limit=PAGE,
    )
    out += [("realisation_record", r.id) for r in rows]
    for i in _ids(snapshot, "incentive"):
        add("incentive_claim", i)
    add("bank_submission", snapshot.value("lc.submission"))
    for n in range(_count(snapshot.value("complaint.count"))):
        kind = snapshot.value(f"complaint.{n}.kind")
        add(kind if isinstance(kind, str) else "claim", snapshot.value(f"complaint.{n}.id"))
    # --- #883 bank advice chase
    out += await _remittance_links(scope, case.subject_id, rows, out)
    # --- end #883
    return list(dict.fromkeys(out))


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _ids(snapshot: Snapshot, prefix: str) -> Sequence[str]:
    out: list[str] = []
    for n in range(_count(snapshot.value(f"{prefix}.count"))):
        value = snapshot.value(f"{prefix}.{n}.id")
        if isinstance(value, str):
            out.append(value)
    return out


# --- #883 bank advice chase
async def _bank_advice(
    scope: DeskScope, invoice: Invoice, country: str | None, facts: dict[str, Fact]
) -> None:
    """`bank_advice.*`: payments realised against the invoice whose inward remittance is not
    mapped yet (ADR 0456 "Bank advice chase (#883)"), and `party.ad_bank_<n>.*`, the bank party of
    the company account each payment landed in. The rule is #865's IRM rule
    (`export_proceeds_rules.irm_rule_applies`): only when the pack has a remittance scheme and an
    export realisation scheme of two stages or more. A record counts while it is open at the
    scheme's first stage with a payment and no live remittance allocation points to its invoice
    or to its declaration. One payment, one entry (a payment split over records has one
    remittance), oldest `realised_on` first, at most `MAX_BANK_ADVICE`. Reads are batched:
    records, allocations, payments, accounts, parties (one statement each), then one contact read
    per bank party."""
    from app.core.bank_advice_constants import MAX_BANK_ADVICE
    from app.models.company import CompanyBankAccount
    from app.models.party import Party
    from app.models.payments import RealisationRecord
    from app.repositories.company import CompanyBankAccountRepository
    from app.repositories.export_proceeds import ExportProceedsRepository
    from app.repositories.money import FxFilters, RealisedFxRepository
    from app.repositories.party import PartyRepository
    from app.services.export_proceeds_rules import irm_rule_applies

    pack = get_pack(country)
    psrc = f"pack:{pack.code}"
    src = f"invoice:{invoice.id}"
    scheme = pack.realisation_for(TradeDirection.EXPORT)
    rule = scheme is not None and irm_rule_applies(scheme, pack.remittance is not None)
    facts["bank_advice.rule"] = fact(rule, P.DETERMINISTIC, psrc)
    facts["bank_advice.document"] = fact(
        pack.remittance.name if pack.remittance is not None else None, P.DETERMINISTIC, psrc
    )
    waiting: list[RealisationRecord] = []
    if rule and scheme is not None and invoice.trade_direction == TradeDirection.EXPORT.value:
        first = scheme.stages[0].code
        rows, _ = await scope.repo(RealisationRepository).search(
            statuses=[RealisationStatus.OPEN.value],
            stage=None,
            invoice_id=invoice.id,
            shipment_id=None,
            cursor=None,
            limit=PAGE,
        )
        waiting = [
            r
            for r in rows
            if r.status == RealisationStatus.OPEN.value
            and r.current_stage == first
            and r.payment_id is not None
        ]
    if waiting:
        declarations = sorted(
            {r.customs_declaration_id for r in waiting if r.customs_declaration_id}
        )
        mapped = await scope.repo(ExportProceedsRepository).allocations([invoice.id], declarations)
        if any(a.invoice_id == invoice.id for a in mapped):
            waiting = []
        on_declarations = {a.customs_declaration_id for a in mapped}
        waiting = [r for r in waiting if r.customs_declaration_id not in on_declarations]
    # One entry per payment: its earliest `realised_on`, its records' amount on this invoice.
    by_payment: dict[uuid.UUID, list[RealisationRecord]] = {}
    for r in waiting:
        if r.payment_id is not None:
            by_payment.setdefault(r.payment_id, []).append(r)
    entries = sorted(
        ((min(x.realised_on for x in group), pid, group) for pid, group in by_payment.items()),
        key=lambda e: (e[0], str(e[1])),
    )[:MAX_BANK_ADVICE]
    facts["bank_advice.count"] = fact(len(entries), P.DETERMINISTIC, src)
    if not entries:
        return
    wanted = {pid for _, pid, _ in entries}
    fx_rows = await scope.repo(RealisedFxRepository).rows(
        FxFilters(invoice_id=invoice.id), limit=PAGE
    )
    into = {r.payment.id: r.payment.bank_account_id for r in fx_rows if r.payment.id in wanted}
    accounts: dict[uuid.UUID, CompanyBankAccount] = {}
    if any(into.values()):
        found, _ = await scope.repo(CompanyBankAccountRepository).search(
            currency=None, include_archived=True, cursor=None, limit=PAGE
        )
        accounts = {a.id: a for a in found}
    banks: dict[uuid.UUID, Party] = {}
    if any(a.bank_party_id for a in accounts.values()):
        live, _ = await scope.repo(PartyRepository).search(
            role="bank",
            country=None,
            q=None,
            include_inactive=True,
            cursor=None,
            limit=PAGE,
        )
        banks = {p.id: p for p in live}
    read: dict[uuid.UUID, str] = {}
    for n, (realised_on, pid, group) in enumerate(entries):
        psrc_ = f"payment:{pid}"
        account_id = into.get(pid)
        account = accounts.get(account_id) if account_id is not None else None
        facts[f"bank_advice.{n}.payment_id"] = fact(str(pid), P.PERSON, psrc_)
        facts[f"bank_advice.{n}.realised_on"] = fact(realised_on, P.PERSON, psrc_)
        facts[f"bank_advice.{n}.amount"] = fact(
            sum((x.amount for x in group), Decimal(0)), P.PERSON, psrc_
        )
        facts[f"bank_advice.{n}.currency"] = fact(group[0].currency, P.PERSON, psrc_)
        facts[f"bank_advice.{n}.account"] = fact(
            account.label[:120] if account is not None else None, P.PERSON, psrc_
        )
        bank = banks.get(account.bank_party_id) if account and account.bank_party_id else None
        if bank is None:
            continue
        role = f"ad_bank_{n}"
        if bank.id in read:
            # The same bank as an earlier payment: its facts again, without another read.
            before = read[bank.id]
            for key in ("id", "name", "contact", "channel"):
                if f"party.{before}.{key}" in facts:
                    facts[f"party.{role}.{key}"] = facts[f"party.{before}.{key}"]
            continue
        read[bank.id] = role
        await _party(scope, facts, role, bank.id, bank.display_name or bank.legal_name or "")


async def _remittance_links(
    scope: DeskScope,
    invoice_id: uuid.UUID,
    records: Sequence[object],
    found: Sequence[tuple[str, uuid.UUID]],
) -> list[tuple[str, uuid.UUID]]:
    """Remittances whose mapping wakes the case (`remittance.allocated`,
    `remittance.allocation_reversed`): those mapped live to the invoice or to its records'
    declarations, and those received on one of the invoice's payments. A brand-new remittance
    with no link to the invoice's payments cannot wake the case; the bank chase item's round
    deadline brings the next turn."""
    from app.models.payments import RealisationRecord
    from app.repositories.export_proceeds import ExportProceedsRepository
    from app.repositories.payments import RemittanceRepository

    declarations = sorted(
        {
            r.customs_declaration_id
            for r in records
            if isinstance(r, RealisationRecord) and r.customs_declaration_id is not None
        }
    )
    out: list[tuple[str, uuid.UUID]] = [
        (SubjectType.INWARD_REMITTANCE.value, a.remittance_id)
        for a in await scope.repo(ExportProceedsRepository).allocations([invoice_id], declarations)
    ]
    payments = list(dict.fromkeys(i for kind, i in found if kind == "payment"))
    for pid in payments[:PAGE]:
        rows, _ = await scope.repo(RemittanceRepository).search(
            statuses=None, customer_id=None, payment_id=pid, q=None, cursor=None, limit=PAGE
        )
        out += [(SubjectType.INWARD_REMITTANCE.value, r.id) for r in rows]
    return out


# --- end #883
