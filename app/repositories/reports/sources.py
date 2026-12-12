"""The SQL behind each report (ADR 0109): one set-based SELECT per report whose labelled columns
are the catalogue's column keys (`app/core/reports.py`), plus `row_id`, the record ids that
reference columns link to, and the helper columns filters and groups use.

Every source runs in the request's tenant transaction (RLS), reads only live records and computes
derived values in SQL (exact NUMERIC), so the engine can filter, sort, page and total them without
a query per row. Per-row subqueries are LATERAL joins evaluated inside the one statement.

For a member limited to some legal entities (ADR 0130 §3) every entity-scoped table a source
reads, in its FROM, its joins and its LATERAL subqueries, carries `entity_id IN (...)`
(`context.in_scope`): rows and totals then come only from those entities' records. Inner joins
and subqueries filter in WHERE; outer joins in ON. Unrestricted readers get the same SQL as before.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import (
    Date,
    Integer,
    Numeric,
    Select,
    String,
    Uuid,
    and_,
    case,
    cast,
    column,
    distinct,
    false,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
    true,
    values,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from app.core import copy
from app.core.bank_constants import DRAWN_STATUSES, LCLinkType
from app.core.constants import TradeDirection
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.order_constants import SalesOrderStatus
from app.core.payment_constants import (
    ISSUED_INVOICE_STATUSES,
    OPEN_INVOICE_STATUSES,
    FxRateSource,
    InvoiceKind,
    RealisationStatus,
)
from app.core.report_constants import (
    RealisationProgress,
    ReportKey,
    SalesCompare,
    SalesDimension,
)
from app.core.reports import (
    DateRange,
    SalesWindows,
    sales_month_shift,
    sales_windows,
)
from app.core.shipment_constants import (
    ACTIVE_STATUSES,
    OpsState,
    RequiredDocStatus,
    ShipmentStatus,
)
from app.models.bank_submission import BankSubmission
from app.models.customs import CustomsDeclaration
from app.models.letter_of_credit import LCLink, LetterOfCredit
from app.models.orders import SalesOrder, SalesOrderLine
from app.models.party import Party
from app.models.payments import (
    FxRateRecord,
    IncentiveClaim,
    Invoice,
    RealisationCertificate,
    RealisationRecord,
)
from app.models.product import Product
from app.models.reference import Country, Currency
from app.models.relief import (  # --- #314 licences report
    ReliefAuthorisation,
    ReliefAuthorisationLink,
    ReliefLinkKind,
)
from app.models.shipment import Booking, Container, Milestone, Shipment, ShipmentLine
from app.models.shipment_execution import TransportDocument
from app.models.shipment_requirement import ShipmentDocRequirement
from app.models.user import User
from app.repositories.payments import bucket_expr
from app.repositories.reports.context import (
    ReportSqlContext,
    add_months,
    base_exact,
    days_between,
    deadline_months,
    in_scope,
    local_date,
    local_month,
    money_round,
    month_of,
    rate_date_of,
    rate_of,
    scoped_on,
    to_base,
)
from app.validators.units import UNITS

type Source = Select[*tuple[Any, ...]]

_OPEN_ORDERS: Final = ("confirmed", "partially_shipped")
_SHIPPED: Final = (OpsState.SAILED.value, OpsState.ARRIVED.value, OpsState.DELIVERED.value)
_LIVE_DECLARATION: Final = (
    CustomsDeclarationStatus.FILED.value,
    CustomsDeclarationStatus.CLEARED.value,
    CustomsDeclarationStatus.COMPLETED.value,
)
_PENDING_DOCS: Final = (
    RequiredDocStatus.MISSING.value,
    RequiredDocStatus.RECEIVED.value,
    RequiredDocStatus.IN_REVIEW.value,
)
_OPEN_CLAIMS: Final = ("eligible", "blocked", "claimed", "sanctioned")
_QTY_SCALE: Final = 4


def _units(name: str) -> Any:
    """UN/ECE Rec 20 units with their exact factors (`app.validators.units`). Stored units are
    Rec 20 codes (validated on write), so aliases aren't needed here."""
    rows = [(u.code, u.dimension.value, u.factor) for u in UNITS.values()]
    return values(
        column("code", String),
        column("dimension", String),
        column("factor", Numeric(38, 20)),
        name=name,
    ).data(rows)


def _name(party: Any) -> Any:
    return party.legal_name


def _digits(cur: Any) -> ColumnElement[Any]:
    return func.coalesce(cur.minor_units, 2)


def _live_shipment(s: Any) -> list[ColumnElement[bool]]:
    return [s.archived_at.is_(None), s.status != ShipmentStatus.CANCELLED.value]


# ---------------------------------------------------------------- order book (RPT-03)


