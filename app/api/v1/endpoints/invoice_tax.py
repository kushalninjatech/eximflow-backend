"""Invoice tax treatments and e-invoice references — thin (ADR 0281).

`GET /invoices/{id}/tax-treatments` lists the seller pack's treatments for the invoice and the
default (`finance:read`); `PUT /invoices/{id}/e-invoice` records a reference the tenant obtained
elsewhere (`finance:write`, `If-Match`). Choosing a treatment is `PATCH /invoices/{id}`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import get_invoice_tax_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.invoice_tax import EInvoiceRecord, InvoiceTaxTreatments
from app.schemas.payments import InvoiceDetail
from app.services.invoice_tax.service import InvoiceTaxService

IfMatch = Annotated[str | None, Header()]

router = APIRouter(prefix="/invoices", tags=["payments"])


@router.get(
    "/{invoice_id}/tax-treatments",
    response_model=InvoiceTaxTreatments,
    dependencies=[Depends(require(Permission.FINANCE_READ))],
    openapi_extra=screens("INV-02"),
)
async def list_invoice_tax_treatments(
    invoice_id: uuid.UUID,
    service: InvoiceTaxService = Depends(get_invoice_tax_service),
) -> InvoiceTaxTreatments:
    """The tax treatments the seller's country pack states for this invoice, and the default."""
    return await service.treatments(invoice_id)


@router.put(
    "/{invoice_id}/e-invoice",
    response_model=InvoiceDetail,
    dependencies=[Depends(require(Permission.FINANCE_WRITE))],
    openapi_extra=screens("INV-02"),
)
async def put_invoice_e_invoice(
    invoice_id: uuid.UUID,
    body: EInvoiceRecord,
    response: Response,
    if_match: IfMatch = None,
    service: InvoiceTaxService = Depends(get_invoice_tax_service),
) -> InvoiceDetail:
    """Record the e-invoice reference obtained from the scheme's portal or provider (drafts and
    open invoices). EximFlow records it; it never issues or clears an e-invoice."""
    result = await service.record_e_invoice(
        invoice_id, body, expected_version=parse_if_match(if_match)
    )
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1070
