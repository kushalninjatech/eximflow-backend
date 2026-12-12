"""Reports (RPT-01…RPT-09; ADRs 0109-0111): the catalogue and a report's data.

For each request the service resolves the report for the workspace (its country pack names the
customs declaration, the realisation certificate and the incentive programmes; reports the pack
has no use for don't exist there), narrows it to what the caller may see (costs, margins and
suppliers: the caller's field policy, `field_visible`, ADR 0145; receivable amounts: `finance:read`), validates `filters`, `group_by` and `sort` against that, and
builds the SQL context: today and the time zone of the workspace, its base currency and the ADR
0103 report rate of every currency that has one. The repository pages and totals the rows; the
service turns them into cells (times in the workspace's zone) and names missing rates instead of
inventing base amounts. Export jobs use the same `prepare` / `stream` / `totals`.
"""

from __future__ import annotations

import builtins
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.access_policy import AccessPolicy
from app.core.constants import TradeDirection
from app.core.copy.margin_freight_reports import MARGIN_FREIGHT_REPORT
from app.core.exceptions import NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.payment_constants import FxRateSource
from app.core.permissions import Permission
from app.core.record_constants import ExportFormat
from app.core.report_constants import (
    MARGIN_FREIGHT_DEFAULT_DAYS,
    REPORT_MARGIN_MAX_SHIPMENTS,
    REPORT_MAX_GROUPS,
    ColumnType,
    FilterType,
    ReportKey,
    Sensitivity,
)
from app.core.reports import (
    CATALOGUE,
    Column,
    DateRange,
    PackTerms,
    Report,
    ReportRequest,
    Sort,
    Visibility,
    available,
    decode_filters,
    may_open,
    parse_request,
    report_visibility,
    resolve,
    visible,
)
from app.core.tenancy import TenantContext
from app.models.tenant import Tenant
from app.packs.base import CountryPack, ProgrammeKind  # ProgrammeKind: #314
from app.packs.customs import schema_for
from app.packs.registry import declarations_of
from app.repositories.identity import TenantRepository
from app.repositories.reports import (
    Aggregate,
    Amount,
    BaseRate,
    DeadlinePeriod,
    ReportRepository,
    ReportSqlContext,
    ReportTotals,
)
from app.schemas.report import (
    ReportAmountRead,
    ReportCatalogue,
    ReportCell,
    ReportColumnRead,
    ReportData,
    ReportDefinitionRead,
    ReportFilterRead,
    ReportGroupBlock,
    ReportGroupRead,
    ReportOption,
    ReportRateRead,
    ReportRow,
    ReportTotalsRead,
)
from app.services.payments.ageing import REPORT_RATE_MAX_AGE_DAYS, RateRow, ReportRate, report_rate
from app.services.payments.money import digits
from app.services.payments_support import pack_for, tenant_today, tenant_zone
from app.services.report_margin_freight import MarginFreightFacts

# --- #313 margin and freight reports
MARGIN_FREIGHT_REPORTS = frozenset({ReportKey.MARGIN, ReportKey.FREIGHT})
# The columns worked out by the shipment-costs and margin services.
MARGIN_COMPUTED = frozenset(
    {
        "revenue_base",
        "costed_cost_base",
        "costed_margin",
        "actual_cost_base",
        "actual_margin",
        "variance_base",
        "variance_driver",
    }
)
FREIGHT_COMPUTED = frozenset({"freight_base", "local_base", "per_teu_base"})
# --- end #313

FORMATS = [ExportFormat.XLSX, ExportFormat.CSV, ExportFormat.PDF]


# ---------------------------------------------------------------- pack terms


