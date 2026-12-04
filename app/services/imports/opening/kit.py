"""Everything the open-balance kinds need, assembled once per request (`api/deps.py`), and the
marker that records what an import created (ADR 0112 §7)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from app.core import copy
from app.core.constants import AuditAction
from app.core.integration_constants import ImportedSubject, ImportKind
from app.core.tenancy import TenantContext
from app.models.imports import Import, ImportedRecord
from app.models.tenant import Tenant
from app.repositories.activity import AuditRepository
from app.repositories.imports import ImportedRecordRepository
from app.services.imports.importers import Importer, RecordMarker
from app.services.imports.opening.context import (
    FxRates,
    Invoices,
    LettersOfCredit,
    OpeningContext,
    OpeningLookup,
    PartySource,
    PriceLists,
    Realisations,
    SalesOrders,
    Shipments,
)
from app.services.imports.opening.invoices import OpenInvoiceImporter
from app.services.imports.opening.lcs import OpenLCImporter
from app.services.imports.opening.leads import LeadImporter, LeadTargetFactory  # --- #316 leads
from app.services.imports.opening.orders import OpenOrderImporter
from app.services.imports.opening.price_lists import PriceListImporter
from app.services.imports.opening.realisations import OpenRealisationImporter
from app.services.imports.opening.refs import WorkspaceFacts
from app.services.imports.opening.shipments import OpenShipmentImporter
from app.services.payments_support import tenant_today

OPENING_KINDS = frozenset(
    {
        ImportKind.PRICE_LISTS,
        ImportKind.OPEN_ORDERS,
        ImportKind.OPEN_SHIPMENTS,
        ImportKind.OPEN_INVOICES,
        ImportKind.OPEN_REALISATIONS,
        ImportKind.OPEN_LCS,
    }
)


def workspace_facts(tenant: Tenant | None) -> WorkspaceFacts:
    """The import's day in the workspace's time zone, its base currency, country and fiscal
    year (unknown workspace: ISO "unknown" codes, January)."""
    return WorkspaceFacts(
        today=tenant_today(tenant),
        base_currency=tenant.base_currency if tenant is not None else "XXX",
        country=tenant.country if tenant is not None else None,
        fiscal_year_start_month=tenant.fiscal_year_start_month if tenant is not None else 1,
    )


class ImportMarker:
    """`RecordMarker` over `imported_records` and the record's own history: which import and rows
    a record came from, and an audit entry on the record saying so."""

    def __init__(
        self,
        ctx: TenantContext,
        records: ImportedRecordRepository,
        audit: AuditRepository,
        imp: Import,
    ) -> None:
        self._ctx = ctx
        self._records = records
        self._audit = audit
        self._import = imp

    async def mark(
        self, subject: ImportedSubject, subject_id: uuid.UUID, rows: Sequence[int]
    ) -> None:
        await self._records.add(
            ImportedRecord(
                tenant_id=self._ctx.tenant_id,
                import_id=self._import.id,
                kind=self._import.kind,
                subject_type=subject.value,
                subject_id=subject_id,
                row_numbers=sorted(rows),
            )
        )
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=subject.value,
            subject_id=subject_id,
            summary=copy.OPENING_BALANCES["imported_summary"].format(
                filename=self._import.filename
            )[:500],
            changes={
                "source": {"from": None, "to": "import"},
                "import_id": {"from": None, "to": str(self._import.id)},
                "rows": {"from": None, "to": sorted(rows)},
            },
        )


@dataclass(frozen=True)
class OpeningKit:
    lookup: OpeningLookup
    parties: PartySource
    records: ImportedRecordRepository
    audit: AuditRepository
    workspace: Callable[[], Awaitable[WorkspaceFacts]]
    price_lists: PriceLists
    sales_orders: SalesOrders
    shipments: Shipments
    invoices: Invoices
    fx_rates: FxRates
    realisations: Realisations
    lcs: LettersOfCredit
    # --- #316 leads: enquiries made from lead rows, on the import's session (None: not wired).
    leads: LeadTargetFactory | None = None

    def importer(
        self, ctx: TenantContext, imp: Import, marker: RecordMarker | None = None
    ) -> Importer:
        kind = ImportKind(imp.kind)
        mark = marker or ImportMarker(ctx, self.records, self.audit, imp)
        context = OpeningContext(self.lookup, self.parties, mark, self.workspace, imp.filename)
        match kind:
            case ImportKind.PRICE_LISTS:
                return PriceListImporter(context, self.price_lists, mark)
            case ImportKind.OPEN_ORDERS:
                return OpenOrderImporter(context, self.sales_orders, mark)
            case ImportKind.OPEN_SHIPMENTS:
                return OpenShipmentImporter(context, self.shipments, mark)
            case ImportKind.OPEN_INVOICES:
                return OpenInvoiceImporter(context, self.invoices, self.fx_rates, mark)
            case ImportKind.OPEN_REALISATIONS:
                return OpenRealisationImporter(context, self.realisations, mark)
            case ImportKind.OPEN_LCS:
                return OpenLCImporter(context, self.lcs, mark)
            case ImportKind.LEADS:  # --- #316 leads
                return LeadImporter(self.leads)
            case _:  # pragma: no cover - the master-data kinds have their own importers
                raise ValueError(f"{kind.value} is not an open-balance kind")
