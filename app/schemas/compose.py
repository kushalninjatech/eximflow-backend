"""Document drafting API schemas: templates and generated documents (ADR 0052, 0053)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.approval_constants import ApprovalStatus
from app.core.compose_constants import ComposeDocType, ExportFormat, GeneratedStatus
from app.core.rules_constants import Severity
from app.schemas.common import StrictModel
from app.schemas.pagination import Page
from app.schemas.template_layout import TemplateLayout

Variant = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")
]
Locale = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[a-z]{2}(-[A-Z]{2})?$")]
TemplateSource = Annotated[str, StringConstraints(min_length=1, max_length=200_000)]
LetterheadLine = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
TemplateName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]

# ---------------------------------------------------------------- templates


class DocumentTemplateCreate(StrictModel):
    document_type_code: ComposeDocType
    variant: Variant = "standard"
    locale: Locale = "en"
    name: TemplateName
    description: Annotated[str, Field(max_length=2000)] | None = None
    # Exactly one of `source` and `layout` (#333): a layout writes the source itself.
    source: TemplateSource | None = None
    layout: TemplateLayout | None = None
    letterhead_lines: Annotated[list[LetterheadLine], Field(max_length=8)] = Field(
        default_factory=list
    )
    logo_document_id: uuid.UUID | None = None
    is_default: bool = False
    is_active: bool = True


class DocumentTemplateUpdate(StrictModel):
    name: TemplateName | None = None
    description: Annotated[str, Field(max_length=2000)] | None = None
    source: TemplateSource | None = None
    layout: TemplateLayout | None = None  # --- #333 (null: keep the source, drop the layout)
    letterhead_lines: Annotated[list[LetterheadLine], Field(max_length=8)] | None = None
    logo_document_id: uuid.UUID | None = None
    is_default: bool | None = None
    is_active: bool | None = None


class DocumentTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_type_code: ComposeDocType
    variant: str
    locale: str
    name: str
    description: str | None
    source: str
    letterhead_lines: list[str]
    logo_document_id: uuid.UUID | None
    is_default: bool
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None
    # --- #333 layouts
    layout: TemplateLayout | None = None
    layout_version: int | None = None
    source_generated: bool = False


class BuiltinTemplateRead(BaseModel):
    """A default template shipped with EximFlow; copy it to make your own."""

    document_type_code: ComposeDocType
    variant: str
    locale: str
    name: str
    ref: str
    source: str
    # Languages the built-in prints in (label catalogs, ADR 0124); `locale` is the default.
    languages: list[str] = Field(default_factory=lambda: ["en"])
    # --- #679 pack documents: the countries whose companies are offered the type (None: every
    # country), so the frontend can hide it elsewhere (ADR 0710).
    countries: list[str] | None = None


class DocumentTemplatePage(Page[DocumentTemplateRead]):
    pass


# ---------------------------------------------------------------- generation


# --- #324 labels (ADR 0360): options of a LABELS generation; every other type refuses them.
class LabelOptions(StrictModel):
    per: Literal["package", "pallet"] = Field(
        "package", description="One label per package, or one per pallet (`pallet_no`)."
    )
    labels_per_page: Literal[1, 2, 4, 6, 8] = Field(
        4, description="Labels on an A4 sheet; ignored for `100x150mm` (one label per page)."
    )
    page_size: Literal["A4", "100x150mm"] = Field(
        "A4", description="A sheet of labels, or one 100 x 150 mm page per label (thermal)."
    )
    package_range: str | None = Field(
        None,
        description=(
            "Only these package numbers, e.g. `1-20` or `1-20,25,30-35`; all of them must be on"
            " the packing list, else `package_range_invalid` (as for text over 200 characters)."
            " An empty string means all packages."
        ),
    )


# --- end #324


class GenerateRequest(StrictModel):
    type: ComposeDocType
    shipment_id: uuid.UUID | None = None
    sales_order_id: uuid.UUID | None = None
    # A quotation (type QUOTATION) or a supplier purchase order (type SUPPLIER_PO), ADR 0089.
    quotation_id: uuid.UUID | None = None
    purchase_order_id: uuid.UUID | None = None
    # A certificate of analysis is drafted from a completed quality check (ADR 0135).
    inspection_id: uuid.UUID | None = None
    # --- #291 the letter to the bank is drafted from a realisation request
    realisation_request_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None
    # The document date; today (UTC) when omitted.
    doc_date: date | None = None
    # Ask the AI to pick the template variant and quote LC 45A (needs Document drafting's AI
    # turned on, ADR 0080; ignored otherwise).
    ai_assist: bool = False
    # The language to print in (ADR 0124): a workspace template of that language, else the
    # built-in with that language's labels. Default: the buyer's language when the workspace has
    # a template or labels for it, else the workspace's, else English.
    language: Locale | None = None
    # --- #324 labels: only valid for type LABELS (422 options_not_supported otherwise).
    options: LabelOptions | None = None
    # --- #680 what a pack letter is for (AD_LETTER: bill_submission, irm_realisation,
    # edpms_closure); 422 purpose_required / purpose_unknown / purpose_not_supported otherwise.
    purpose: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")] | None = Field(
        None,
        description=(
            "What a pack letter is for: `AD_LETTER` takes `bill_submission`, `irm_realisation` or"
            " `edpms_closure`; every other type refuses it (`purpose_not_supported`)."
        ),
    )
    # --- end #680

    @model_validator(mode="after")
    def _one_subject(self) -> Self:
        given = [
            s
            for s in (
                self.shipment_id,
                self.sales_order_id,
                self.quotation_id,
                self.purchase_order_id,
                self.inspection_id,
                self.realisation_request_id,  # --- #291
            )
            if s is not None
        ]
        if len(given) != 1:
            raise ValueError(
                "Give exactly one of shipment_id, sales_order_id, quotation_id, "
                "purchase_order_id, inspection_id or realisation_request_id."
            )
        return self


class FindingSummary(BaseModel):
    rule_key: str
    rule_name: str
    field_key: str
    severity: Severity
    subject_source: str | None
    explanation: str
    suggested_fix: str | None


class GeneratedDocumentMeta(BaseModel):
    """--- #311 Which buyer variant a document applied (ADR 0358); empty when none."""

    buyer_variant_id: uuid.UUID | None = None
    buyer_variant_version: int | None = None
    notes: list[str] = Field(default_factory=list)