def pack_terms(pack: CountryPack) -> PackTerms:
    """What the pack calls the declaration, its office and value, the realisation certificate
    and the incentive programmes (hard rule 9: the core names none of them)."""
    labels: dict[str, str] = {}
    export = next(iter(declarations_of(pack, TradeDirection.EXPORT)), None)
    if export is not None:
        schema = schema_for(export)
        labels["declaration_number"] = schema.number_label
        labels["declaration_date"] = f"{export.name} date"
        labels["port"] = schema.office_label
        cleared = next((e for e in schema.events if e.effect.value == "cleared"), None)
        if cleared is not None:
            labels["cleared_on"] = f"{cleared.name}: date"
        if schema.value_basis_label:
            labels["fob_value"] = schema.value_basis_label
            labels["fob_base"] = copy.REPORTS["customs_currency_value"].format(
                value=schema.value_basis_label
            )
    scheme = pack.realisation
    realisation = scheme is not None and any(d.value == "export" for d in scheme.directions)
    if scheme is not None and scheme.certificate is not None:
        name = scheme.certificate.name
        labels["certificate_number"] = f"{name} number"
        labels["certificate_date"] = f"{name} date"
    programmes = {p.code: p.name for p in pack.incentive_programs}
    # --- #314 licences report: the duty-relief programmes a licence is held under.
    licence_programmes = {
        p.code: p.name for p in pack.incentive_programs if p.kind is ProgrammeKind.RELIEF
    }
    # --- end #314
    return PackTerms(
        realisation=realisation,
        incentives=bool(programmes),
        labels=labels,
        programmes=programmes,
        licence_programmes=licence_programmes,  # --- #314 licences report
    )


def _periods(pack: CountryPack) -> tuple[tuple[DeadlinePeriod, ...], int | None]:
    scheme = pack.realisation
    if scheme is None:
        return (), None
    periods = tuple(
        DeadlinePeriod(p.months, p.effective_from, p.effective_to, p.currency)
        for p in scheme.periods
    )
    return periods, scheme.deadline_months


# ---------------------------------------------------------------- reads


def _options(options: Mapping[str, str] | None) -> list[ReportOption] | None:
    if options is None:
        return None
    return [ReportOption(code=k, label=v) for k, v in options.items()]


def column_read(c: Column, base_currency: str) -> ReportColumnRead:
    return ReportColumnRead(
        key=c.key,
        label=c.title,
        type=c.type,
        currency_column=c.currency_column,
        currency=base_currency if c.base_currency else None,
        unit_column=c.unit_column,
        link_type=c.link_type,
        sortable=c.sortable,
        summable=c.summable,
        restricted=None if c.sensitivity is Sensitivity.NONE else c.sensitivity,
        options=_options(c.options),
    )


def definition_read(report: Report, base_currency: str) -> ReportDefinitionRead:
    return ReportDefinitionRead(
        key=report.key,
        title=report.title,
        description=report.description,
        screen=report.screen,
        columns=[column_read(c, base_currency) for c in report.columns],
        filters=[
            ReportFilterRead(
                key=f.key,
                label=f.title,
                type=f.type,
                # `multiple`: #299 (a parameter enum that takes several values).
                multiple=f.type is FilterType.ENUM and (f.multiple or not f.parameter),
                options=_options(f.options),
                parameter=f.parameter,
            )
            for f in report.filters
        ],
        group_by=[ReportGroupRead(key=g.key, label=g.title) for g in report.groups],
        default_sort=str(report.default_sort),
        formats=list(FORMATS),
    )


def cell(column: Column, value: object, zone: tzinfo) -> ReportCell:
    """A database value as the report shows it: exact decimals, times in the workspace's zone."""
    if value is None:
        return None
    match column.type:
        case ColumnType.DATETIME:
            assert isinstance(value, datetime)
            return value.astimezone(zone)
        case ColumnType.DATE:
            assert isinstance(value, date)
            return value
        case ColumnType.INTEGER:
            return value if isinstance(value, int) else int(str(value))
        case ColumnType.MONEY | ColumnType.QUANTITY | ColumnType.RATE | ColumnType.PERCENT:
            return value if isinstance(value, Decimal) else Decimal(str(value))
        case ColumnType.BOOLEAN:
            return bool(value)
        case _:
            return str(value)