def order_book(ctx: ReportSqlContext) -> Source:
    so, ln = SalesOrder, SalesOrderLine
    cust, sup = aliased(Party, name="cust"), aliased(Party, name="sup")
    cur = aliased(Currency, name="cur")
    sl, s = aliased(ShipmentLine, name="sl"), aliased(Shipment, name="s")
    src, dst = _units("unit_from"), _units("unit_to")
    same = func.upper(sl.quantity_unit) == func.upper(ln.unit)
    converted = case(
        (same, sl.quantity),
        (
            src.c.dimension == dst.c.dimension,
            func.round(sl.quantity * src.c.factor / dst.c.factor, _QTY_SCALE),
        ),
        else_=null(),
    )
    shipped_flag = or_(s.ops_state.in_(_SHIPPED), s.status == ShipmentStatus.CLOSED.value)
    moved = (
        select(
            func.coalesce(func.sum(case((shipped_flag, converted), else_=null())), 0).label(
                "shipped"
            ),
            func.nullif(
                func.array_to_string(
                    func.array_agg(distinct(case((converted.is_(None), sl.quantity_unit)))),
                    ", ",
                ),
                "",
            ).label("unconverted"),
        )
        .select_from(sl)
        .join(s, s.id == sl.shipment_id)
        .outerjoin(src, src.c.code == func.upper(sl.quantity_unit))
        .outerjoin(dst, dst.c.code == func.upper(ln.unit))
        # A restricted member's shipped quantity counts only their entities' shipments (#101: every
        # figure from in-scope rows): a shipment booked under another entity against this order
        # line leaves the line's balance larger for them than for an unrestricted reader.
        .where(sl.sales_order_line_id == ln.id, *_live_shipment(s), *in_scope(ctx, s))
        .lateral("moved")
    )
    balance = ln.quantity - ln.cancelled_qty - moved.c.shipped
    # The unrounded share of the line total: rows round it once, totals add it up first.
    balance_exact = case(
        (ln.quantity > 0, cast(ln.line_total, Numeric) * balance / ln.quantity), else_=null()
    )
    balance_value = money_round(balance_exact, _digits(cur))
    cost_exact = cast(ln.unit_cost, Numeric) * balance
    late = and_(so.latest_ship_date.is_not(None), so.latest_ship_date < ctx.today)
    return (
        select(
            ln.id.label("row_id"),
            so.id.label("order_id"),
            so.ref.label("order_ref"),
            so.customer_id.label("customer_id"),
            _name(cust).label("customer"),
            so.customer_po_number.label("customer_po"),
            so.status.label("order_status"),
            ln.line_no.label("line_no"),
            ln.product_id.label("product_id"),
            Product.name.label("product"),
            Product.sku.label("sku"),
            ln.unit.label("unit"),
            ln.quantity.label("ordered_qty"),
            ln.cancelled_qty.label("cancelled_qty"),
            moved.c.shipped.label("shipped_qty"),
            balance.label("balance_qty"),
            moved.c.unconverted.label("unconverted_units"),
            so.currency.label("currency"),
            ln.unit_price.label("unit_price"),
            balance_value.label("balance_value"),
            balance_exact.label("balance_value_exact"),
            to_base(ctx, balance_exact, so.currency).label("balance_value_base"),
            base_exact(ctx, balance_exact, so.currency).label("balance_value_base_exact"),
            so.latest_ship_date.label("latest_ship_date"),
            case((late, days_between(literal(ctx.today), so.latest_ship_date)), else_=0).label(
                "days_late"
            ),
            late.label("is_late"),
            month_of(so.latest_ship_date).label("ship_month"),
            ln.supplier_id.label("supplier_id"),
            _name(sup).label("supplier"),
            ln.unit_cost.label("unit_cost"),
            money_round(cost_exact, _digits(cur)).label("balance_cost"),
            cost_exact.label("balance_cost_exact"),
            so.margin_pct.label("margin_pct"),
        )
        .select_from(ln)
        .join(so, so.id == ln.sales_order_id)
        .join(cust, cust.id == so.customer_id)
        .join(Product, Product.id == ln.product_id)
        .outerjoin(sup, sup.id == ln.supplier_id)
        .outerjoin(cur, cur.code == so.currency)
        .join(moved, true())
        .where(
            so.status.in_(_OPEN_ORDERS),
            so.archived_at.is_(None),
            balance > 0,
            *in_scope(ctx, so),
        )
    )


# ---------------------------------------------------------------- shipment register (RPT-04)


def _bl_numbers(s: Any) -> Any:
    td = aliased(TransportDocument, name="td")
    return (
        select(
            func.string_agg(
                td.number, aggregate_order_by(literal_column("', '"), td.level, td.created_at)
            ).label("numbers"),
            func.max(func.coalesce(td.on_board_date, td.issue_date)).label("dated"),
        )
        .where(td.shipment_id == s.id, td.number.is_not(None))
        .lateral("bls")
    )


def shipment_register(ctx: ReportSqlContext) -> Source:
    s = Shipment
    cust, cons = aliased(Party, name="cust"), aliased(Party, name="cons")
    fwd, carrier, cha = (
        aliased(Party, name="fwd"),
        aliased(Party, name="carrier"),
        aliased(Party, name="cha"),
    )
    b = aliased(Booking, name="b")
    owner = aliased(User, name="owner")
    bls = _bl_numbers(s)
    containers = (
        select(func.count().label("n"))
        .where(Container.shipment_id == s.id, Container.archived_at.is_(None))
        .lateral("ctr")
    )
    forwarder_id = func.coalesce(s.forwarder_id, b.forwarder_id)
    return (
        select(
            s.id.label("row_id"),
            s.id.label("shipment_id"),
            s.ref.label("shipment_ref"),
            s.trade_direction.label("trade_direction"),
            s.customer_id.label("customer_id"),
            _name(cust).label("customer"),
            func.coalesce(_name(cons), s.consignee_text).label("consignee"),
            s.sales_order_id.label("order_id"),
            SalesOrder.ref.label("order_ref"),
            s.status.label("status"),
            s.phase.label("phase"),
            s.ops_state.label("ops_state"),
            s.documents_state.label("documents_state"),
            s.money_state.label("money_state"),
            s.regulatory_state.label("regulatory_state"),
            s.mode.label("mode"),
            s.pol.label("pol"),
            s.pod.label("pod"),
            s.destination_country.label("destination_country"),
            s.incoterm.label("incoterm"),
            s.etd.label("etd"),
            s.eta.label("eta"),
            local_month(ctx, s.etd).label("etd_month"),
            forwarder_id.label("forwarder_id"),
            _name(fwd).label("forwarder"),
            b.carrier_id.label("carrier_id"),
            _name(carrier).label("carrier"),
            _name(cha).label("customs_broker"),
            b.booking_number.label("booking_number"),
            b.vessel_name.label("vessel"),
            b.voyage_no.label("voyage"),
            bls.c.numbers.label("bl_number"),
            containers.c.n.label("containers"),
            s.risk_level.label("risk_level"),
            s.tracking_delay_hours.label("delay_hours"),
            s.value_currency.label("value_currency"),
            s.value_amount.label("value"),
            s.owner_user_id.label("owner_id"),
            owner.full_name.label("owner"),
        )
        .select_from(s)
        .join(cust, cust.id == s.customer_id)
        .outerjoin(cons, cons.id == s.consignee_id)
        .outerjoin(b, and_(b.shipment_id == s.id, b.is_current.is_(True)))
        .outerjoin(fwd, fwd.id == forwarder_id)
        .outerjoin(carrier, carrier.id == b.carrier_id)
        .outerjoin(cha, cha.id == s.cha_id)
        .outerjoin(SalesOrder, scoped_on(ctx, SalesOrder.id == s.sales_order_id, SalesOrder))
        .outerjoin(owner, owner.id == s.owner_user_id)
        .join(bls, true())
        .join(containers, true())
        .where(s.archived_at.is_(None), *in_scope(ctx, s))
    )


