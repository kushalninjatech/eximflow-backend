"""The export declaration proposed from the filed shipping bill's document (#648, ADR 0720; CUS-04).

Suggest mode: nothing is written, audited or emitted, and no model is called. Document reading
(or the person typing the fields, the manual twin) has already stored the document's fields; this
maps them to the origin pack's export declaration, previews the pack's own validation on it, and
lists the differences from the shipment's invoice side with #647's rules. The person records the
declaration through the normal routes (`POST` / `PATCH /customs-declarations`).

The document's values are data: they never pick the shipment, declaration or tenant (those come
from the document row, under RLS and the entity scope).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from pydantic import BaseModel, ValidationError

from app.core import copy
from app.core.constants import TradeDirection
from app.core.copy.declaration_proposal import DECLARATION_PROPOSAL
from app.core.customs_constants import CustomsDeclarationStatus
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.tenancy import TenantContext
from app.models.customs import CustomsDeclaration, CustomsDeclarationLine
from app.models.document import Document, DocumentField
from app.packs.base import CountryPack
from app.packs.customs import (
    DeclarationInput,
    IssueSeverity,
    LineInput,
    schema_for,
    validate_declaration,
)
from app.packs.in_.gstr1 import IN_GSTR1
from app.packs.registry import declarations_of, get_pack
from app.repositories.customs import (
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
    CustomsLookupRepository,
    ShipmentFacts,
)
from app.repositories.document import (
    DocumentFieldRepository,
    DocumentRepository,
    FieldEvidenceRepository,
)
from app.repositories.extraction import ExtractionRunRepository
from app.repositories.tax_return import TaxReturnLineRepository, TaxReturnRepository
from app.rules.customs_checklist import CORE_RULES, Finding, Line, Value, compare
from app.rules.declaration_proposal import (
    GstLine,
    MappedDeclaration,
    StoredField,
    gst_amount_differences,
    gst_invoice_number,
    gst_lines_of,
    propose,
    refund_match_fields,
)
from app.schemas.customs import DeclarationCreate, DeclarationUpdate
from app.schemas.declaration_proposal import (
    DeclarationProposalIssue,
    DeclarationProposalMismatch,
    DeclarationProposalRead,
    DeclarationProposalSource,
)
from app.services.customs_our_records import OurRecords
from app.services.tax_returns.service import resolve_exporter_gstin
from app.validators.arithmetic import round_money

EXPORT_DECL: Final = "EXPORT_DECL"
# The keys of #647's rules a shipping bill is compared on (plus its item lines).
SB_KEYS: Final = frozenset(
    {
        "invoice.number",
        "invoice.date",
        "invoice.currency",
        "customs.value",
        "goods.hs_code",
        "goods.packages_count",
        "goods.net_weight_kg",
    }
)
SB_RULES: Final = tuple(r for r in CORE_RULES if r.key in SB_KEYS)
_GENERIC: Final = (
    "number",
    "declaration_date",
    "customs_office",
    "value_basis",
    "currency",
    "value",
    "exchange_rate",
    "base_value",
)
_LINE_VALUES: Final = ("description", "tariff_code", "quantity", "quantity_unit", "value")
_DIFFERENCES: Final = ("blocking", "check")


class DeclarationProposalService:
    def __init__(
        self,
        ctx: TenantContext,
        documents: DocumentRepository,
        fields: DocumentFieldRepository,
        evidence: FieldEvidenceRepository,
        runs: ExtractionRunRepository,
        lookup: CustomsLookupRepository,
        declarations: CustomsDeclarationRepository,
        lines: CustomsDeclarationLineRepository,
        ours: OurRecords,
        gst_lines: TaxReturnLineRepository,
        tax_returns: TaxReturnRepository,
    ) -> None:
        self._ctx = ctx
        self._documents = documents
        self._fields = fields
        self._evidence = evidence
        self._runs = runs
        self._lookup = lookup
        self._declarations = declarations
        self._lines = lines
        self._ours = ours
        self._gst_lines = gst_lines
        self._tax_returns = tax_returns

    async def propose(self, document_id: uuid.UUID) -> DeclarationProposalRead:
        document = await self._document(document_id)
        assert document.shipment_id is not None
        shipment = await self._lookup.shipment(document.shipment_id)
        if shipment is None:
            raise NotFoundError(copy.DOCUMENTS["not_found"])
        country = shipment.origin_country or (
            await self._lookup.tenant_country(self._ctx.tenant_id) or "_global"
        )
        pack = get_pack(country)
        types = declarations_of(pack, TradeDirection.EXPORT)
        if shipment.trade_direction != TradeDirection.EXPORT.value or not types:
            raise UnprocessableError(
                DECLARATION_PROPOSAL["no_export_declaration_type"],
                details={"code": "no_export_declaration_type", "country": country},
            )
        dtype = types[0]
        mapped = propose(country, schema_for(dtype), await self._stored(document.id))
        base_currency = await self._base_currency(pack, country)
        existing = await self._existing(shipment, country, dtype.code)
        issues: list[DeclarationProposalIssue] = []
        proposed = _payload(mapped)
        create: DeclarationCreate | None = None
        update: DeclarationUpdate | None = None
        if existing is None:
            # No `country`: the create defaults to the shipment's origin, as here.
            body: dict[str, Any] = {"shipment_id": shipment.id, "type_code": dtype.code, **proposed}
            create = _valid(DeclarationCreate, body, issues)
            preview = create.model_dump(include={*_GENERIC, "data"})
            preview_lines = [ln.model_dump() for ln in create.lines]
        else:
            stored_lines = (await self._lines.for_declarations([existing.id]))[existing.id]
            diff = _differences(existing, stored_lines, proposed)
            update = _valid(DeclarationUpdate, diff, issues)
            sent = update.model_dump(exclude_unset=True)
            preview = {f: getattr(existing, f) for f in _GENERIC}
            preview.update({k: v for k, v in sent.items() if k in _GENERIC})
            preview["data"] = {**existing.data, **sent.get("data", {})}
            preview_lines = (
                sent["lines"] if "lines" in sent else [_stored_line(ln) for ln in stored_lines]
            )
        preview["value_basis"] = preview.get("value_basis") or schema_for(dtype).value_basis
        issues += self._pack_issues(pack, dtype, base_currency, preview, preview_lines)
        mismatches, notes = await self._mismatches(shipment, country, mapped)
        return DeclarationProposalRead(
            document_id=document.id,
            shipment_id=shipment.id,
            country=country,
            type_code=dtype.code,
            action="create" if existing is None else "update",
            existing_declaration_id=existing.id if existing is not None else None,
            existing_version=existing.version if existing is not None else None,
            create=create,
            update=update,
            sources=[_source(s) for s in mapped.sources],
            not_read=list(mapped.not_read),
            issues=issues,
            mismatches=mismatches,
            notes=notes,
        )

    # ---------------------------------------------------------------- loading

    async def _document(self, document_id: uuid.UUID) -> Document:
        document = await self._documents.get_doc(document_id)
        if document is None or document.archived_at is not None or not document.is_current:
            raise NotFoundError(
                copy.DOCUMENTS["not_found"], context={"document_id": str(document_id)}
            )
        if document.document_type_code != EXPORT_DECL:
            raise UnprocessableError(
                DECLARATION_PROPOSAL["document_not_export_declaration"],
                details={
                    "code": "document_not_export_declaration",
                    "document_type_code": document.document_type_code,
                },
            )
        if document.shipment_id is None:
            raise UnprocessableError(
                DECLARATION_PROPOSAL["document_without_shipment"],
                details={"code": "document_without_shipment"},
            )
        active = await self._runs.active_for_document(document.id)
        if active is not None:
            raise ConflictError(
                DECLARATION_PROPOSAL["document_reading"],
                details={"code": "document_reading", "status": active.status},
            )
        return document

    async def _stored(self, document_id: uuid.UUID) -> list[StoredField]:
        rows = await self._fields.for_document(document_id)
        evidence = await self._evidence.for_fields([f.id for f in rows])
        return [_stored_field(f, evidence.get(f.id, [])) for f in rows]

    async def _base_currency(self, pack: CountryPack, country: str) -> str:
        if pack.country == country:
            return pack.default_currency
        return await self._lookup.country_currency(country) or pack.default_currency

    async def _existing(
        self, shipment: ShipmentFacts, country: str, type_code: str
    ) -> CustomsDeclaration | None:
        """The oldest live (not cancelled) declaration of this type on the shipment."""
        return next(
            (
                d
                for d in await self._declarations.for_shipment(shipment.id)
                if d.type_code == type_code
                and d.country == country
                and d.status != CustomsDeclarationStatus.CANCELLED.value
            ),
            None,
        )

    # ---------------------------------------------------------------- preview

    @staticmethod
    def _pack_issues(
        pack: CountryPack,
        dtype: Any,
        base_currency: str,
        values: Mapping[str, Any],
        lines: Sequence[Mapping[str, Any]],
    ) -> list[DeclarationProposalIssue]:
        """The pack's own validation, as `CustomsDeclarationService` runs it before a write
        (`validate_declaration` is pure); nothing is written."""
        computed = _computed(dict(values), base_currency)
        d = DeclarationInput(
            direction=TradeDirection.EXPORT,
            number=computed.get("number"),
            declaration_date=computed.get("declaration_date"),
            customs_office=computed.get("customs_office"),
            value_basis=computed.get("value_basis"),
            currency=computed.get("currency"),
            value=computed.get("value"),
            exchange_rate=computed.get("exchange_rate"),
            base_value=computed.get("base_value"),
            base_currency=base_currency,
            data=dict(values.get("data") or {}),
            lines=tuple(
                LineInput(
                    line_no=ln.get("line_no") or n,
                    description=ln.get("description") or "",
                    tariff_code=ln.get("tariff_code"),
                    quantity=ln.get("quantity"),
                    quantity_unit=ln.get("quantity_unit"),
                    value=ln.get("value"),
                    data=dict(ln.get("data") or {}),
                )
                for n, ln in enumerate(lines, start=1)
            ),
        )
        found, _, _ = validate_declaration(pack, dtype, d)
        return [
            DeclarationProposalIssue(
                path=i.field,
                code=i.code,
                message=i.message,
                severity="error" if i.severity is IssueSeverity.ERROR else "warning",
            )
            for i in found
        ]

    # ---------------------------------------------------------------- mismatches

    async def _mismatches(
        self, shipment: ShipmentFacts, country: str, mapped: MappedDeclaration
    ) -> tuple[list[DeclarationProposalMismatch], list[str]]:
        """The document against the invoice side, with #647's rules and comparison. For a
        shipping bill on payment of IGST, SB005's invoice number is compared with the GST invoice
        filed in GSTR-1 (the uploaded Table 6A line of this shipping bill) when there is one, and
        the IGST amount and taxable value are checked against it too (#955)."""
        ours, our_lines = await self._ours.values(shipment, SB_RULES, country)
        refund = refund_match_fields(country, mapped.data)
        notes: list[str] = []
        every = await self._gst_side(shipment, mapped) if refund else []
        gst = [ln for ln in every if ln.tax_paid]
        unpaid = [ln for ln in every if not ln.tax_paid]
        if refund:
            if gst:
                sb_number = mapped.extra.get("invoice.number")
                number = gst_invoice_number(
                    str(_field_data(sb_number)) if sb_number is not None else None, gst
                )
                if number is not None:
                    ours["invoice.number"] = Value(number, source="GSTR1")
            elif not every:
                notes.append(DECLARATION_PROPOSAL["no_gstr1_line"])
        found = compare(_sb_values(mapped), _sb_lines(mapped), ours, our_lines, SB_RULES)
        out = [
            DeclarationProposalMismatch(
                field_key=f.field_key,
                label=_label(f),
                row_ref=f.row_ref,
                result=f.result,  # filtered to blocking / check
                rule=f.rule,
                declaration_value=f.checklist_value,
                invoice_value=f.our_value,
                invoice_source=f.our_source,
                blocks_igst_refund=f.field_key in refund,
            )
            for f in found
            if f.result in _DIFFERENCES
        ]
        if unpaid:
            out.append(
                DeclarationProposalMismatch(
                    field_key="customs.export_tax_basis",
                    label=DECLARATION_PROPOSAL["gstr1_without_payment"],
                    row_ref=None,
                    result="blocking",
                    rule="gstr1_without_payment",
                    declaration_value=DECLARATION_PROPOSAL["gstr1_on_payment"],
                    invoice_value=DECLARATION_PROPOSAL["gstr1_filed_without_payment"],
                    invoice_source="GSTR1",
                    blocks_igst_refund=True,
                )
            )
        if gst:
            igst = _number(mapped.data.get("igst_amount"))
            taxable = _number(mapped.header.get("base_value"))
            keys = {
                "igst_amount": ("customs.export_tax_amount", "gstr1_igst_amount"),
                "taxable_value": ("customs.taxable_value", "gstr1_taxable_value"),
            }
            for diff in gst_amount_differences(igst, taxable, gst):
                key, label = keys[diff.kind]
                out.append(
                    DeclarationProposalMismatch(
                        field_key=key,
                        label=DECLARATION_PROPOSAL[label],
                        row_ref=None,
                        result="check",
                        rule="gstr1_amount",
                        declaration_value=f"{diff.shipping_bill:.2f}",
                        invoice_value=f"{diff.gstr1:.2f}",
                        invoice_source="GSTR1",
                        blocks_igst_refund=False,
                    )
                )
        return out, notes

    async def _gst_side(self, shipment: ShipmentFacts, mapped: MappedDeclaration) -> list[GstLine]:
        """The GSTR-1 Table 6A lines uploaded for this shipping bill (number, date and port) of
        its exporter's GSTIN, resolved as the IGST pre-check does (#919): the declared one, the
        branch its invoice bills from, the entity's only one, else pooled across GSTINs. Never
        another registration's lines."""
        number = mapped.header.get("number")
        declared_on = mapped.header.get("declaration_date")
        office = mapped.header.get("customs_office")
        if shipment.entity_id is None or not isinstance(number, str):
            return []
        rows = await self._gst_lines.for_declaration(
            entity_id=shipment.entity_id,
            kind_code=IN_GSTR1.code,
            number=number,
            declared_on=declared_on if isinstance(declared_on, date) else None,
            port_code=office if isinstance(office, str) else None,
        )
        if not rows:
            return []
        declared = mapped.data.get("gstin")
        gstin, _ = resolve_exporter_gstin(
            declared if isinstance(declared, str) else None,
            await self._tax_returns.bill_from_location(shipment.id),
            await self._tax_returns.entity_registrations(shipment.entity_id, IN_GSTR1.tax_id_type),
        )
        return gst_lines_of(
            [
                GstLine(
                    ln.invoice_number,
                    ln.taxable_value,
                    ln.tax_amount,
                    tax_id,
                    ln.upload_id,
                    ln.tax_paid,
                )
                for ln, tax_id in rows
            ],
            gstin,
        )


# ---------------------------------------------------------------- helpers


def _source(source: Any) -> DeclarationProposalSource:
    return DeclarationProposalSource(
        **{k: getattr(source, k) for k in DeclarationProposalSource.model_fields}
    )


def _stored_field(f: DocumentField, evidence: Sequence[Any]) -> StoredField:
    first = evidence[0] if evidence else None
    return StoredField(
        id=f.id,
        field_key=f.field_key,
        row_index=f.row_index,
        value_text=f.value_text,
        normalized=f.normalized,
        status=f.status,
        quote=first.quote if first is not None else None,
        page=first.page_number if first is not None else None,
    )


def _payload(mapped: MappedDeclaration) -> dict[str, Any]:
    """The proposal as a declaration body: generic fields, `data` and `lines` (only values read)."""
    out: dict[str, Any] = dict(mapped.header)
    out["data"] = dict(mapped.data)
    out["lines"] = [
        {"line_no": ln.line_no, **ln.values, "data": dict(ln.data)} for ln in mapped.lines
    ]
    return out


def _stored_line(row: CustomsDeclarationLine) -> dict[str, Any]:
    return {
        "line_no": row.line_no,
        "description": row.description,
        "tariff_code": row.tariff_code,
        "quantity": row.quantity,
        "quantity_unit": row.quantity_unit,
        "value": row.value,
        "product_id": row.product_id,
        "data": dict(row.data),
    }


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None or isinstance(value, date):
        return None
    if isinstance(value, Decimal | int):
        return Decimal(value)
    if isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            return None
        return number if number.is_finite() else None
    return None


def _same(a: object, b: object) -> bool:
    x, y = _number(a), _number(b)
    if x is not None and y is not None:
        return x == y
    return a == b


def _differences(
    existing: CustomsDeclaration,
    stored_lines: Sequence[CustomsDeclarationLine],
    proposed: Mapping[str, Any],
) -> dict[str, Any]:
    """Only what the document says differently from the stored declaration. `data` merges, so
    only its differing keys go; `lines` replace all lines, so they go whole when any differs,
    keeping what the document doesn't hold (other line fields, product links) from the stored
    line of the same number."""
    out: dict[str, Any] = {}
    for f in _GENERIC:
        if f in proposed and not _same(proposed[f], getattr(existing, f)):
            out[f] = proposed[f]
    data = {k: v for k, v in proposed["data"].items() if not _same(v, existing.data.get(k))}
    if data:
        out["data"] = data
    lines: list[dict[str, Any]] = proposed["lines"]
    if lines:
        stored = {ln.line_no: _stored_line(ln) for ln in stored_lines}
        changed = len(lines) != len(stored_lines) or any(
            _line_differs(ln, stored.get(ln["line_no"])) for ln in lines
        )
        if changed:
            out["lines"] = [_merged_line(ln, stored.get(ln["line_no"])) for ln in lines]
    return out


def _line_differs(line: Mapping[str, Any], stored: Mapping[str, Any] | None) -> bool:
    if stored is None:
        return True
    if any(k in line and not _same(line[k], stored[k]) for k in _LINE_VALUES):
        return True
    return any(not _same(v, stored["data"].get(k)) for k, v in line["data"].items())


def _merged_line(line: Mapping[str, Any], stored: Mapping[str, Any] | None) -> dict[str, Any]:
    if stored is None:
        return dict(line)
    out = {k: v for k, v in stored.items() if v is not None and k != "data"}
    out.update({k: v for k, v in line.items() if k != "data"})
    if ("quantity" in line) != ("quantity_unit" in line):  # never split a quantity from its unit
        out.pop("quantity", None)
        out.pop("quantity_unit", None)
    out["data"] = {**stored["data"], **line["data"]}
    return out


def _valid[M: BaseModel](
    model: type[M], body: dict[str, Any], issues: list[DeclarationProposalIssue]
) -> M:
    """`body` as the declaration form takes it. A value the form refuses (too long, negative, a
    rate with too many decimals) is left out and listed as an error, never guessed; an item
    without a description is left out."""
    for _ in range(100):
        try:
            return model.model_validate(body)
        except ValidationError as exc:
            if not _drop(body, exc, issues):
                raise
    raise AssertionError("unreachable")  # pragma: no cover


def _drop(
    body: dict[str, Any], exc: ValidationError, issues: list[DeclarationProposalIssue]
) -> bool:
    changed = False
    lines: list[dict[str, Any]] = body.get("lines") or []
    gone: set[int] = set()
    for err in exc.errors():
        loc = tuple(err["loc"])
        if not loc:
            continue
        if loc[0] == "lines" and len(loc) >= 2 and isinstance(loc[1], int) and loc[1] < len(lines):
            index = loc[1]
            line = lines[index]
            n = line.get("line_no") or index + 1
            key = str(loc[2]) if len(loc) >= 3 else None
            if key == "description":
                gone.add(index)
                issues.append(
                    DeclarationProposalIssue(
                        path=f"lines.{n}.description",
                        code="line_without_description",
                        message=DECLARATION_PROPOSAL["line_without_description"].format(n=n),
                        severity="error",
                    )
                )
                changed = True
                continue
            if key == "data" and len(loc) >= 4:
                changed |= line.get("data", {}).pop(str(loc[3]), None) is not None
                path = f"lines.{n}.data.{loc[3]}"
            elif key in (None, "quantity", "quantity_unit"):
                had = "quantity" in line or "quantity_unit" in line
                line.pop("quantity", None)
                line.pop("quantity_unit", None)
                changed |= had
                path = f"lines.{n}.quantity"
            else:
                changed |= line.pop(key, None) is not None
                path = f"lines.{n}.{key}"
        elif loc[0] == "data" and len(loc) >= 2:
            changed |= body.get("data", {}).pop(str(loc[1]), None) is not None
            path = f"data.{loc[1]}"
        else:
            changed |= body.pop(str(loc[0]), None) is not None
            path = str(loc[0])
        issues.append(
            DeclarationProposalIssue(
                path=path,
                code="value_unusable",
                message=DECLARATION_PROPOSAL["value_unusable"],
                severity="error",
            )
        )
    if gone:
        body["lines"] = [ln for i, ln in enumerate(lines) if i not in gone]
    return changed


def _computed(values: dict[str, Any], base_currency: str) -> dict[str, Any]:
    """As `CustomsDeclarationService` fills them before validating: the value in the customs
    currency follows from value x rate when not given."""
    value, rate = values.get("value"), values.get("exchange_rate")
    if value is not None and values.get("currency") == base_currency:
        values["exchange_rate"] = rate or Decimal(1)
        values["base_value"] = values.get("base_value") or value
    elif value is not None and rate is not None and values.get("base_value") is None:
        values["base_value"] = round_money(value * rate, base_currency)
    return values


def _field_data(f: StoredField) -> Any:
    """A stored field as comparison data: the normalised form where it is one, else the text."""
    norm = f.normalized
    if isinstance(norm, dict):
        inner = norm.get("amount", norm.get("value"))
        number = _number(inner) if inner is not None else None
        return number if number is not None else (f.value_text or None)
    if isinstance(norm, bool | int | str):
        return norm
    if isinstance(norm, float):
        return _number(str(norm))
    if isinstance(norm, list):
        return [str(v) for v in norm]
    return f.value_text or None


def _sb_values(mapped: MappedDeclaration) -> dict[str, Value]:
    out: dict[str, Value] = {}
    for key, f in mapped.extra.items():
        if key in SB_KEYS:
            data = _field_data(f)
            if data is not None:
                out[key] = Value(data, field_id=f.id)
    sources = {s.path: s for s in mapped.sources}
    for key, path in (("invoice.currency", "currency"), ("customs.value", "value")):
        value = mapped.header.get(path)
        if value is not None:
            out[key] = Value(
                value,  # type: ignore[arg-type]  # str (currency) or Decimal (value)
                field_id=sources[path].document_field_id,
            )
    return out


def _sb_lines(mapped: MappedDeclaration) -> list[Line]:
    out: list[Line] = []
    for ln in mapped.lines:
        qty = ln.values.get("quantity")
        amount = ln.values.get("value")
        description = ln.values.get("description")
        hs = ln.values.get("tariff_code")
        out.append(
            Line(
                ref=f"row:{ln.row_index}",
                hs=str(hs) if hs is not None else None,
                description=str(description) if description is not None else None,
                quantity=qty if isinstance(qty, Decimal) else None,
                # As printed (950 KGS), compared by its unit code.
                unit=ln.unit_text if isinstance(qty, Decimal) else None,
                amount=amount if isinstance(amount, Decimal) else None,
            )
        )
    return out


def _label(f: Finding) -> str:
    fields = copy.CUSTOMS_CHECK_FIELDS
    label = fields.get(f.field_key) or copy.FIELD_LABELS.get(f.field_key) or f.field_key
    ref = f.row_ref or ""
    kind, _, number = ref.partition(":")
    if not number.isdigit():
        return label
    if kind == "row":
        return DECLARATION_PROPOSAL["declaration_row"].format(n=int(number) + 1)
    if f.field_key == "line":
        return copy.CUSTOMS["line_item"].format(n=number)
    return copy.CUSTOMS["line_item_field"].format(n=number, field=label)