def group_key(value: object) -> str | None:
    return None if value is None else str(value)


@dataclass(frozen=True)
class PreparedReport:
    """A validated request with everything its SQL and its files need."""

    request: ReportRequest
    sql: ReportSqlContext
    visibility: Visibility
    rates: Mapping[str, ReportRate]
    zone: tzinfo
    workspace: str
    # --- #313 filters the service applied because the request sent none (shown with the data)
    applied: Mapping[str, object] = field(default_factory=dict)
    # --- end #313

    @property
    def report(self) -> Report:
        return self.request.report

    @property
    def base_currency(self) -> str:
        return self.sql.base_currency

    def group_label(self, label: object) -> str | None:
        group = self.request.group
        if label is None or group is None:
            return None
        column = self.report.column(group.label_column)
        if column is not None and column.options and str(label) in column.options:
            return column.options[str(label)]
        return str(label)

    def amount_read(self, column: Column, amount: Amount) -> ReportAmountRead:
        if column.type is ColumnType.QUANTITY:
            return ReportAmountRead(unit=amount.dim, amount=amount.value)
        if column.type is ColumnType.MONEY:
            return ReportAmountRead(currency=amount.dim, amount=amount.value)
        return ReportAmountRead(amount=amount.value)

    def values(self, aggregate: Aggregate) -> dict[str, builtins.list[ReportAmountRead]]:
        out: dict[str, builtins.list[ReportAmountRead]] = {}
        for c in self.report.columns:
            if c.summable:
                out[c.key] = [self.amount_read(c, a) for a in aggregate.sums.get(c.key, [])]
        return out

    def row(self, raw: Mapping[str, Any]) -> ReportRow:
        values: dict[str, ReportCell] = {}
        links = {}
        for c in self.report.columns:
            values[c.key] = cell(c, raw.get(c.key), self.zone)
            if c.link_column and raw.get(c.link_column) is not None:
                links[c.key] = raw[c.link_column]
        group = self.request.group
        return ReportRow(
            id=raw["row_id"],
            group=group_key(raw.get(group.column)) if group is not None else None,
            values=values,
            links=links,
        )

    def currencies_converted(self, totals: ReportTotals) -> builtins.list[str]:
        """Foreign currencies that a visible base column converts."""
        found: set[str] = set()
        for c in self.report.columns:
            if c.base_of:
                found |= {a.dim for a in totals.total.sums.get(c.base_of, []) if a.dim is not None}
        return sorted(found - {self.base_currency})

    # ------------------------------------------------------------ describing the request

    def filter_lines(self) -> builtins.list[str]:
        """Each applied filter as "Label: value" (codes as their labels)."""
        lines = []
        for key, value in self.request.filters.items():
            spec = self.report.filter(key)
            if spec is None:  # pragma: no cover - parsed against this report
                continue
            match value:
                case DateRange():
                    text = " to ".join(
                        d.isoformat() if d else "…" for d in (value.start, value.end)
                    )
                case tuple():
                    options = spec.options or {}
                    text = ", ".join(options.get(v, v) for v in value)
                case bool():
                    text = copy.REPORTS["yes"] if value else copy.REPORTS["no"]
                case _:
                    text = str(value)
            lines.append(f"{spec.title}: {text}")
        return lines

    def notes(self, totals: ReportTotals) -> builtins.list[str]:
        _, missing = self.rates_used(totals)
        if not missing:
            return []
        return [copy.REPORTS["missing_rates"].format(currencies=", ".join(missing))]

    def meta_line(self, *, generated: datetime) -> builtins.list[str]:
        r = copy.REPORTS
        line = [
            self.workspace,
            f"{r['as_of']} {self.sql.today.isoformat()}",
            f"{r['time_zone']} {self.sql.time_zone}",
            f"{r['generated']} {generated.strftime('%Y-%m-%d %H:%M')}",
        ]
        if self.request.group is not None:
            line.append(f"{r['group_by']} {self.request.group.title}")
        line += self.filter_lines()
        return [x for x in line if x]

    def about(self, totals: ReportTotals, *, generated: datetime) -> builtins.list[tuple[str, str]]:
        """The About sheet of a report file: what it is, as of when, filtered how, which
        exchange rates its base-currency figures used."""
        r = copy.REPORTS
        sort = self.report.column(self.request.sort.column)
        lines: list[tuple[str, str]] = [
            (r["report"], self.report.title),
            (r["workspace"], self.workspace),
            (r["as_of"], self.sql.today.isoformat()),
            (r["generated"], generated.strftime("%Y-%m-%d %H:%M")),
            (r["time_zone"], self.sql.time_zone),
            (r["base_currency"], self.base_currency),
        ]
        filters = self.filter_lines()
        lines += [(r["filters"], f) for f in filters] or [(r["filters"], r["no_filters"])]
        if self.request.group is not None:
            lines.append((r["group_by"], self.request.group.title))
        if sort is not None:
            direction = " ↓" if self.request.sort.descending else ""
            lines.append((r["sort"], f"{sort.title}{direction}"))
        lines.append((r["rows"], str(totals.total.count)))
        rates, _ = self.rates_used(totals)
        for rate in rates:
            lines.append(
                (
                    r["rates"],
                    r["rate_line"].format(
                        currency=rate.currency,
                        rate=format(rate.rate, "f"),
                        base=self.base_currency,
                        date=rate.rate_date.isoformat(),
                        source=rate.source.value,
                    ),
                )
            )
        lines += [("", n) for n in self.notes(totals)]
        return lines

    def rates_used(self, totals: ReportTotals) -> tuple[list[ReportRateRead], list[str]]:
        used, missing = [], []
        for code in self.currencies_converted(totals):
            rate = self.rates.get(code)
            if rate is None:
                missing.append(code)
            else:
                used.append(
                    ReportRateRead(
                        currency=code,
                        rate=rate.rate,
                        rate_date=rate.rate_date,
                        source=rate.source,
                        inverse=rate.inverse,
                    )
                )
        return used, missing