# ---------------------------------------------------------------- pending documents (RPT-05)


def pending_documents(ctx: ReportSqlContext) -> Source:
    r, s = ShipmentDocRequirement, Shipment
    cust = aliased(Party, name="cust")
    b = aliased(Booking, name="b")
    owner = aliased(User, name="owner")
    overdue = and_(r.due_at.is_not(None), r.due_at < ctx.now)
    return (
        select(
            r.id.label("row_id"),
            s.id.label("shipment_id"),
            s.ref.label("shipment_ref"),
            s.customer_id.label("customer_id"),
            _name(cust).label("customer"),
            r.name.label("document"),
            r.document_type_code.label("document_type"),
            r.provider.label("provider"),
            r.needed_by_stage.label("stage"),
            r.level.label("level"),
            r.status.label("status"),
            r.owner_user_id.label("owner_id"),
            owner.full_name.label("owner"),
            r.due_at.label("due_at"),
            overdue.label("overdue"),
            days_between(local_date(ctx, r.due_at), literal(ctx.today)).label("days_to_due"),
            s.etd.label("etd"),
            func.coalesce(b.doc_cutoff, b.si_cutoff).label("doc_cutoff"),
            s.phase.label("phase"),
            r.note.label("note"),
        )
        .select_from(r)
        .join(s, s.id == r.shipment_id)
        .join(cust, cust.id == s.customer_id)
        .outerjoin(b, and_(b.shipment_id == s.id, b.is_current.is_(True)))
        .outerjoin(owner, owner.id == r.owner_user_id)
        .where(
            r.is_required.is_(True),
            r.status.in_(_PENDING_DOCS),
            s.archived_at.is_(None),
            s.status.in_([v.value for v in ACTIVE_STATUSES]),
            *in_scope(ctx, s),
        )
    )


# ---------------------------------------------------------------- receivables ageing (RPT-06)


def receivables_ageing(ctx: ReportSqlContext) -> Source:
    i = Invoice
    cust = aliased(Party, name="cust")
    s = aliased(Shipment, name="s")
    bucket = bucket_expr(ctx.today)
    late = days_between(literal(ctx.today), i.due_date)

    def in_bucket(code: str) -> ColumnElement[Any]:
        return case((bucket == code, i.outstanding_amount), else_=null())

    return (
        select(
            i.id.label("row_id"),
            i.id.label("invoice_id"),
            i.ref.label("invoice_ref"),
            i.customer_id.label("customer_id"),
            _name(cust).label("customer"),
            cust.country.label("customer_country"),
            s.id.label("shipment_id"),
            s.ref.label("shipment_ref"),
            i.currency.label("currency"),
            i.issue_date.label("issue_date"),
            i.due_date.label("due_date"),
            month_of(i.due_date).label("due_month"),
            case((late > 0, late), else_=0).label("days_overdue"),
            (i.due_date < ctx.today).label("is_overdue"),
            bucket.label("bucket"),
            i.outstanding_amount.label("outstanding"),
            in_bucket("current").label("bucket_current"),
            in_bucket("1_30").label("bucket_1_30"),
            in_bucket("31_60").label("bucket_31_60"),
            in_bucket("61_90").label("bucket_61_90"),
            in_bucket("90_plus").label("bucket_90_plus"),
            func.coalesce(s.lc_id.is_not(None), false()).label("lc_secured"),
            to_base(ctx, i.outstanding_amount, i.currency).label("outstanding_base"),
            base_exact(ctx, i.outstanding_amount, i.currency).label("outstanding_base_exact"),
            rate_of(ctx, i.currency).label("base_rate"),
            rate_date_of(ctx, i.currency).label("base_rate_date"),
        )
        .select_from(i)
        .join(cust, cust.id == i.customer_id)
        .outerjoin(s, scoped_on(ctx, s.id == i.shipment_id, s))
        .where(i.status.in_([v.value for v in OPEN_INVOICE_STATUSES]), *in_scope(ctx, i))
    )


# ---------------------------------------------------------------- realisation (RPT-07, RPT-09)


def _declaration(ctx: ReportSqlContext, s_id: Any) -> Any:
    """The shipment's first live export declaration (shipping bill in India)."""
    d = aliased(CustomsDeclaration, name="d")
    return (
        select(
            d.id.label("id"),
            d.number.label("number"),
            d.declaration_date.label("declaration_date"),
            d.customs_office.label("office"),
            d.cleared_on.label("cleared_on"),
            d.currency.label("currency"),
            d.value.label("value"),
            d.base_currency.label("base_currency"),
            d.base_value.label("base_value"),
            d.exchange_rate.label("exchange_rate"),
        )
        .where(
            d.shipment_id == s_id,
            d.trade_direction == TradeDirection.EXPORT.value,
            d.status.in_(_LIVE_DECLARATION),
            *in_scope(ctx, d),
        )
        .order_by(d.declaration_date, d.created_at, d.id)
        .limit(1)
        .lateral("decl")
    )


def _realised(i: Any) -> Any:
    rr = aliased(RealisationRecord, name="rr")
    cert = aliased(RealisationCertificate, name="cert")
    live = rr.status != RealisationStatus.CANCELLED.value
    open_ = rr.status == RealisationStatus.OPEN.value
    return (
        select(
            func.coalesce(func.sum(rr.amount).filter(live), 0).label("received"),
            func.coalesce(func.sum(rr.amount).filter(open_), 0).label("awaiting"),
            func.count().filter(open_).label("open_count"),
            func.string_agg(
                distinct(cert.number), aggregate_order_by(literal_column("', '"), cert.number)
            ).label("certificates"),
            func.max(cert.issued_on).label("certificate_date"),
        )
        .select_from(rr)
        .outerjoin(cert, cert.id == rr.certificate_id)
        .where(rr.invoice_id == i.id)
        .lateral("rlz")
    )