class GeneratedDocumentRead(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    lineage_id: uuid.UUID
    document_version: int
    document_type_code: ComposeDocType
    document_type_name: str
    shipment_id: uuid.UUID | None
    sales_order_id: uuid.UUID | None
    quotation_id: uuid.UUID | None = None
    purchase_order_id: uuid.UUID | None = None
    inspection_id: uuid.UUID | None = None
    realisation_request_id: uuid.UUID | None = None  # --- #291
    doc_number: str
    doc_date: date
    status: GeneratedStatus
    template_id: uuid.UUID | None
    template_ref: str
    variant: str
    locale: str
    mime_type: str
    filename: str
    context_sha256: str
    check_run_id: uuid.UUID | None
    blocking_count: int
    findings: list[FindingSummary]
    approval_id: uuid.UUID | None
    approval_status: ApprovalStatus | None
    ai_run_id: uuid.UUID | None
    ai_explanation: str | None
    issued_at: datetime | None
    created_at: datetime
    # --- #649 out-of-date documents (ADR 0711): the data it was built from changed since.
    out_of_date: bool = False
    changed_fields: list[str] = []
    staleness_checked_at: datetime | None = None
    # --- end #649
    # --- #681 reissue: the data editor's ETag counter, the `If-Match` of a reissue.
    version: int = 1
    # --- end #681 reissue

    meta: GeneratedDocumentMeta = Field(default_factory=GeneratedDocumentMeta)  # --- #311


class GeneratedDocumentPage(Page[GeneratedDocumentRead]):
    pass


class GeneratedExport(BaseModel):
    """An office export (DOCX/XLSX); the endpoint streams `data` as a download."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    format: ExportFormat
    filename: str
    media_type: str
    data: bytes


class TemplatePreviewRequest(StrictModel):
    """Render a template source against synthetic data, without saving anything."""

    document_type_code: ComposeDocType
    source: TemplateSource | None = None
    layout: TemplateLayout | None = None  # --- #333 (instead of `source`)
    letterhead_lines: Annotated[list[LetterheadLine], Field(max_length=8)] = Field(
        default_factory=list
    )
    # The language whose labels `t.*` print (ADR 0124).
    locale: Locale = "en"


def finding_summaries(rows: list[dict[str, Any]]) -> list[FindingSummary]:
    return [FindingSummary.model_validate(r) for r in rows]


# --- #681 reissue (ADR 0711)
class ReissueRequest(StrictModel):
    """Optional body of a reissue: the date to print (today when left out)."""

    doc_date: date | None = None


class ReissueRead(BaseModel):
    """The new version and the old version's override paths, which master data replaced."""

    generated_document: GeneratedDocumentRead
    dropped_overrides: list[str] = []


# --- end #681 reissue