class ReportService:
    def __init__(
        self,
        ctx: TenantContext,
        permissions: frozenset[Permission],
        reports: ReportRepository,
        tenants: TenantRepository,
        *,
        policy: AccessPolicy | None = None,
    ) -> None:
        self._ctx = ctx
        self._permissions = permissions
        self._policy = policy if policy is not None else AccessPolicy.build(permissions)
        self._reports = reports
        self._tenants = tenants

    def visibility(self, report: Report) -> Visibility:
        """What this caller sees of `report` (ADR 0145): per class, on the report's record."""
        return report_visibility(self._policy, report)

    async def _tenant(self) -> Tenant | None:
        return await self._tenants.get(self._ctx.tenant_id)

    @staticmethod
    def _base(tenant: Tenant | None) -> str:
        return tenant.base_currency if tenant is not None else "USD"

    async def catalogue(self) -> ReportCatalogue:
        tenant = await self._tenant()
        terms = pack_terms(pack_for(tenant))
        base = self._base(tenant)
        items = [
            definition_read(visible(resolve(r, terms), self.visibility(r)), base)
            for r in CATALOGUE.values()
            if may_open(r, self._permissions) and available(r, terms)
        ]
        return ReportCatalogue(
            items=items,
            base_currency=base,
            time_zone=tenant.timezone if tenant is not None else "UTC",
        )

    def _definition(self, key: str) -> Report:
        try:
            report = CATALOGUE[ReportKey(key)]
        except ValueError:
            raise NotFoundError(copy.REPORTS["not_found"], context={"report": key}) from None
        if not may_open(report, self._permissions):
            raise PermissionDeniedError(
                copy.REPORTS["no_access"],
                context={"report": key, "permissions": sorted(p.value for p in report.permissions)},
            )
        return report

    async def prepare(
        self,
        key: str,
        *,
        filters: Mapping[str, object],
        group_by: str | None,
        sort: str | None,
    ) -> PreparedReport:
        report = self._definition(key)
        tenant = await self._tenant()
        pack = pack_for(tenant)
        terms = pack_terms(pack)
        if not available(report, terms):
            raise NotFoundError(copy.REPORTS["not_available"], context={"report": key})
        vis = self.visibility(report)
        shown = visible(resolve(report, terms), vis)
        request = parse_request(shown, filters, group_by, sort)
        # --- #299 sales report: a group-by that is a parameter becomes the `dimension` filter
        # (sent group, else the filter, else the first group); the engine doesn't group.
        if shown.group_as_parameter and shown.groups:
            sent = request.filters.get("dimension")
            key = (
                request.group.key
                if request.group is not None
                else sent[0]
                if isinstance(sent, tuple) and sent
                else shown.groups[0].key
            )
            request = replace(request, filters={**request.filters, "dimension": (key,)}, group=None)
        params: dict[str, object] = {
            k: v for k, v in request.filters.items() if (f := shown.filter(k)) and f.parameter
        }
        # --- end #299
        today = tenant_today(tenant)
        base = self._base(tenant)
        rates: dict[str, ReportRate] = {}
        if any(c.base_currency for c in shown.columns):
            rates = await self._rates(request, base, today)
        periods, default_months = _periods(pack)
        sql = ReportSqlContext(
            today=today,
            now=clock.now(),
            time_zone=tenant.timezone if tenant is not None else "UTC",
            base_currency=base,
            base_digits=digits(base),
            rates={c: BaseRate(r.rate, r.rate_date) for c, r in rates.items()},
            periods=periods,
            default_months=default_months,
            params=params,  # --- #299 sales report
        )
        # --- #313 margin and freight reports
        applied: dict[str, object] = {}
        if request.report.key in MARGIN_FREIGHT_REPORTS:
            if "etd" not in request.filters:
                # The last 90 days up to today; an ETD filter of the request replaces it.
                window = DateRange(today - timedelta(days=MARGIN_FREIGHT_DEFAULT_DAYS), today)
                sql = replace(sql, params={**sql.params, "default_etd": window})
                applied["etd"] = {"from": window.start.isoformat(), "to": today.isoformat()}  # type: ignore[union-attr]
            sql = await self._with_margin_freight(request, sql)
        # --- end #313
        return PreparedReport(
            request=request,
            sql=sql,
            visibility=vis,
            rates=rates,
            zone=tenant_zone(tenant),
            workspace=tenant.name if tenant is not None else "",
            applied=applied,  # --- #313
        )

    # --- #313 margin and freight reports
    async def _with_margin_freight(
        self, request: ReportRequest, sql: ReportSqlContext
    ) -> ReportSqlContext:
        """The context with the figures the shipment-costs and margin services give for the
        shipments the request keeps (`app/services/report_margin_freight.py`): chosen in SQL first
        (filters on computed columns left out), refused above the limit."""
        report = request.report
        margin = report.key is ReportKey.MARGIN
        computed = MARGIN_COMPUTED if margin else FREIGHT_COMPUTED
        if not any(report.column(k) is not None for k in computed):
            return sql  # the caller sees none of them: nothing to work out
        ids_request = ReportRequest(
            report=report,
            filters={k: v for k, v in request.filters.items() if k != "below_costed"},
            group=None,
            sort=Sort("shipment"),
        )
        size = REPORT_MARGIN_MAX_SHIPMENTS + 1
        page = await self._reports.page(ids_request, sql, cursor=None, limit=size, max_limit=size)
        if len(page.rows) > REPORT_MARGIN_MAX_SHIPMENTS:
            raise ValidationFailedError(
                MARGIN_FREIGHT_REPORT["too_large"].format(max=REPORT_MARGIN_MAX_SHIPMENTS),
                details={
                    "field": "filters",
                    "code": "report_too_large",
                    "max": REPORT_MARGIN_MAX_SHIPMENTS,
                },
            )
        tenant = await self._tenant()
        ids = [row["row_id"] for row in page.rows]
        facts = MarginFreightFacts(
            self._reports, self._ctx.tenant_id, self._policy, self._base(tenant)
        )
        if margin:
            rows = await facts.margin(ids)
            return replace(sql, params={**sql.params, "margin_facts": tuple(rows)})
        rows = await facts.freight(ids)
        return replace(sql, params={**sql.params, "freight_facts": tuple(rows)})

    # --- end #313

    async def check_view(
        self,
        key: ReportKey,
        *,
        filters: Mapping[str, object],
        group_by: str | None,
        shared: bool,
        sort: str | None = None,
        columns: Sequence[str] | None = None,
    ) -> None:
        """A saved view or view preference of a report: its filters, grouping, sort and columns
        must be ones the report accepts — for every member when the view is shared (422
        otherwise)."""
        report = self._definition(key.value)
        terms = pack_terms(pack_for(await self._tenant()))
        if not available(report, terms):
            raise NotFoundError(copy.REPORTS["not_available"], context={"report": key.value})
        vis = Visibility(costs=False, amounts=False) if shared else self.visibility(report)
        shown = visible(resolve(report, terms), vis)
        parse_request(shown, filters, group_by, sort)
        # --- #603 saved view state
        unknown = [c for c in columns or () if shown.column(c) is None]
        if unknown:
            raise ValidationFailedError(
                copy.REPORTS["unknown_view_column"].format(columns=", ".join(unknown)),
                details={"field": "columns", "code": "unknown_column", "unknown": unknown},
            )
        # --- end #603

    async def _rates(self, request: ReportRequest, base: str, today: date) -> dict[str, ReportRate]:
        source_filter = request.parameter("rate_source")
        source = (
            FxRateSource(source_filter[0])
            if isinstance(source_filter, tuple) and source_filter
            else None
        )
        records = await self._reports.rates_with(
            base, on=today, max_age_days=REPORT_RATE_MAX_AGE_DAYS
        )
        rows = [
            RateRow(r.id, r.base, r.quote, r.rate_date, r.rate, FxRateSource(r.source))
            for r in records
        ]
        out: dict[str, ReportRate] = {}
        for code in sorted({r.base for r in rows} | {r.quote for r in rows} - {base}):
            found = report_rate(rows, code, base, today, source=source)
            if found is not None:
                out[code] = found
        return out

    async def data(
        self,
        key: str,
        *,
        filters: str | None,
        group_by: str | None,
        sort: str | None,
        cursor: str | None,
        limit: int | None,
        groups_only: bool = False,  # --- #603 every group's subtotals, no rows
    ) -> ReportData:
        prep = await self.prepare(
            key, filters=decode_filters(filters), group_by=group_by, sort=sort
        )
        request = prep.request
        # --- #603 groups only
        if groups_only:
            if request.group is None:
                raise ValidationFailedError(
                    copy.REPORTS["group_by_required"],
                    details={"field": "group_by", "code": "group_by_required"},
                )
            totals = await self._reports.totals(request, prep.sql, groups=None)
            if len(totals.groups) > REPORT_MAX_GROUPS:
                raise ValidationFailedError(
                    copy.REPORTS["too_many_groups"].format(max=REPORT_MAX_GROUPS),
                    details={
                        "field": "group_by",
                        "code": "too_many_groups",
                        "max": REPORT_MAX_GROUPS,
                    },
                )
            page_rows: list[dict[str, Any]] = []
            next_cursor: str | None = None
            groups = [_group_block(prep, g) for g in totals.groups]
        else:
            page = await self._reports.page(request, prep.sql, cursor=cursor, limit=limit)
            page_rows = list(page.rows)
            next_cursor = page.next_cursor
            keys: list[object] = []
            if request.group is not None:
                keys = list(dict.fromkeys(row.get(request.group.column) for row in page.rows))
            totals = await self._reports.totals(
                request, prep.sql, groups=keys if request.group is not None else None
            )
            by_key = {g.key: g for g in totals.groups}
            groups = [_group_block(prep, by_key[k]) for k in keys if k in by_key]
        # --- end #603
        rates, missing = prep.rates_used(totals)
        notes = []
        if missing:
            notes.append(copy.REPORTS["missing_rates"].format(currencies=", ".join(missing)))
        return ReportData(
            key=prep.report.key,
            title=prep.report.title,
            as_of=prep.sql.today,
            time_zone=prep.sql.time_zone,
            generated_at=clock.now().astimezone(prep.zone),
            base_currency=prep.base_currency,
            filters={**request.filters_json(), **prep.applied},
            group_by=request.group.key if request.group is not None else _dimension(prep),
            sort=str(request.sort),
            columns=[column_read(c, prep.base_currency) for c in prep.report.columns],
            costs_visible=prep.visibility.costs,
            amounts_visible=prep.visibility.amounts,
            rows=[prep.row(r) for r in page_rows],
            groups=groups,
            totals=ReportTotalsRead(count=totals.total.count, values=prep.values(totals.total)),
            rates=rates,
            missing_rates=missing,
            notes=notes,
            next_cursor=next_cursor,
        )

    # ---------------------------------------------------------------- for export jobs

    async def count(self, prep: PreparedReport) -> int:
        return await self._reports.count(prep.request, prep.sql)

    async def all_totals(self, prep: PreparedReport) -> ReportTotals:
        return await self._reports.totals(prep.request, prep.sql, groups=None)

    def stream(
        self, prep: PreparedReport, *, batch: int, max_rows: int
    ) -> AsyncIterator[builtins.list[dict[str, Any]]]:
        return self._reports.stream(prep.request, prep.sql, batch=batch, max_rows=max_rows)

    # --- #99 report questions
    async def question_context(self) -> QuestionContext:
        """The reports to offer a question, with today's date and the workspace's settings. No
        rates and no report SQL: only the tenant row is read."""
        tenant = await self._tenant()
        terms = pack_terms(pack_for(tenant))
        offered = {
            r.key: visible(resolve(r, terms), self.visibility(r))
            for r in CATALOGUE.values()
            if may_open(r, self._permissions) and available(r, terms)
        }
        return QuestionContext(
            reports=offered,
            today=tenant_today(tenant),
            time_zone=tenant.timezone if tenant is not None else "UTC",
            base_currency=self._base(tenant),
            fiscal_year_start_month=tenant.fiscal_year_start_month if tenant is not None else 1,
        )

    # --- end #99


# --- #603 groups only


def _group_block(prep: PreparedReport, group: Any) -> ReportGroupBlock:
    return ReportGroupBlock(
        key=group_key(group.key),
        label=prep.group_label(group.label),
        count=group.aggregate.count,
        values=prep.values(group.aggregate),
    )


# --- end #603

# --- #299 sales report


def _dimension(prep: PreparedReport) -> str | None:
    """A report whose group-by is a parameter answers with it as its group-by."""
    if not prep.report.group_as_parameter:
        return None
    value = prep.request.filters.get("dimension")
    return value[0] if isinstance(value, tuple) and value else None


# --- end #299


# --- #99 report questions
@dataclass(frozen=True, slots=True)
class QuestionContext:
    """What a question about the reports is answered against: the reports this caller may open in
    this workspace (resolved for its pack, narrowed to what the caller sees) and the workspace's
    date, zone, base currency and fiscal year."""

    reports: Mapping[ReportKey, Report]
    today: date
    time_zone: str
    base_currency: str
    fiscal_year_start_month: int


# --- end #99