def _progress(received: Any, outstanding: Any, open_count: Any) -> ColumnElement[Any]:
    return case(
        (received <= 0, RealisationProgress.NOT_RECEIVED.value),
        (outstanding > 0, RealisationProgress.PART_RECEIVED.value),
        (open_count > 0, RealisationProgress.AWAITING_CERTIFICATE.value),
        else_=RealisationProgress.COMPLETE.value,
    )


def _export_invoices(i: Any) -> list[ColumnElement[bool]]:
    return [
        i.kind == InvoiceKind.COMMERCIAL.value,
        i.trade_direction == TradeDirection.EXPORT.value,
        i.status.in_([v.value for v in ISSUED_INVOICE_STATUSES]),
    ]


def realisation_pending(ctx: ReportSqlContext) -> Source:
    i = Invoice
    cust = aliased(Party, name="cust")
    s = aliased(Shipment, name="s")
    decl = _declaration(ctx, i.shipment_id)
    rlz = _realised(i)
    deadline = add_months(i.issue_date, deadline_months(ctx, i.issue_date, i.currency))
    # A fully credited invoice with nothing realised has nothing to realise.
    pending = or_(i.outstanding_amount > 0, rlz.c.open_count > 0)
    return (
        select(
            i.id.label("row_id"),
            i.id.label("invoice_id"),
            i.ref.label("invoice_ref"),
            i.issue_date.label("invoice_date"),
            i.customer_id.label("customer_id"),
            _name(cust).label("customer"),
            s.id.label("shipment_id"),
            s.ref.label("shipment_ref"),
            decl.c.number.label("declaration_number"),
            decl.c.declaration_date.label("declaration_date"),
            decl.c.office.label("port"),
            i.currency.label("currency"),
            (i.total_amount + i.debited_amount - i.credited_amount).label("invoice_value"),
            rlz.c.received.label("received"),
            i.outstanding_amount.label("outstanding"),
            rlz.c.awaiting.label("awaiting_certificate"),
            to_base(ctx, i.outstanding_amount, i.currency).label("outstanding_base"),
            base_exact(ctx, i.outstanding_amount, i.currency).label("outstanding_base_exact"),
            deadline.label("deadline"),
            month_of(deadline).label("deadline_month"),
            days_between(deadline, literal(ctx.today)).label("days_left"),
            func.coalesce(deadline < ctx.today, false()).label("overdue"),
            _progress(rlz.c.received, i.outstanding_amount, rlz.c.open_count).label("progress"),
        )
        .select_from(i)
        .join(cust, cust.id == i.customer_id)
        .outerjoin(s, scoped_on(ctx, s.id == i.shipment_id, s))
        .outerjoin(decl, true())
        .join(rlz, true())
        .where(*_export_invoices(i), pending, *in_scope(ctx, i))
    )


# ---------------------------------------------------------------- incentives (RPT-08)


def incentives_pending(ctx: ReportSqlContext) -> Source:
    c, s = IncentiveClaim, Shipment
    cust, broker = aliased(Party, name="cust"), aliased(Party, name="broker")
    blockers = func.coalesce(func.jsonb_array_length(c.blockers), 0)
    return (
        select(
            c.id.label("row_id"),
            c.programme_code.label("programme"),
            s.id.label("shipment_id"),
            s.ref.label("shipment_ref"),
            s.customer_id.label("customer_id"),
            _name(cust).label("customer"),
            c.declaration_ref.label("declaration_number"),
            c.declaration_date.label("declaration_date"),
            c.status.label("status"),
            (c.status == "blocked").label("is_blocked"),
            cast(blockers, Integer).label("blockers"),
            c.blockers[0]["message"].astext.label("blocker"),
            c.currency.label("currency"),
            c.expected_amount.label("expected"),
            c.claimed_amount.label("claimed"),
            c.received_amount.label("received"),
            (c.expected_amount - func.coalesce(c.received_amount, Decimal(0))).label("pending"),
            c.claim_deadline.label("claim_deadline"),
            month_of(c.claim_deadline).label("deadline_month"),
            days_between(c.claim_deadline, literal(ctx.today)).label("days_left"),
            func.coalesce(c.claim_deadline < ctx.today, false()).label("overdue"),
            c.scrip_ref.label("scrip_ref"),
            _name(broker).label("broker"),
        )
        .select_from(c)
        .join(s, s.id == c.shipment_id)
        .join(cust, cust.id == s.customer_id)
        .outerjoin(broker, broker.id == c.broker_party_id)
        .where(c.status.in_(_OPEN_CLAIMS), *in_scope(ctx, c, s))
    )


# ---------------------------------------------------------------- export register (RPT-09)


