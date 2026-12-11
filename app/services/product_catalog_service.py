"""A product's classifications per country, unit conversions and packings (ADR 0082).

Every write is on the product record: it is refused while the product is archived (409
`subject_archived`, ADR 0074), audited on the product (`subject_type=product`) with field-level
changes, and emits a `product.*` event. Order of answers: role (403, router), the product in this
workspace (404), archived (409), then the version (412/428).

`plan_packing` is the seam the packing-list builder (C2) calls: how a quantity of a product packs
in one of its packings.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, NoReturn

from app.core import clock, copy
from app.core.constants import AuditAction, TradeDirection
from app.core.diff import changes_between
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    PreconditionFailedError,
    PreconditionRequiredError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.master_list import MasterListEntry
from app.models.product import Product
from app.models.product_catalog import ProductClassification, ProductPacking, ProductUnit
from app.models.reference import TariffLine, Unit
from app.packs.registry import get_pack
from app.packs.tariff import PolicyBasis
from app.packs.tariff_registry import tariff_data
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.product import ProductRepository
from app.repositories.product_catalog import (
    CatalogReferenceRepository,
    ProductClassificationRepository,
    ProductPackingRepository,
    ProductUnitRepository,
)
from app.schemas.product_catalog import (
    ClassificationRead,
    ClassificationWrite,
    ContainerFillRead,
    ExportPolicyRead,
    IncentiveRateRead,
    IssueRead,
    PackingCreate,
    PackingPlanRead,
    PackingRead,
    PackingUpdate,
    ProductUnitsRead,
    ProductUnitsWrite,
    TariffCodeRead,
    UnitConversionRead,
)
from app.schemas.reference import TariffLineRead
from app.services.custom_package_types import CustomPackageRow, packing_defaults, pick_entries
from app.services.packing_math import (
    PackingError,
    PackingSpec,
    plan_packing,
    resolve_weights,
    volume_cbm,
)
from app.services.product_units import (
    UnitConverter,
    UnitFacts,
    check_conversions,
    chosen_custom_units,
    fixed_ratio,
    with_custom_units,
)
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable
from app.services.subject_access import ensure_not_archived
from app.validators.hs import format_hs_code
from app.validators.iso import validate_country

SUBJECT = "product"
DEFAULT_WEIGHT_UNIT = "KGM"
DEFAULT_DIMENSION_UNIT = "CMT"


@dataclass(frozen=True)
class CatalogRepositories:
    classifications: ProductClassificationRepository
    units: ProductUnitRepository
    packings: ProductPackingRepository
    reference: CatalogReferenceRepository


def unit_facts(units: Sequence[Unit]) -> dict[str, UnitFacts]:
    return {u.code: UnitFacts(u.code, u.kind, u.factor_to_base) for u in units}


def converter_for(
    product: Product, rows: Sequence[ProductUnit], facts: Mapping[str, UnitFacts]
) -> UnitConverter:
    return UnitConverter(product.unit, {r.unit: r.factor for r in rows}, facts)


def _country(raw: str) -> str:
    result = validate_country(raw)
    if not result.ok or result.value is None:
        raise UnprocessableError(
            result.message or "Use an ISO country code.", details={"code": "country_invalid"}
        )
    return result.value


class ProductCatalogService:
    def __init__(
        self,
        ctx: TenantContext,
        products: ProductRepository,
        repos: CatalogRepositories,
        audit: AuditRepository,
        events: EventRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._products = products
        self._r = repos
        self._audit = audit
        self._events = events
        self._permissions = permissions

    # ---------------------------------------------------------------- shared

    async def _product(
        self, product_id: uuid.UUID, *, lock: bool = False, write: bool = False
    ) -> Product:
        product = await (
            self._products.get_for_update(product_id) if lock else self._products.get(product_id)
        )
        if product is None:
            raise NotFoundError(
                copy.PRODUCT_CATALOG["product_not_found"], context={"product_id": str(product_id)}
            )
        if write:
            ensure_not_archived(product.archived_at)
        return product

    async def _record(
        self,
        product: Product,
        *,
        summary: str,
        changes: dict[str, Any],
        event: str,
        payload: dict[str, Any],
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=product.id,
            summary=summary,
            changes=changes,
        )
        await self._events.append(
            self._ctx, type=event, subject_type=SUBJECT, subject_id=product.id, payload=payload
        )

    # ---------------------------------------------------------------- classifications

    async def list_classifications(
        self, product_id: uuid.UUID, *, on: date | None = None
    ) -> builtins.list[ClassificationRead]:
        product = await self._product(product_id)
        rows = await self._r.classifications.for_product(product_id)
        return [await self._classification_read(product, row, on) for row in rows]

    async def get_classification(
        self, product_id: uuid.UUID, country: str, *, on: date | None = None
    ) -> ClassificationRead:
        product = await self._product(product_id)
        code = _country(country)
        row = await self._r.classifications.get_for_country(product_id, code)
        if row is None:
            raise NotFoundError(
                copy.PRODUCT_CATALOG["classification_not_found"].format(country=code)
            )
        return await self._classification_read(product, row, on)

    async def put_classification(
        self,
        product_id: uuid.UUID,
        country: str,
        data: ClassificationWrite,
        *,
        expected_version: int | None,
    ) -> tuple[ClassificationRead, bool]:
        """Set the product's codes in `country` (created, or replaced with `If-Match`)."""
        product = await self._product(product_id, lock=True, write=True)
        code = _country(country)
        codes = {
            "export_code": self._tariff_code(code, data.export_code, TradeDirection.EXPORT),
            "import_code": self._tariff_code(code, data.import_code, TradeDirection.IMPORT),
            "notes": data.notes,
        }
        row = await self._r.classifications.get_for_country(product_id, code, lock=True)
        created = row is None
        if row is None:
            if expected_version is not None:
                raise PreconditionFailedError(copy.PRODUCT_CATALOG["classification_missing"])
            before: dict[str, Any] = {}
            row = await self._r.classifications.add(
                ProductClassification(
                    tenant_id=self._ctx.tenant_id,
                    product_id=product_id,
                    country=code,
                    created_by=self._ctx.actor_id,
                    updated_by=self._ctx.actor_id,
                    **codes,
                )
            )
        else:
            if expected_version is None:
                raise PreconditionRequiredError("Send the If-Match header from your last read.")
            ensure_version(expected_version, row.version)
            before = {k: getattr(row, k) for k in codes}
            for field, value in codes.items():
                setattr(row, field, value)
            row.version += 1
            row.updated_by = self._ctx.actor_id
            await self._r.classifications.flush()
        await self._r.classifications.refresh(row)
        diff = changes_between(before, codes, fields=set(codes))
        if diff or created:
            await self._record(
                product,
                summary=f"Tariff codes for {code} set on {product.sku}",
                changes={f"classification.{code}.{k}": v for k, v in diff.items()},
                event="product.classified",
                payload={
                    "country": code,
                    "export_code": codes["export_code"],
                    "import_code": codes["import_code"],
                },
            )
        return await self._classification_read(product, row, None), created

    def _tariff_code(self, country: str, raw: str | None, direction: TradeDirection) -> str | None:
        if raw is None:
            return None
        result = get_pack(country).validate_tariff_code(raw, direction)
        if not result.ok or result.value is None:
            label = "Export" if direction is TradeDirection.EXPORT else "Import"
            raise UnprocessableError(
                copy.PRODUCT_CATALOG["tariff_code_invalid"].format(
                    direction=label, message=result.message
                ),
                details={
                    "code": "tariff_code_invalid",
                    "field": f"{direction.value}_code",
                    "issues": [{"code": i.code.value, "message": i.message} for i in result.errors],
                },
            )
        return result.value

    async def _classification_read(
        self, product: Product, row: ProductClassification, on: date | None
    ) -> ClassificationRead:
        as_of = on or clock.now().date()
        pack = get_pack(row.country)
        lines = await self._r.reference.tariff_lines(
            row.country, [c for c in (row.export_code, row.import_code) if c]
        )
        warnings: list[IssueRead] = []

        def code_read(code: str | None, direction: TradeDirection) -> TariffCodeRead | None:
            if code is None:
                return None
            label = "Export" if direction is TradeDirection.EXPORT else "Import"
            for issue in pack.validate_tariff_code(code, direction).warnings:
                warnings.append(IssueRead(code=issue.code.value, message=issue.message))
            if product.hs_code and not code.startswith(product.hs_code[:6]):
                warnings.append(
                    IssueRead(
                        code="hs6_differs",
                        message=copy.PRODUCT_CATALOG["hs6_differs"].format(
                            direction=label, code=format_hs_code(code), hs6=product.hs_code[:6]
                        ),
                    )
                )
            line = lines.get(code)
            return TariffCodeRead(
                code=code,
                formatted=format_hs_code(code),
                schedule=pack.tariff.name_for(direction),
                hs6=code[:6],
                tariff_line=_tariff_line(line) if line is not None else None,
            )

        export = code_read(row.export_code, TradeDirection.EXPORT)
        imported = code_read(row.import_code, TradeDirection.IMPORT)
        policy: ExportPolicyRead | None = None
        rates: list[IncentiveRateRead] = []
        data = tariff_data(row.country)
        if data is None and row.export_code is not None:
            warnings.append(
                IssueRead(
                    code="no_pack_data",
                    message=copy.PRODUCT_CATALOG["no_pack_data"].format(country=pack.name),
                )
            )
        if data is not None and row.export_code is not None:
            result = data.export_policy(row.export_code, as_of)
            note = None
            if result.basis is PolicyBasis.DEFAULT and not result.rules_complete:
                note = copy.PRODUCT_CATALOG["policy_unconfirmed"].format(
                    country=pack.name, code=format_hs_code(row.export_code)
                )
            policy = ExportPolicyRead(
                policy=result.policy,
                label=copy.EXPORT_POLICY_LABELS.get(result.policy.value) if result.policy else None,
                basis=result.basis,
                conditions=result.conditions,
                matched_prefix=result.matched_prefix,
                valid_from=result.valid_from,
                valid_to=result.valid_to,
                rules_complete=result.rules_complete,
                source=result.source,
                note=note,
            )
            for r in data.incentive_rates(row.export_code, as_of):
                programme = pack.incentive_program(r.programme)
                rates.append(
                    IncentiveRateRead(
                        programme=r.programme,
                        programme_name=programme.name if programme else r.programme,
                        matched_prefix=r.matched_prefix,
                        rate_pct=r.rate_pct,
                        notified_rate_pct=r.notified_rate_pct,
                        cap_amount=r.cap_amount,
                        notified_cap_amount=r.notified_cap_amount,
                        cap_currency=r.cap_currency,
                        cap_unit=r.cap_unit,
                        valid_from=r.valid_from,
                        valid_to=r.valid_to,
                        verified=r.verified,
                        used_in_costing=r.verified,
                        sources=list(r.sources),
                        notes=list(r.notes),
                    )
                )
        return ClassificationRead(
            product_id=row.product_id,
            country=row.country,
            pack=pack.code,
            export_tariff=export,
            import_tariff=imported,
            notes=row.notes,
            as_of=as_of,
            export_policy=policy,
            incentive_rates=rates,
            warnings=warnings,
            version=row.version,
            updated_at=row.updated_at,
        )

    # ---------------------------------------------------------------- units

    async def get_units(self, product_id: uuid.UUID) -> ProductUnitsRead:
        product = await self._product(product_id)
        rows = await self._r.units.for_product(product_id)
        return self._units_read(
            product, rows, await self._r.reference.units(), await self._r.reference.custom_units()
        )

    async def _facts(self, *, live_only: bool = False) -> dict[str, UnitFacts]:
        """Standard units plus the workspace's own (#47); `live_only` drops archived custom ones."""
        return with_custom_units(
            unit_facts(await self._r.reference.units()),
            await self._r.reference.custom_units(),
            live_only=live_only,
        )

    async def put_units(
        self, product_id: uuid.UUID, data: ProductUnitsWrite, *, expected_version: int
    ) -> ProductUnitsRead:
        """Replace the conversions (the product's `If-Match`: units are part of the product)."""
        product = await self._product(product_id, lock=True, write=True)
        ensure_version(expected_version, product.version)
        reference = await self._r.reference.units()
        custom = await self._r.reference.custom_units()
        standard = unit_facts(reference)
        facts = with_custom_units(standard, custom)
        packings = await self._r.packings.for_product(product_id)
        # A unit the product already uses stays valid when archived; only new codes must be live.
        in_use = {r.unit for r in await self._r.units.for_product(product_id)} | {
            p.quantity_unit for p in packings
        }
        conversions, issues = check_conversions(
            product.unit,
            [(c.unit, c.factor) for c in data.conversions],
            with_custom_units(standard, custom, live_only=True, keep=in_use),
        )
        if issues:
            raise UnprocessableError(
                copy.PRODUCT_CATALOG["units_invalid"],
                details={
                    "code": "units_invalid",
                    "errors": [
                        {
                            "unit": i.unit,
                            "code": i.code,
                            "message": copy.PRODUCT_CATALOG[i.code].format(
                                unit=i.unit,
                                base=product.unit,
                                expected=_plain(i.expected),
                                other=i.other or "",
                            ),
                        }
                        for i in issues
                    ],
                },
            )
        converter = UnitConverter(product.unit, conversions, facts)
        stranded = [p for p in packings if converter.factor(p.quantity_unit) is None]
        if stranded:
            raise ConflictError(
                copy.PRODUCT_CATALOG["unit_in_use"].format(
                    unit=", ".join(sorted({p.quantity_unit for p in stranded})),
                    packings=", ".join(p.name for p in stranded),
                ),
                details={"code": "unit_in_use", "packings": [str(p.id) for p in stranded]},
            )
        before = {r.unit: str(r.factor) for r in await self._r.units.for_product(product_id)}
        rows = [
            ProductUnit(
                tenant_id=self._ctx.tenant_id,
                product_id=product_id,
                unit=unit,
                factor=factor,
                position=n,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
            for n, (unit, factor) in enumerate(conversions.items())
        ]
        await self._r.units.replace(product_id, rows)
        after = {u: str(f) for u, f in conversions.items()}
        product.version += 1
        product.updated_by = self._ctx.actor_id
        await self._products.flush()
        await self._products.refresh(product)
        if before != after:
            await self._record(
                product,
                summary=f"Unit conversions of {product.sku} updated",
                changes={"units": {"from": before, "to": after}},
                event="product.units_set",
                payload={"units": sorted(after)},
            )
        return self._units_read(
            product, await self._r.units.for_product(product_id), reference, custom
        )

    def _units_read(
        self,
        product: Product,
        rows: Sequence[ProductUnit],
        reference: Sequence[Unit],
        custom: Sequence[MasterListEntry] = (),
    ) -> ProductUnitsRead:
        by_code = {u.code: u for u in reference}
        standard = unit_facts(reference)
        facts = with_custom_units(standard, custom)
        names = {
            code: (row.name, row.unit_kind or "")
            for code, row in chosen_custom_units(standard, custom).items()
        }
        base = by_code.get(product.unit)
        return ProductUnitsRead(
            product_id=product.id,
            base_unit=product.unit,
            base_unit_name=base.name if base else None,
            conversions=[
                UnitConversionRead(
                    unit=r.unit,
                    name=by_code[r.unit].name
                    if r.unit in by_code
                    else names.get(r.unit, (r.unit,))[0],
                    kind=by_code[r.unit].kind
                    if r.unit in by_code
                    else names.get(r.unit, ("", ""))[1],
                    factor=r.factor,
                    fixed=fixed_ratio(facts.get(r.unit), facts.get(product.unit)) is not None,
                )
                for r in rows
            ],
            version=product.version,
        )

    async def converter(self, product: Product) -> UnitConverter:
        rows = await self._r.units.for_product(product.id)
        return converter_for(product, rows, await self._facts())

    # ---------------------------------------------------------------- packings

    async def list_packings(
        self, product_id: uuid.UUID, *, include_archived: bool = False
    ) -> builtins.list[PackingRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        await self._product(product_id)
        rows = await self._r.packings.for_product(product_id, include_archived=include_archived)
        names = await self._package_names([r.package_type for r in rows])
        return [_packing_read(r, names) for r in rows]

    async def get_packing(self, product_id: uuid.UUID, packing_id: uuid.UUID) -> PackingRead:
        await self._product(product_id)
        packing = await self._packing(product_id, packing_id)
        return _packing_read(packing, await self._package_names([packing.package_type]))

    async def create_packing(self, product_id: uuid.UUID, data: PackingCreate) -> PackingRead:
        product = await self._product(product_id, lock=True, write=True)
        values = data.model_dump(exclude_unset=False)
        values["quantity_unit"] = data.quantity_unit or product.unit
        values["container_fill"] = [c.model_dump() for c in data.container_fill or []]
        code = values["package_type"]
        standard = await self._r.reference.package_types([code])
        entry = None if code in standard else (await self._custom_package_types([code])).get(code)
        if entry is not None and entry.archived_at is None:
            # A workspace's own package type lends its tare and size to a new packing (#894).
            values.update(packing_defaults(entry, values, data.model_fields_set))
        checked = await self._checked_packing(product, values)
        live = await self._r.packings.for_product(product_id)
        if not live:
            checked["is_default"] = True
        if checked["is_default"]:
            await self._r.packings.clear_default(product_id, keep=None)
        packing = await self._r.packings.add(
            ProductPacking(
                tenant_id=self._ctx.tenant_id,
                product_id=product_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **checked,
            )
        )
        await self._r.packings.refresh(packing)
        read = _packing_read(packing, await self._package_names([packing.package_type]))
        await self._record(
            product,
            summary=f"Packing {packing.name} added to {product.sku}",
            changes={
                f"packing.{packing.id}.{k}": v
                for k, v in changes_between({}, _packing_audit(read), fields=set(checked)).items()
            },
            event="product.packing_added",
            payload={"packing_id": str(packing.id), "name": packing.name},
        )
        return read

    async def update_packing(
        self,
        product_id: uuid.UUID,
        packing_id: uuid.UUID,
        data: PackingUpdate,
        *,
        expected_version: int,
    ) -> PackingRead:
        product = await self._product(product_id, lock=True, write=True)
        packing = await self._packing(product_id, packing_id, lock=True)
        ensure_not_archived(packing.archived_at)
        ensure_version(expected_version, packing.version)
        changes = data.model_dump(exclude_unset=True)
        if "container_fill" in changes:
            changes["container_fill"] = [c.model_dump() for c in data.container_fill or []]
        current = {k: getattr(packing, k) for k in _PACKING_FIELDS}
        merged = {**current, **changes}
        # A weight or a dimension sent explicitly replaces the derived one it came from.
        checked = await self._checked_packing(
            product, merged, derived_from=current, sent=changes, stored=current
        )
        before = _packing_audit(
            _packing_read(packing, await self._package_names([packing.package_type]))
        )
        for field, value in checked.items():
            setattr(packing, field, value)
        if checked.get("is_default"):
            await self._r.packings.clear_default(product_id, keep=packing.id)
        packing.version += 1
        packing.updated_by = self._ctx.actor_id
        await self._r.packings.flush()
        await self._r.packings.refresh(packing)
        read = _packing_read(packing, await self._package_names([packing.package_type]))
        diff = changes_between(before, _packing_audit(read), fields=set(checked))
        if diff:
            await self._record(
                product,
                summary=f"Packing {packing.name} of {product.sku} updated",
                changes={f"packing.{packing.id}.{k}": v for k, v in diff.items()},
                event="product.packing_updated",
                payload={"packing_id": str(packing.id), "fields": sorted(diff)},
            )
        return read

    async def archive_packing(
        self, product_id: uuid.UUID, packing_id: uuid.UUID, *, expected_version: int
    ) -> None:
        """Archive (ADR 0074): 409 `has_dependents` while live price lists use the packing."""
        product = await self._product(product_id, lock=True, write=True)
        packing = await self._packing(product_id, packing_id, lock=True)
        ensure_not_archived(packing.archived_at)
        ensure_version(expected_version, packing.version)
        blocker = await self._r.packings.price_lists_using(packing.id)
        ensure_no_dependents(
            [blocker] if blocker else [], message=copy.PRODUCT_CATALOG["packing_in_use"]
        )
        at = clock.now()
        was_default = packing.is_default
        packing.archived_at = at
        packing.is_default = False
        packing.version += 1
        packing.updated_by = self._ctx.actor_id
        await self._r.packings.flush()
        changes: dict[str, Any] = {
            f"packing.{packing.id}.archived_at": {"from": None, "to": jsonable(at)}
        }
        if was_default:
            changes[f"packing.{packing.id}.is_default"] = {"from": True, "to": False}
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=product.id,
            summary=f"Packing {packing.name} of {product.sku} archived",
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="product.packing_archived",
            subject_type=SUBJECT,
            subject_id=product.id,
            payload={"packing_id": str(packing.id), "name": packing.name},
        )

    async def plan_packing(
        self,
        product_id: uuid.UUID,
        packing_id: uuid.UUID,
        quantity: Decimal,
        unit: str | None = None,
    ) -> PackingPlanRead:
        """How `quantity` (in `unit`, default the product's unit) of the product packs in one of
        its packings: packages, weights, volume, pallets, containers. For the packing-list
        builder; read-only."""
        product = await self._product(product_id)
        packing = await self._packing(product_id, packing_id)
        asked = unit or product.unit
        converter = await self.converter(product)
        in_packing_unit = converter.convert(quantity, asked, packing.quantity_unit)
        if in_packing_unit is None:
            raise UnprocessableError(
                copy.PRODUCT_CATALOG["quantity_unit_not_convertible"].format(
                    unit=asked, base=packing.quantity_unit
                ),
                details={"code": "unit_not_convertible"},
            )
        try:
            plan = plan_packing(_spec(packing), in_packing_unit)
        except PackingError as exc:
            raise UnprocessableError(
                copy.PRODUCT_CATALOG[exc.code].format(**exc.params), details={"code": exc.code}
            ) from exc
        return PackingPlanRead(
            product_id=product.id,
            packing_id=packing.id,
            quantity=plan.quantity,
            unit=packing.quantity_unit,
            packages=plan.packages,
            full_packages=plan.full_packages,
            last_package_quantity=plan.last_package_quantity,
            net_weight=plan.net_weight,
            gross_weight=plan.gross_weight,
            weight_unit=plan.weight_unit,
            volume_cbm=plan.volume_cbm,
            pallets=plan.pallets,
            containers=plan.containers,
        )

    async def _packing(
        self, product_id: uuid.UUID, packing_id: uuid.UUID, *, lock: bool = False
    ) -> ProductPacking:
        packing = await self._r.packings.get_for_product(product_id, packing_id, lock=lock)
        if packing is None:
            raise NotFoundError(
                copy.PRODUCT_CATALOG["packing_not_found"], context={"packing_id": str(packing_id)}
            )
        return packing

    async def _custom_package_types(self, codes: Sequence[str]) -> dict[str, CustomPackageRow]:
        """The workspace's own package types with these codes, one per code (#894)."""
        wanted = sorted({c for c in codes if c})
        if not wanted:
            return {}
        return pick_entries(await self._r.reference.custom_package_types(wanted))

    async def _package_names(self, codes: Sequence[str]) -> dict[str, str]:
        """Package-type names: the Rec 21 name, else the workspace's own (#894)."""
        wanted = sorted({c for c in codes if c})
        standard = await self._r.reference.package_types(wanted)
        names = {code: p.name for code, p in standard.items()}
        custom = await self._custom_package_types([c for c in wanted if c not in standard])
        return names | {code: e.name for code, e in custom.items()}

    async def _checked_packing(
        self,
        product: Product,
        values: dict[str, Any],
        *,
        derived_from: Mapping[str, Any] | None = None,
        sent: Mapping[str, Any] | None = None,
        stored: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate a whole packing against reference data and the product's units; returns the
        column values (derived gross/tare/net and volume filled in). A package type is a Rec 21
        code or a live custom one; an archived custom one only where `stored` (the packing's
        current values) already has it in that field."""
        v: dict[str, Any] = {k: values.get(k) for k in _PACKING_FIELDS}
        if derived_from is not None and sent is not None:
            v = _rederive(v, derived_from, sent)
        standard = unit_facts(await self._r.reference.units())
        facts = await self._facts()
        fields = [f for f in ("package_type", "inner_package_type") if v[f]]
        codes = [v[f] for f in fields]
        known = await self._r.reference.package_types(codes)
        custom = await self._custom_package_types([c for c in codes if c not in known])
        for field in fields:
            code = v[field]
            if code in known:
                continue
            entry = custom.get(code)
            in_use = stored is not None and stored.get(field) == code
            if entry is None or (entry.archived_at is not None and not in_use):
                _refuse("package_type_unknown", code=code)
        if (v["inner_package_type"] is None) != (v["inner_count"] is None):
            raise UnprocessableError(
                "Give the inner package type and how many inner packages together.",
                details={"code": "inner_incomplete"},
            )
        converter = converter_for(product, await self._r.units.for_product(product.id), facts)
        if converter.factor(v["quantity_unit"]) is None:
            _refuse("quantity_unit_not_convertible", unit=v["quantity_unit"], base=product.unit)
        weights = [v["net_weight"], v["tare_weight"], v["gross_weight"]]
        if any(w is not None for w in weights):
            v["weight_unit"] = v["weight_unit"] or DEFAULT_WEIGHT_UNIT
            if getattr(standard.get(v["weight_unit"]), "kind", None) != "weight":
                _refuse("weight_unit_invalid", unit=v["weight_unit"])
            try:
                w = resolve_weights(v["net_weight"], v["tare_weight"], v["gross_weight"])
            except PackingError as exc:
                raise UnprocessableError(
                    copy.PRODUCT_CATALOG[exc.code].format(**exc.params), details={"code": exc.code}
                ) from exc
            v["net_weight"], v["tare_weight"], v["gross_weight"] = w.net, w.tare, w.gross
        else:
            v["weight_unit"] = None
        dims = [v["length"], v["width"], v["height"]]
        if any(d is not None for d in dims):
            if any(d is None for d in dims):
                raise UnprocessableError(
                    "Give the length, width and height together.",
                    details={"code": "dimensions_incomplete"},
                )
            v["dimension_unit"] = v["dimension_unit"] or DEFAULT_DIMENSION_UNIT
            unit = standard.get(v["dimension_unit"])
            if unit is None or unit.kind != "length" or unit.factor_to_base is None:
                _refuse("dimension_unit_invalid", unit=v["dimension_unit"])
            try:
                v["volume_cbm"] = volume_cbm(
                    v["length"], v["width"], v["height"], unit.factor_to_base
                )
            except PackingError as exc:
                raise UnprocessableError(
                    copy.PRODUCT_CATALOG[exc.code], details={"code": exc.code}
                ) from exc
        else:
            v["dimension_unit"] = None
            v["volume_cbm"] = None
        fill = v["container_fill"] or []
        kinds = [str(c["container_type"]) for c in fill]
        if len(set(kinds)) != len(kinds):
            dup = next(k for k in kinds if kinds.count(k) > 1)
            _refuse("container_type_duplicate", code=dup)
        known_kinds = await self._r.reference.container_types(kinds)
        for kind in kinds:
            if kind not in known_kinds:
                _refuse("container_type_unknown", code=kind)
        v["container_fill"] = [
            {"container_type": str(c["container_type"]), "packages": int(c["packages"])}
            for c in fill
        ]
        v["is_default"] = bool(v["is_default"])
        return v


_PACKING_FIELDS = (
    "name",
    "package_type",
    "quantity_per_package",
    "quantity_unit",
    "inner_package_type",
    "inner_count",
    "net_weight",
    "tare_weight",
    "gross_weight",
    "weight_unit",
    "length",
    "width",
    "height",
    "dimension_unit",
    "volume_cbm",
    "packages_per_pallet",
    "container_fill",
    "is_default",
    "notes",
)


def _rederive(
    merged: dict[str, Any], current: Mapping[str, Any], sent: Mapping[str, Any]
) -> dict[str, Any]:
    """On an update, a weight the person sends wins; the one derived before from the others is
    dropped so it is derived again (sending a new tare recomputes gross, not net)."""
    out = dict(merged)
    weights = ("net_weight", "tare_weight", "gross_weight")
    if any(w in sent for w in weights) and all(current.get(w) is not None for w in weights):
        unsent = [w for w in weights if w not in sent]
        if len(unsent) == 1:
            out[unsent[0]] = None
        elif len(unsent) == 2 and "gross_weight" in unsent:
            out["gross_weight"] = None
        elif len(unsent) == 2:
            # Only gross was sent: keep net, derive tare.
            out["tare_weight"] = None
    return out


def _refuse(key: str, **params: str) -> NoReturn:
    raise UnprocessableError(copy.PRODUCT_CATALOG[key].format(**params), details={"code": key})


def _plain(value: Decimal | None) -> str:
    return "" if value is None else format(value.normalize(), "f")


def _spec(packing: ProductPacking) -> PackingSpec:
    return PackingSpec(
        quantity_per_package=packing.quantity_per_package,
        net_weight=packing.net_weight,
        tare_weight=packing.tare_weight,
        gross_weight=packing.gross_weight,
        weight_unit=packing.weight_unit,
        volume_cbm=packing.volume_cbm,
        packages_per_pallet=packing.packages_per_pallet,
        container_fill={
            str(c["container_type"]): int(c["packages"]) for c in packing.container_fill
        },
    )


def _tariff_line(line: TariffLine) -> TariffLineRead:
    return TariffLineRead(
        country=line.country,
        code=line.code,
        formatted=format_hs_code(line.code),
        schedule=line.schedule,
        hs6=line.hs6,
        description=line.description,
        unit=line.unit,
        edition=line.edition,
    )


def _packing_read(packing: ProductPacking, names: Mapping[str, str]) -> PackingRead:
    return PackingRead.model_validate(
        {
            **{k: getattr(packing, k) for k in PackingRead.model_fields if hasattr(packing, k)},
            "package_type_name": names.get(packing.package_type),
            "container_fill": [ContainerFillRead(**c) for c in packing.container_fill],
        }
    )


def _packing_audit(read: PackingRead) -> dict[str, Any]:
    data: dict[str, Any] = read.model_dump(mode="json")
    return {k: data[k] for k in _PACKING_FIELDS if k in data}