def export_register(ctx: ReportSqlContext) -> Source:
    i = Invoice
    cust = aliased(Party, name="cust")
    s = aliased(Shipment, name="s")
    decl = _declaration(ctx, i.shipment_id)
    rlz = _realised(i)
    bls = _bl_numbers(s)
    line, prod = aliased(ShipmentLine, name="hl"), aliased(Product, name="hp")
    hs = func.coalesce(line.hs_code, prod.hs_code)
    hs_codes = (
        select(func.string_agg(distinct(hs), aggregate_order_by(literal_column("', '"), hs)))
        .select_from(line)
        .outerjoin(prod, prod.id == line.product_id)
        .where(line.shipment_id == i.shipment_id, hs.is_not(None))
        .scalar_subquery()
    )
    return (
        select(
            i.id.label("row_id"),
            i.id.label("invoice_id"),
            i.ref.label("invoice_ref"),
            i.issue_date.label("invoice_date"),
            month_of(i.issue_date).label("invoice_month"),
            i.customer_id.label("customer_id"),
            _name(cust).label("customer"),
            cust.country.label("buyer_country"),
            s.id.label("shipment_id"),
            s.ref.label("shipment_ref"),
            decl.c.number.label("declaration_number"),
            decl.c.declaration_date.label("declaration_date"),
            decl.c.office.label("port"),
            decl.c.cleared_on.label("cleared_on"),
            decl.c.id.is_(None).label("missing_declaration"),
            s.pol.label("pol"),
            s.pod.label("pod"),
            s.destination_country.label("destination_country"),
            hs_codes.label("hs_codes"),
            i.currency.label("currency"),
            (i.total_amount + i.debited_amount - i.credited_amount).label("invoice_value"),
            decl.c.currency.label("fob_currency"),
            decl.c.value.label("fob_value"),
            decl.c.base_currency.label("fob_base_currency"),
            decl.c.base_value.label("fob_base"),
            decl.c.exchange_rate.label("fob_rate"),
            bls.c.numbers.label("bl_number"),
            bls.c.dated.label("bl_date"),
            rlz.c.received.label("realised"),
            _progress(rlz.c.received, i.outstanding_amount, rlz.c.open_count).label("realisation"),
            rlz.c.certificates.label("certificate_number"),
            rlz.c.certificate_date.label("certificate_date"),
        )
        .select_from(i)
        .join(cust, cust.id == i.customer_id)
        .outerjoin(s, scoped_on(ctx, s.id == i.shipment_id, s))
        .outerjoin(decl, true())
        .outerjoin(bls, true())
        .join(rlz, true())
        .where(*_export_invoices(i), *in_scope(ctx, i))
    )


# --- #295 lc report (ADR 0394)


def _first_line(text: Any) -> ColumnElement[Any]:
    """The first non-blank line of a free-text field (MT700 50 and 51a), trimmed; NULL if none."""
    trimmed = func.btrim(text, " \r\n\t")
    return func.nullif(func.btrim(func.split_part(trimmed, "\n", 1), " \r\t"), "")


def _lc_utilised(ctx: ReportSqlContext, lc: Any) -> Any:
    """Drawn against the LC as `GET /letters-of-credit/{id}/utilisation` computes it
    (`LCTradeRepository.totals` plus the opening drawn amount): bank submissions in a drawn
    status, whatever else they cover."""
    sub = aliased(BankSubmission, name="bsub")
    drawn = [s.value for s in DRAWN_STATUSES]
    return (
        select(func.coalesce(func.sum(sub.amount).filter(sub.status.in_(drawn)), 0).label("drawn"))
        .where(sub.lc_id == lc.id, *in_scope(ctx, sub))
        .lateral("drw")
    )


def lc_register(ctx: ReportSqlContext) -> Source:
    lc = LetterOfCredit
    so = aliased(SalesOrder, name="lso")
    cust = aliased(Party, name="lcust")
    link = aliased(LCLink, name="llink")
    drw = _lc_utilised(ctx, lc)
    linked_order = (
        select(link.sales_order_id)
        .where(
            link.lc_id == lc.id,
            link.link_type == LCLinkType.SALES_ORDER.value,
            link.archived_at.is_(None),
        )
        .order_by(link.created_at, link.id)
        .limit(1)
        .scalar_subquery()
    )
    applicant = _first_line(lc.applicant)
    utilised = drw.c.drawn + lc.opening_drawn_amount
    balance = lc.amount - utilised
    return (
        select(
            lc.id.label("row_id"),
            lc.id.label("lc_id"),
            lc.lc_number.label("lc"),
            cust.id.label("buyer_id"),
            func.coalesce(_name(cust), applicant).label("buyer"),
            func.coalesce(cast(cust.id, String), "applicant:" + func.lower(applicant)).label(
                "buyer_key"
            ),
            _first_line(lc.issuing_bank).label("bank"),
            lc.currency.label("currency"),
            # The currency group's key is an expression of its own: grouped by the very column
            # that splits the money sums, GROUPING SETS would fold the group into the total.
            func.upper(lc.currency).label("currency_group"),
            lc.amount.label("amount"),
            utilised.label("utilised"),
            balance.label("balance"),
            to_base(ctx, balance, lc.currency).label("balance_base"),
            base_exact(ctx, balance, lc.currency).label("balance_base_exact"),
            lc.latest_shipment_date.label("latest_shipment"),
            lc.expiry_date.label("expiry"),
            month_of(lc.expiry_date).label("expiry_month"),
            lc.presentation_days.label("presentation_days"),
            lc.status.label("status"),
        )
        .select_from(lc)
        .join(drw, true())
        .outerjoin(so, scoped_on(ctx, so.id == func.coalesce(lc.sales_order_id, linked_order), so))
        .outerjoin(cust, cust.id == so.customer_id)
        .where(*in_scope(ctx, lc))
    )


# --- end #295


# --- #299 sales report (ADR 0394)

# The ADR 0103 report rate rule (`payments.ageing.report_rate`), applied at each order's
# confirmation date. Mirrored here because repositories don't import services; a test checks
# both equal `SOURCE_PREFERENCE` and `REPORT_RATE_MAX_AGE_DAYS`.
SALES_RATE_PREFERENCE: Final[tuple[str, ...]] = (
    FxRateSource.REFERENCE.value,
    FxRateSource.BANK.value,
    FxRateSource.MANUAL.value,
)
SALES_RATE_MAX_AGE_DAYS: Final = 31
# Orders that were confirmed and stay sold (a cancelled order is not a sale).
_SOLD: Final = (
    SalesOrderStatus.CONFIRMED.value,
    SalesOrderStatus.PARTIALLY_SHIPPED.value,
    SalesOrderStatus.SHIPPED.value,
    SalesOrderStatus.CLOSED.value,
)
_PERCENT_SCALE: Final = 2


def _sales_rate(ctx: ReportSqlContext, currency: Any, on: Any) -> Any:
    """1 `currency` in the base currency on the date `on`: the latest live rate dated on or
    before it and at most `SALES_RATE_MAX_AGE_DAYS` old, direct or the inverse of the opposite
    pair; on the same date the preferred source wins, then a direct rate, then the newest."""
    fx = aliased(FxRateRecord, name="sfx")
    direct = and_(fx.base == currency, fx.quote == ctx.base_currency)
    inverse = and_(fx.base == ctx.base_currency, fx.quote == currency)
    rank = case(
        *((fx.source == src, literal(i)) for i, src in enumerate(SALES_RATE_PREFERENCE)),
        else_=literal(len(SALES_RATE_PREFERENCE)),
    )
    return (
        select(
            case(
                (direct, cast(fx.rate, Numeric)),
                else_=func.round(literal(Decimal(1), Numeric) / fx.rate, 8),
            ).label("rate")
        )
        .where(
            fx.archived_at.is_(None),
            fx.rate > 0,
            fx.rate_date <= on,
            fx.rate_date >= on - SALES_RATE_MAX_AGE_DAYS,
            or_(direct, inverse),
        )
        .order_by(fx.rate_date.desc(), rank, case((direct, 0), else_=1), fx.id.desc())
        .limit(1)
        .lateral("srate")
    )


def _sales_dimension(
    dimension: SalesDimension,
    *,
    product: Any,
    buyer: Any,
    country: Any,
    person: Any,
    so: Any,
    aligned: Any,
) -> tuple[ColumnElement[Any], ColumnElement[Any]]:
    """The row key of one order line for `dimension`, and its label."""
    match dimension:
        case SalesDimension.PRODUCT:
            return cast(product.id, String), product.name
        case SalesDimension.CATEGORY:
            labels = [(product.category == k, literal(v)) for k, v in _SALES_CATEGORIES.items()]
            return product.category, case(*labels, else_=product.category)
        case SalesDimension.COUNTRY:
            return buyer.country, func.coalesce(country.name, buyer.country)
        case SalesDimension.BUYER:
            return cast(buyer.id, String), _name(buyer)
        case SalesDimension.SALESPERSON:
            return cast(so.salesperson_user_id, String), person.full_name
        case SalesDimension.MONTH:
            month = month_of(aligned)
            return month, month
        case SalesDimension.QUARTER:
            quarter = cast(
                func.to_char(aligned, "YYYY") + literal("-Q") + func.to_char(aligned, "Q"),
                String,
            )
            return quarter, quarter


_SALES_CATEGORIES: Final = dict(copy.PRODUCT_CATEGORY_LABELS)
_SALES_EMPTY: Final = {
    SalesDimension.SALESPERSON: copy.SALES_REPORT["unassigned"],
    SalesDimension.COUNTRY: copy.SALES_REPORT["no_country"],
    SalesDimension.CATEGORY: copy.SALES_REPORT["no_category"],
}


def _sales_params(
    ctx: ReportSqlContext,
) -> tuple[SalesDimension, SalesWindows, dict[str, object]]:
    p = ctx.params
    period = p.get("period")
    compare = p.get("compare")
    mode = (
        SalesCompare(compare[0])
        if isinstance(compare, tuple) and compare
        else SalesCompare.PREVIOUS_PERIOD
    )
    windows = sales_windows(ctx.today, period if isinstance(period, DateRange) else None, mode)
    group = p.get("dimension")
    dimension = (
        SalesDimension(group[0]) if isinstance(group, tuple) and group else SalesDimension.PRODUCT
    )
    return dimension, windows, dict(p)


def sales(ctx: ReportSqlContext) -> Source:
    """One row per value of the chosen dimension (`ctx.params["dimension"]`): confirmed sales in the
    period and in the period compared with, aggregated here (distinct orders, quantity in one
    unit, base value at each confirmation date's rate, change and share by window sums)."""
    dimension, w, params = _sales_params(ctx)
    so, ln = SalesOrder, SalesOrderLine
    buyer = aliased(Party, name="sbuyer")
    country = aliased(Country, name="scountry")
    person = aliased(User, name="sperson")
    product = aliased(Product, name="sproduct")
    on = local_date(ctx, so.confirmed_at)
    in_cur = and_(on >= w.start, on <= w.end)
    in_prev: ColumnElement[bool] = false()
    aligned: Any = on
    months = sales_month_shift(w)
    by_date = dimension in (SalesDimension.MONTH, SalesDimension.QUARTER)
    # Month and quarter rows have a previous value only when whole months line up: the previous
    # window's lines move by that many months (31 August + 3 months is 30 November).
    # (A previous-year window that overlaps the period has no month shift: no previous value.)
    compared = w.previous_start is not None and not (by_date and months is None)
    if compared and w.previous_start is not None and w.previous_end is not None:
        in_prev = and_(on >= w.previous_start, on <= w.previous_end)
        if by_date and months is not None:
            moved = cast(on + func.make_interval(0, months), Date)
            aligned = case((in_prev, moved), else_=on)
    net = ln.quantity - ln.cancelled_qty
    # The line's value net of its own discount, for what is still ordered (cancelled quantity
    # out); unrounded: rows and totals round once.
    exact = case((ln.quantity > 0, cast(ln.line_total, Numeric) * net / ln.quantity), else_=null())
    rate = _sales_rate(ctx, so.currency, on)
    exact_base = case((so.currency == ctx.base_currency, exact), else_=exact * rate.c.rate)
    key, label = _sales_dimension(
        dimension,
        product=product,
        buyer=buyer,
        country=country,
        person=person,
        so=so,
        aligned=aligned,
    )
    conds: list[ColumnElement[bool]] = [
        so.archived_at.is_(None),
        so.confirmed_at.is_not(None),
        so.status.in_(_SOLD),
        net > 0,
        or_(in_cur, in_prev),
        *in_scope(ctx, so),
    ]
    if isinstance(params.get("country"), str):
        conds.append(buyer.country == params["country"])
    category = params.get("category")
    if isinstance(category, tuple) and category:
        conds.append(product.category.in_(category))
    if isinstance(params.get("salesperson"), uuid.UUID):
        conds.append(so.salesperson_user_id == params["salesperson"])
    lines = (
        select(
            so.id.label("order_id"),
            key.label("dim_key"),
            label.label("dim_label"),
            on.label("on"),
            in_cur.label("is_current"),
            in_prev.label("is_previous"),
            net.label("qty"),
            ln.unit.label("unit"),
            exact_base.label("exact"),
        )
        .select_from(ln)
        .join(so, so.id == ln.sales_order_id)
        .join(buyer, buyer.id == so.customer_id)
        .join(product, product.id == ln.product_id)
        .outerjoin(country, country.iso2 == buyer.country)
        .outerjoin(person, person.id == so.salesperson_user_id)
        .join(rate, true(), isouter=True)
        .where(*conds)
        .subquery("slines")
    )
    cur, prev = lines.c.is_current, lines.c.is_previous

    def total_of(flag: Any) -> ColumnElement[Any]:
        """The exact sum over the flagged lines; NULL when one of them has no rate."""
        missing = func.count().filter(and_(flag, lines.c.exact.is_(None)))
        return case(
            (missing > 0, cast(null(), Numeric)),
            else_=func.coalesce(func.sum(lines.c.exact).filter(flag), 0),
        )

    value_exact = total_of(cur)
    prev_exact: ColumnElement[Any] = total_of(prev) if compared else cast(null(), Numeric)
    units = func.count(distinct(lines.c.unit)).filter(cur)
    one_unit = units == 1
    grand = func.sum(value_exact).over()
    complete = func.count().over() == func.count(value_exact).over()
    empty = _SALES_EMPTY.get(dimension)
    dim_label = func.min(lines.c.dim_label)
    return (
        select(
            cast(
                func.md5(literal(dimension.value + ":") + func.coalesce(lines.c.dim_key, "")),
                Uuid,
            ).label("row_id"),
            lines.c.dim_key.label("dimension_key"),
            (func.coalesce(dim_label, literal(empty)) if empty else dim_label).label("dimension"),
            func.max(lines.c.on).filter(cur).label("last_order"),
            func.count(distinct(lines.c.order_id)).filter(cur).label("orders"),
            case((one_unit, func.sum(lines.c.qty).filter(cur)), else_=null()).label("quantity"),
            case((one_unit, func.min(lines.c.unit).filter(cur)), else_=null()).label("unit"),
            money_round(value_exact, ctx.base_digits).label("value_base"),
            value_exact.label("value_base_exact"),
            money_round(prev_exact, ctx.base_digits).label("previous_base"),
            prev_exact.label("previous_base_exact"),
            case(
                (
                    prev_exact > 0,
                    func.round((value_exact - prev_exact) * 100 / prev_exact, _PERCENT_SCALE),
                ),
                else_=null(),
            ).label("change"),
            case(
                (and_(complete, grand > 0), func.round(value_exact * 100 / grand, _PERCENT_SCALE)),
                else_=null(),
            ).label("share"),
        )
        .select_from(lines)
        .group_by(lines.c.dim_key)
    )


# --- end #299


# --- #313 margin and freight reports (ADR 0394)

# The figures that come from the shipment-costs and margin services (one definition of margin,
# ADR 0371) are worked out per shipment by `app/services/report_margin_freight.py` and handed over
# in `ctx.params`; here they are a VALUES table the source joins, so the engine filters, sorts,
# pages, groups and totals them like any other column. Without them (a caller who sees no cost or
# amount column) the columns are NULL.
MARGIN_FACT_COLUMNS: Final[tuple[tuple[str, Any], ...]] = (
    ("shipment_id", Uuid()),
    ("revenue_base", Numeric()),
    ("costed_cost_base", Numeric()),
    ("costed_margin", Numeric()),
    ("actual_cost_base", Numeric()),
    ("actual_margin", Numeric()),
    ("variance_base", Numeric()),
    ("variance_driver", String()),
)
FREIGHT_FACT_COLUMNS: Final[tuple[tuple[str, Any], ...]] = (
    ("shipment_id", Uuid()),
    ("freight_base", Numeric()),
    ("local_base", Numeric()),
)


def _facts(ctx: ReportSqlContext, key: str, columns: tuple[tuple[str, Any], ...], name: str) -> Any:
    rows = ctx.params.get(key)
    if not rows:
        return select(*(cast(null(), t).label(n) for n, t in columns)).where(false()).subquery(name)
    table = values(*(column(n, t) for n, t in columns), name=name).data(list(rows))  # type: ignore[call-overload]
    # A column that is NULL on every row has no type in VALUES: cast each back to its own.
    return select(*(cast(table.c[n], t).label(n) for n, t in columns)).subquery(name + "_t")


def _default_etd(ctx: ReportSqlContext, etd: Any) -> list[ColumnElement[bool]]:
    """The window a request without an ETD filter gets (set by the service as `default_etd`): the
    shipments dated inside it, and those with no ETD yet (they belong to no window)."""
    window = ctx.params.get("default_etd")
    if not isinstance(window, DateRange):
        return []
    inside = [etd >= window.start, etd <= window.end] if window.start and window.end else []
    return [or_(etd.is_(None), and_(*inside))] if inside else []


def margin_report(ctx: ReportSqlContext) -> Source:
    s = Shipment
    cust = aliased(Party, name="cust")
    mf = _facts(ctx, "margin_facts", MARGIN_FACT_COLUMNS, "mf")
    return (
        select(
            s.id.label("row_id"),
            s.id.label("shipment_id"),
            s.ref.label("shipment"),
            s.customer_id.label("buyer_id"),
            _name(cust).label("buyer"),
            mf.c.revenue_base.label("revenue_base"),
            mf.c.costed_cost_base.label("costed_cost_base"),
            mf.c.costed_margin.label("costed_margin"),
            mf.c.actual_cost_base.label("actual_cost_base"),
            mf.c.actual_margin.label("actual_margin"),
            mf.c.variance_base.label("variance_base"),
            mf.c.variance_driver.label("variance_driver"),
            (mf.c.actual_margin < mf.c.costed_margin).label("below_costed"),
            local_date(ctx, s.etd).label("etd"),
            local_month(ctx, s.etd).label("etd_month"),
        )
        .select_from(s)
        .join(cust, cust.id == s.customer_id)
        .outerjoin(mf, mf.c.shipment_id == s.id)
        .where(*_live_shipment(s), *in_scope(ctx, s), *_default_etd(ctx, local_date(ctx, s.etd)))
    )


# ISO 6346 size code, first character = length: 2 is 20', 4 is 40', L is 45', M is 48'.
_TEU_BY_LENGTH: Final = (("2", 1), ("4", 2), ("L", 2), ("M", 2))


def freight_report(ctx: ReportSqlContext) -> Source:
    s = Shipment
    b = aliased(Booking, name="b")
    carrier, fwd = aliased(Party, name="carrier"), aliased(Party, name="fwd")
    ff = _facts(ctx, "freight_facts", FREIGHT_FACT_COLUMNS, "ff")
    length = func.upper(func.left(Container.size_type, 1))
    teu_sum = func.coalesce(
        func.sum(case(*((length == code, literal(n)) for code, n in _TEU_BY_LENGTH), else_=0)), 0
    )
    ctr = (
        select(cast(teu_sum, Integer).label("teu"))
        .where(Container.shipment_id == s.id, Container.archived_at.is_(None))
        .lateral("ctr")
    )
    ms = (
        select(
            func.max(Milestone.actual_at).filter(Milestone.code == "SAILED").label("atd"),
            func.max(Milestone.actual_at).filter(Milestone.code == "ARRIVED").label("ata"),
        )
        .where(Milestone.shipment_id == s.id)
        .lateral("ms")
    )
    forwarder_id = func.coalesce(s.forwarder_id, b.forwarder_id)
    mode = case(
        (s.mode == "air", "air"),
        (and_(s.mode == "sea", s.is_fcl.is_(True)), "sea_fcl"),
        (s.mode == "sea", "sea_lcl"),
        else_=null(),
    )
    per_teu = case(
        (ctr.c.teu > 0, func.round(ff.c.freight_base / ctr.c.teu, ctx.base_digits)), else_=null()
    )
    return (
        select(
            s.id.label("row_id"),
            s.id.label("shipment_id"),
            s.ref.label("shipment"),
            func.nullif(func.concat_ws(" \u2192 ", s.pol, s.pod), "").label("lane"),
            b.carrier_id.label("carrier_id"),
            _name(carrier).label("carrier"),
            forwarder_id.label("forwarder_id"),
            _name(fwd).label("forwarder"),
            ctr.c.teu.label("teu"),
            ff.c.freight_base.label("freight_base"),
            ff.c.local_base.label("local_base"),
            per_teu.label("per_teu_base"),
            days_between(local_date(ctx, ms.c.ata), local_date(ctx, ms.c.atd)).label(
                "transit_days"
            ),
            case(
                (
                    and_(ms.c.ata.is_not(None), s.baseline_eta.is_not(None)),
                    ms.c.ata <= s.baseline_eta,
                ),
                else_=null(),
            ).label("on_time"),
            mode.label("freight_mode"),
            local_date(ctx, s.etd).label("etd"),
            local_month(ctx, s.etd).label("etd_month"),
        )
        .select_from(s)
        .join(ctr, true())
        .join(ms, true())
        .outerjoin(b, and_(b.shipment_id == s.id, b.is_current.is_(True)))
        .outerjoin(carrier, carrier.id == b.carrier_id)
        .outerjoin(fwd, fwd.id == forwarder_id)
        .outerjoin(ff, ff.c.shipment_id == s.id)
        .where(*_live_shipment(s), *in_scope(ctx, s), *_default_etd(ctx, local_date(ctx, s.etd)))
    )


# --- end #313


# --- #314 licences report (ADR 0394)


def _licence_fulfilled(a: Any) -> Any:
    """What the licence's export links have discharged, exactly as the ledger computes it
    (`ReliefRepository.fulfilled`: the sum of `value` over the `export` links). A LATERAL
    aggregate in the one SELECT, not a query per licence."""
    lk = aliased(ReliefAuthorisationLink, name="eolink")
    return (
        select(func.coalesce(func.sum(lk.value), 0).label("value"))
        .where(lk.authorisation_id == a.id, lk.kind == ReliefLinkKind.EXPORT.value)
        .lateral("eof")
    )


def licences(ctx: ReportSqlContext) -> Source:
    a = ReliefAuthorisation
    eof = _licence_fulfilled(a)
    required = a.eo_required_value
    fulfilled = eof.c.value
    # Left to export: never below zero (an over-fulfilled licence has nothing left).
    balance = func.greatest(required - fulfilled, 0)

    def base(key: str, amount: Any) -> list[Any]:
        return [
            to_base(ctx, amount, a.currency).label(key),
            base_exact(ctx, amount, a.currency).label(f"{key}_exact"),
        ]

    return (
        select(
            a.id.label("row_id"),
            a.id.label("licence_id"),
            a.number.label("licence"),
            a.programme_code.label("type"),
            a.issued_on.label("issued"),
            *base("eo_required_base", required),
            *base("eo_fulfilled_base", fulfilled),
            *base("eo_balance_base", balance),
            case(
                (required > 0, func.round(fulfilled * 100 / required, _LICENCE_PERCENT_SCALE)),
                else_=null(),
            ).label("fulfilled"),
            a.obligation_due_on.label("eo_deadline"),
            a.status.label("status"),
        )
        .select_from(a)
        .join(eof, true())
        .where(a.archived_at.is_(None))
    )


_LICENCE_PERCENT_SCALE: Final = 2

# --- end #314


SOURCES: Final[dict[ReportKey, Callable[[ReportSqlContext], Source]]] = {
    ReportKey.ORDER_BOOK: order_book,
    ReportKey.SHIPMENT_REGISTER: shipment_register,
    ReportKey.PENDING_DOCUMENTS: pending_documents,
    ReportKey.RECEIVABLES_AGEING: receivables_ageing,
    ReportKey.REALISATION_PENDING: realisation_pending,
    ReportKey.INCENTIVES_PENDING: incentives_pending,
    ReportKey.EXPORT_REGISTER: export_register,
    # --- #295 lc report
    ReportKey.LC: lc_register,
    # --- end #295
    # --- #299 sales report
    ReportKey.SALES: sales,
    # --- end #299
    # --- #313 margin and freight reports
    ReportKey.MARGIN: margin_report,
    ReportKey.FREIGHT: freight_report,
    # --- end #313
    # --- #314 licences report
    ReportKey.LICENCES: licences,
    # --- end #314
}
